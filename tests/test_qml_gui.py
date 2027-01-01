"""
QML user interface: DeckBackend, the Quick Deck and Studio windows, and the
TuneDeckUi host, exercised headless (QT_QPA_PLATFORM=offscreen) against the
simulator.

Covers what the widget GUI's tests covered, plus the regressions that GUI had:
the deck clipping or keeping a stale height after reload/customize, Lua slider
values resetting on reload, hidden controls looking visible, header controls
overlapping when the Studio window is narrow, and tile labels truncating.
"""

import json
import os
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import Qt
from PySide6.QtQuick import QQuickItem
from PySide6.QtWidgets import QApplication

from jblpc.lua_engine import LuaEngine, ensure_default_lua_config
from jblpc.models import SUPPORTED_MODELS
from jblpc.protocol import NoiseMode, load_config
from tunedeck_gui import qml_app
from tunedeck_gui.app import create_application
from tunedeck_gui.bridge import GuiControllerBridge
from tunedeck_gui.qml_app import TuneDeckUi, deck_window_flags

DEFAULT_ACTION_IDS = ["focus_anc", "quick_chat", "safe_cap"]


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = create_application()
    return app


def wait_for(cond, timeout: float = 3.0) -> bool:
    """Pump the Qt event loop until ``cond()`` is truthy."""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(cond())


def settle(ms: int = 60) -> None:
    wait_for(lambda: False, timeout=ms / 1000)


def items(window, prefix: str = "") -> list[QQuickItem]:
    """All items in the window's visual tree (Repeater delegates included,
    which QObject.findChildren misses), optionally filtered by objectName."""
    out, stack = [], [window.contentItem()]
    while stack:
        it = stack.pop()
        out.append(it)
        stack.extend(it.childItems())
    return [i for i in out if i.objectName().startswith(prefix)] if prefix else out


def item(window, name: str) -> QQuickItem:
    matches = [i for i in items(window) if i.objectName() == name]
    assert matches, f"no QML item named {name!r}"
    return matches[0]


def _descendants(root: QQuickItem) -> list[QQuickItem]:
    out, stack = [], list(root.childItems())
    while stack:
        it = stack.pop()
        out.append(it)
        stack.extend(it.childItems())
    return out


def visible_tiles(window) -> dict[str, QQuickItem]:
    return {i.objectName()[len("tile_"):]: i for i in items(window, "tile_") if i.isVisible()}


@pytest.fixture
def make_ui(qapp, isolated_env, tmp_path, monkeypatch):
    """Factory for a connected simulator TuneDeckUi; everything is closed afterwards."""
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    created = []

    def _make(model="JBL Tune 770NC", lua_source=None, **kwargs):
        lua_path = tmp_path / f"init_{len(created)}.lua"
        if lua_source is None:
            ensure_default_lua_config(lua_path)
        else:
            lua_path.write_text(lua_source, encoding="utf-8")
        bridge = GuiControllerBridge(simulate=True, sim_model=model)
        ui = TuneDeckUi(bridge, lua_engine=LuaEngine(script_path=lua_path), **kwargs)
        created.append((ui, bridge))
        bridge.start(auto_connect=True)
        assert wait_for(lambda: ui.backend.connected), "simulator never connected"
        return ui

    yield _make
    for ui, bridge in created:
        ui.close()
        bridge.shutdown()


# ── Loading ─────────────────────────────────────────────────────────────────


def test_both_windows_load_without_qml_warnings_at_every_width(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.open_studio("sound")
    for width in (1280, 1060, 1059, 900, 760, 759, 600, 420):
        ui.studio.resize(width, 820)
        settle()
    ui.open_studio("health")
    settle()
    assert ui.qml_warnings == []


def test_header_says_demo_mode_only_in_the_simulator(make_ui, monkeypatch):
    ui = make_ui()
    ui.open_studio("sound")
    label = items(ui.studio, "connectionLabel")[0]
    assert label.property("text").startswith("Demo mode")
    monkeypatch.setattr(ui.bridge, "simulate", False)
    ui.backend.stateChanged.emit()
    assert label.property("text") == ui.backend.connectionMessage


@pytest.mark.parametrize("model", [m.display_name for m in SUPPORTED_MODELS])
def test_every_model_renders_cleanly(make_ui, model):
    """Each profile (EQ-less speakers, TWS trio, simulator-only) binds without errors."""
    ui = make_ui(model=model)
    ui.show_deck()
    settle()
    assert ui.backend.displayName == model
    tiles = visible_tiles(ui.deck)
    assert ("__core_noise" in tiles) == bool(ui.backend.noiseModes)
    assert ("__core_eq" in tiles) == ui.backend.supportsEq
    ui.open_studio("sound")  # hides the deck by design
    settle()
    assert ui.qml_warnings == []


# ── Deck content from the default init.lua ──────────────────────────────────


def test_default_lua_deck_has_tiles_slider_and_presets(make_ui):
    ui = make_ui()
    b = ui.backend
    assert [a["id"] for a in b.actions] == DEFAULT_ACTION_IDS
    assert [p["id"] for p in b.presets] == ["warm_tilt", "late_night", "deep_focus"]
    ui.show_deck()
    settle()
    tiles = visible_tiles(ui.deck)
    assert set(tiles) == {"__core_noise", "__core_eq", "focus_anc", "quick_chat"}
    assert item(ui.deck, "slider_safe_cap").isVisible()
    assert item(ui.deck, "volumeSlider").isVisible()


def test_deck_tile_labels_fit_at_default_width(make_ui):
    """Regression: "Noise Mode" / "EQ Curve" rendered as "Nois…" / "EQ C…"."""
    ui = make_ui()
    ui.show_deck()
    settle()
    assert ui.deck.width() == 350
    truncated = [
        lbl.property("text")
        for tile in visible_tiles(ui.deck).values()
        for lbl in _descendants(tile)
        if lbl.metaObject().className().startswith("QQuickLabel") and lbl.isVisible() and lbl.property("truncated")
    ]
    assert truncated == []


# ── Deck geometry (the reported clipping bug) ───────────────────────────────


def _deck_needs(ui) -> int:
    panel = item(ui.deck, "deckPanel")
    return int(round(panel.implicitHeight()))


def test_deck_height_always_matches_content(make_ui):
    ui = make_ui()
    ui.show_deck()
    settle()
    base = ui.deck.height()
    assert base == _deck_needs(ui)

    for _ in range(3):
        ui.backend.reloadLua()
        settle()
        assert ui.deck.height() == base, "reload must not change the deck height"

    ui.backend.setCustomizeMode(True)
    settle()
    grown = ui.deck.height()
    assert grown > base and grown == _deck_needs(ui)
    ui.backend.reloadLua()  # reload while customizing
    settle()
    assert ui.deck.height() == grown

    ui.backend.setCustomizeMode(False)
    settle()
    assert ui.deck.height() == base, "leaving customize mode must drop the extra height"


def test_toasts_grow_the_deck_and_it_shrinks_back(make_ui):
    ui = make_ui()
    ui.show_deck()
    settle()
    base = ui.deck.height()
    ui.backend.toast("Hello", "World")
    settle()
    assert ui.deck.height() > base
    ui.backend.dismissToast(ui.backend.toasts[0]["id"])
    settle()
    assert ui.deck.height() == base


def test_toast_queue_is_bounded(make_ui):
    ui = make_ui()
    for i in range(6):
        ui.backend.toast(f"t{i}")
    assert [t["title"] for t in ui.backend.toasts] == ["t3", "t4", "t5"]


def test_deck_drawers_and_hide_reset_to_main(make_ui):
    ui = make_ui()
    ui.show_deck()
    for page in ("noise", "eq", "main"):
        ui.deck.setProperty("page", page)
        settle()
        assert ui.deck.height() == _deck_needs(ui)
    ui.deck.setProperty("page", "eq")
    ui.hide_deck()
    assert ui.deck.isVisible() is False
    ui.show_deck()
    assert ui.deck.property("page") == "main"


def test_hiding_the_deck_leaves_customize_mode(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.backend.setCustomizeMode(True)
    ui.hide_deck()
    assert ui.backend.customizeMode is False


# ── Lua actions, sliders and customization ──────────────────────────────────


def test_lua_slider_value_survives_reload(make_ui):
    ui = make_ui()

    def cap():
        return next(a for a in ui.backend.actions if a["id"] == "safe_cap")["value"]

    assert cap() == 65
    ui.backend.triggerAction("safe_cap", 40)
    ui.backend.reloadLua()
    assert cap() == 40
    ui.backend.triggerAction("safe_cap", 999)  # clamped to the slider's max
    assert cap() == 85


def test_toggle_actions_flip_and_persist_state(make_ui):
    ui = make_ui()

    def focus():
        return next(a for a in ui.backend.actions if a["id"] == "focus_anc")["checked"]

    assert focus() is False
    ui.backend.triggerAction("focus_anc", None)
    assert focus() is True
    ui.backend.reloadLua()
    assert focus() is True
    ui.backend.triggerAction("focus_anc", None)
    assert focus() is False


def test_hidden_action_listed_and_dimmed_only_while_customizing(make_ui):
    ui = make_ui()
    ui.backend.saveActionCustomization("quick_chat", "chat", "Quick Chat", "", True)
    assert "quick_chat" not in [a["id"] for a in ui.backend.actions]
    ui.show_deck()
    settle()
    assert "quick_chat" not in visible_tiles(ui.deck)

    ui.backend.setCustomizeMode(True)
    settle()
    tiles = visible_tiles(ui.deck)
    assert tiles["quick_chat"].opacity() < 1
    assert tiles["focus_anc"].opacity() == 1


def test_icon_label_customization_persists(make_ui):
    ui = make_ui()
    ui.backend.saveActionCustomization("focus_anc", "flame", "Focus+", "Deep", False)
    act = next(a for a in ui.backend.actions if a["id"] == "focus_anc")
    assert (act["icon"], act["label"], act["subtitle"]) == ("flame", "Focus+", "Deep")
    ui.backend.reloadLua()
    assert next(a for a in ui.backend.actions if a["id"] == "focus_anc")["label"] == "Focus+"


def test_move_action_reorders_and_persists(make_ui):
    ui = make_ui()
    ui.backend.moveAction("quick_chat", "focus_anc")
    assert [a["id"] for a in ui.backend.actions] == ["quick_chat", "focus_anc", "safe_cap"]
    ui.backend.reloadLua()
    assert [a["id"] for a in ui.backend.actions] == ["quick_chat", "focus_anc", "safe_cap"]
    ui.backend.moveAction("quick_chat", "quick_chat")  # no-op
    ui.backend.moveAction("missing", "focus_anc")  # ignored
    assert [a["id"] for a in ui.backend.actions][0] == "quick_chat"
    ui.backend.resetCustomizations()
    assert [a["id"] for a in ui.backend.actions] == DEFAULT_ACTION_IDS


def test_lua_badge_toast_and_log_ui_commands(make_ui):
    ui = make_ui()
    b = ui.backend
    b.handleLuaUiCommand("badge:FOCUS")
    assert b.badge == "FOCUS"
    b.handleLuaUiCommand("toast:Focus Mode|ANC enabled")
    assert b.toasts[-1]["title"] == "Focus Mode" and b.toasts[-1]["body"] == "ANC enabled"
    b.handleLuaUiCommand("log:hello from lua")
    assert b.log[-1].endswith("hello from lua")
    b.handleLuaUiCommand("tray_accent:#123456")
    assert b.tray_accent == "#123456"
    b.handleLuaUiCommand("badge:")
    assert b.badge == ""


def test_lua_action_runs_async_and_sets_badge(make_ui):
    src = """
    return { actions = { {
        id = "ping", type = "toggle", icon = "bolt", label = "Ping",
        on_toggle = function(enabled, dev, api) api.set_badge(enabled and "ON" or "") end,
    } } }
    """
    ui = make_ui(lua_source=src)
    if not ui.backend.lua.lua_binary:
        pytest.skip("no lua binary installed")
    ui.backend.triggerAction("ping", None)
    assert wait_for(lambda: ui.backend.badge == "ON")


def test_lua_error_is_reported_not_raised(make_ui):
    ui = make_ui(lua_source="return { this is not lua")
    if not ui.backend.lua.lua_binary:
        pytest.skip("no lua binary installed")
    assert ui.backend.luaOk is False
    assert ui.backend.luaError
    ui.show_deck()
    settle()
    assert ui.qml_warnings == []


# ── Device controls ─────────────────────────────────────────────────────────


def test_noise_mode_keys_round_trip(make_ui):
    ui = make_ui()
    b = ui.backend
    assert [m["key"] for m in b.noiseModes] == ["anc", "ambient", "talkthru", "off"]
    for key, mode in (("talkthru", NoiseMode.TALKTHRU), ("ambient", NoiseMode.AMBIENT_AWARE), ("off", NoiseMode.OFF)):
        b.setNoiseMode(key)
        assert wait_for(lambda: ui.bridge.current_state.noise_mode == mode)
        assert wait_for(lambda: b.noiseMode == key)
    b.setNoiseMode("warp-drive")
    assert "Unknown noise mode" in b.log[-1]


def test_cycle_noise_walks_supported_modes(make_ui):
    ui = make_ui()
    b = ui.backend
    seen = []
    for _ in range(4):
        b.cycleNoise()
        wait_for(lambda: b.noiseMode not in seen[-1:])
        seen.append(b.noiseMode)
    assert sorted(seen) == ["ambient", "anc", "off", "talkthru"]


def test_eq_band_edit_updates_curve_and_headroom(make_ui):
    ui = make_ui()
    b = ui.backend
    b.setEqBand(2, 6)
    assert b.eqBands[2] == 6
    assert b.headroomDb < 0
    b.setEqBand(3, 99)
    assert b.eqBands[3] == 12  # clamped
    b.flattenEq()
    assert wait_for(lambda: b.eqBands == [0] * 10)


def test_builtin_and_lua_presets(make_ui):
    ui = make_ui()
    b = ui.backend
    target = b.builtinPresets[1]
    b.applyBuiltinPreset(target["name"])
    assert wait_for(lambda: b.eqPreset == target["name"])
    assert b.activePresetId == ""

    lua = b.presets[0]
    b.applyLuaPreset(lua["id"])
    assert b.activePresetId == lua["id"]
    assert b.activePresetName == lua["name"]
    assert wait_for(lambda: b.eqBands == lua["bands"])
    cfg = load_config()
    assert cfg["eq_preset"] == lua["name"] and cfg["eq_bands"] == lua["bands"]

    b.cyclePreset()
    assert b.activePresetId == b.presets[1]["id"]
    b.applyLuaPreset("does-not-exist")
    assert b.activePresetId == b.presets[1]["id"]


def test_tws_model_shows_trio_battery(make_ui):
    ui = make_ui(model="JBL Tune 230NC TWS")
    assert ui.backend.showsTrio is True
    assert "L/R/Case" in ui.backend.chips


def test_speaker_model_has_three_bands_and_no_noise_control(make_ui):
    ui = make_ui(model="JBL Flip 6")
    b = ui.backend
    assert b.noiseModes == []
    assert len(b.eqLabels) == 3
    assert b.hardwareSupported is False
    assert b.supportLabel == "Demo only"
    b.cycleNoise()  # must be a harmless no-op
    ui.show_deck()
    settle()
    assert "__core_noise" not in visible_tiles(ui.deck)


def test_switching_models_live_rebinds_both_windows(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.open_studio("sound")
    for name in ("JBL Tune 230NC TWS", "JBL Flip 6", "JBL Tune 770NC"):
        ui.backend.switchModel(name)
        assert wait_for(lambda: ui.backend.displayName == name)
        settle()
    assert ui.qml_warnings == []


def test_model_list_labels_support(make_ui):
    ui = make_ui()
    labels = {m["name"]: m["support"] for m in ui.backend.models}
    assert len(labels) == len(SUPPORTED_MODELS)
    assert set(labels.values()) <= {"Hardware", "Demo only"}
    assert labels["JBL Flip 6"] == "Demo only"


def test_health_history_reaches_the_ui(make_ui, tmp_path):
    from tests.battery_history import generate_synthetic_history

    ui = make_ui()
    bridge = ui.bridge
    bridge.health_tracker.db_path = tmp_path / "health.db"
    bridge.health_tracker._init_db()
    state = bridge.controller.state
    generate_synthetic_history(bridge.health_tracker, state.bt_address or state.device_name)
    bridge._update_health()
    assert wait_for(lambda: ui.backend.health.get("available") is True)
    assert len(ui.backend.healthPoints) >= 2
    ui.open_studio("health")
    settle()
    assert ui.qml_warnings == []


def test_volume_writes_are_coalesced(make_ui, monkeypatch):
    import tunedeck_gui.qml_backend as qb

    writes = []
    monkeypatch.setattr(qb, "set_system_volume", lambda v: writes.append(v) or time.sleep(0.02) or True)
    ui = make_ui()
    for v in range(10, 60, 5):
        ui.backend.setVolume(v)
    assert ui.backend.volume == 55
    assert wait_for(lambda: writes and writes[-1] == 55)
    assert len(writes) < 10, "a drag must not queue one OS write per step"
    ui.backend.setVolume(150)
    assert ui.backend.volume == 100


# ── Theme ───────────────────────────────────────────────────────────────────


def test_theme_preset_reaches_both_windows(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.open_studio("sound")
    ui.backend.setThemePreset("amber")
    assert ui.backend.palette["accent"] == "#FFB000"
    assert ui.backend.schemeName == "Cyber Amber"
    assert ui.studio.property("pal")["accent"] == "#FFB000"
    assert ui.deck.property("pal")["accent"] == "#FFB000"
    ui.backend.setThemePreset("")
    assert ui.backend.themePreset == ""


# ── Studio responsiveness ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "width, inline_picker, row_picker, connect_inline, grid_cols",
    [
        (1280, True, False, True, 3),
        (980, True, False, False, 2),
        (700, False, True, False, 1),
        (420, False, True, False, 1),
    ],
)
def test_studio_layout_reflows_at_breakpoints(make_ui, width, inline_picker, row_picker, connect_inline, grid_cols):
    ui = make_ui()
    ui.open_studio("sound")
    ui.studio.resize(width, 820)
    settle()
    s = ui.studio
    assert item(s, "modelPickerInline").isVisible() is inline_picker
    assert item(s, "modelPickerRow").isVisible() is row_picker
    assert item(s, "connectButton").isVisible() is connect_inline
    assert item(s, "overflowButton").isVisible() is True
    assert item(s, "soundTopGrid").property("columns") == grid_cols


@pytest.mark.parametrize("width", [1280, 980, 700, 420])
def test_studio_header_controls_never_overlap_or_overflow(make_ui, width):
    """Regression: at ~1030 px the widget header clipped buttons and the model
    combo overlapped the Sim checkbox."""
    ui = make_ui()
    ui.open_studio("sound")
    ui.studio.resize(width, 820)
    settle()
    names = ["modelPickerInline", "modelPickerRow", "connectButton", "overflowButton"]
    boxes = []
    for n in names:
        it = item(ui.studio, n)
        if not it.isVisible():
            continue
        top_left = it.mapToScene(it.boundingRect().topLeft())
        x, y, w, h = top_left.x(), top_left.y(), it.width(), it.height()
        assert x >= 0 and x + w <= width + 0.5, f"{n} overflows at {width}px"
        boxes.append((n, x, y, w, h))
    for i, (n1, x1, y1, w1, h1) in enumerate(boxes):
        for n2, x2, y2, w2, h2 in boxes[i + 1:]:
            overlap = x1 < x2 + w2 and x2 < x1 + w1 and y1 < y2 + h2 and y2 < y1 + h1
            assert not overlap, f"{n1} overlaps {n2} at {width}px"


def test_studio_tab_routing(make_ui):
    ui = make_ui()
    ui.open_studio("health")
    assert item(ui.studio, "studioTabs").property("currentIndex") == 1
    ui.open_studio("eq")
    assert item(ui.studio, "studioTabs").property("currentIndex") == 0
    ui.open_studio("bogus")
    assert ui.studio.property("currentTab") == "sound"


# ── Command palette & mapped commands ───────────────────────────────────────


def test_command_palette_entries_and_dispatch(make_ui):
    ui = make_ui()
    b = ui.backend
    ids = {c["id"] for c in b.commands()}
    for expected in ("tab:sound", "tab:health", "deck", "noise:anc", "save_eq", "reload", "theme:amber",
                     "action:focus_anc", "model:JBL Flip 6"):
        assert expected in ids
    assert "action:safe_cap" not in ids  # sliders are not commands
    assert "sim" not in ids  # simulation is a start option (--sim), not a control (#3)

    b.runCommand("theme:amber")
    assert b.schemeName == "Cyber Amber"
    b.runCommand("noise:talkthru")
    assert wait_for(lambda: b.noiseMode == "talkthru")
    b.runCommand("model:JBL Flip 6")
    assert wait_for(lambda: b.displayName == "JBL Flip 6")
    b.runCommand("nonsense:thing")  # ignored


def test_mapped_hotkey_commands(make_ui):
    src = """
    return {
        sidebar = { hotkey = "Ctrl+Alt+J", hotkeys = { ["Ctrl+Alt+N"] = "cycle_noise" } },
        presets = {
            { id = "warm", name = "Warm", bands = { 1, 0, 0, 0, 0, 0, 0, 0, 0, 0 } },
            { id = "cool", name = "Cool", bands = { 0, 0, 0, 0, 0, 0, 0, 0, 1, 1 } },
        },
    }
    """
    ui = make_ui(lua_source=src)
    if not ui.backend.lua.lua_binary:
        pytest.skip("no lua binary installed")
    b = ui.backend
    assert b.snapshot.sidebar.hotkeys == {"Ctrl+Alt+N": "cycle_noise"}
    b.execute_mapped_command("cycle_eq")
    assert b.activePresetId == "warm"
    b.execute_mapped_command("talkthru")
    assert wait_for(lambda: b.noiseMode == "talkthru")
    b.execute_mapped_command("ANC")
    assert wait_for(lambda: b.noiseMode == "anc")
    b.execute_mapped_command("does_not_exist")


# ── Host: windows, IPC, platform rules ──────────────────────────────────────


def test_studio_open_close_keeps_deck_and_connection(make_ui):
    ui = make_ui(daemon_mode=True)
    ui.show_deck()
    ui.deck.setProperty("page", "eq")
    ui.open_studio("eq")
    assert ui.studio is not None and ui.studio.isVisible()
    assert ui.deck_visible() is False

    ui.studio.close()
    assert wait_for(lambda: ui.studio is None)
    assert ui.backend.connected is True
    ui.show_deck()
    assert ui.deck.property("page") == "main"
    ui.backend.setNoiseMode("talkthru")
    assert wait_for(lambda: ui.bridge.current_state.noise_mode == NoiseMode.TALKTHRU)


def test_toggle_and_blur_rules(make_ui, monkeypatch):
    ui = make_ui(daemon_mode=True)
    ui.toggle_deck()
    assert ui.deck_visible() is True
    # Within the grace period after showing, focus loss never hides the deck.
    assert ui._should_stay_open() is True
    monkeypatch.setattr(qml_app, "SHOW_GRACE_S", 0.0)
    monkeypatch.setattr(ui.deck, "isActive", lambda: False)
    ui.backend.setCustomizeMode(True)
    assert ui._should_stay_open() is True  # editing tiles keeps it open
    ui.backend.setCustomizeMode(False)
    assert ui._should_stay_open() is False
    ui.toggle_deck()
    assert ui.deck_visible() is False


def test_ipc_commands_drive_the_host(make_ui, tmp_path):
    import tunedeck_gui.sidebar_main as sm

    ui = make_ui(daemon_mode=True)
    reloads = []
    ui.backend.luaChanged.connect(lambda: reloads.append(1))
    sock = tmp_path / "deck.sock"  # never the user's live deck socket
    srv = sm._start_ipc_server(ui, sock)
    assert srv is not None
    try:
        assert sm.send_ipc_command("toggle", sock)
        assert wait_for(ui.deck_visible)
        assert sm.send_ipc_command("hide", sock)
        assert wait_for(lambda: not ui.deck_visible())
        assert sm.send_ipc_command("studio:eq", sock)
        assert wait_for(lambda: ui.studio is not None and ui.studio.isVisible())
        assert ui.studio.property("currentTab") == "eq"
        before = len(reloads)
        assert sm.send_ipc_command("reconnect", sock)
        settle(150)
        assert len(reloads) == before, "reconnect must never reload Lua / rebuild the deck"
        assert sm.send_ipc_command("noise:off", sock)
        assert wait_for(lambda: ui.backend.noiseMode == "off")
        assert sm.send_ipc_command("reload", sock)
        assert wait_for(lambda: len(reloads) > before)
    finally:
        ui._ipc_stop.set()
        srv.close()


def test_tcp_port_ipc_fallback(make_ui, tmp_path):
    import tunedeck_gui.sidebar_main as sm

    ui = make_ui(daemon_mode=True)
    port_file = tmp_path / "deck.port"
    srv = sm._start_ipc_server(ui, port_file)
    try:
        assert srv is not None and port_file.read_text().strip().isdigit()
        assert sm.send_ipc_command("show", port_file)
        assert wait_for(ui.deck_visible)
    finally:
        ui._ipc_stop.set()
        srv.close()


def test_daemon_main_runs_qml_host(monkeypatch, tmp_path):
    """`tunedeck-sidebar` builds the QML host, not the old widget window."""
    import tunedeck_gui.sidebar_main as sm

    built = {}

    class FakeUi:
        def __init__(self, bridge, daemon_mode):
            built["daemon_mode"] = daemon_mode
            self.backend = None

        def show_deck(self):
            built["shown"] = True

        def close(self):
            built["closed"] = True

    class FakeApp:
        def setDesktopFileName(self, _):
            pass

        def setQuitOnLastWindowClosed(self, _):
            pass

        def exec(self):
            return 0

    class FakeBridge:
        def __init__(self, **_):
            pass

        def start(self, auto_connect):
            built["started"] = auto_connect

        def shutdown(self):
            built["bridge_down"] = True

    monkeypatch.setattr(sm, "send_ipc_command", lambda *a, **k: False)
    monkeypatch.setattr(sm, "check_linux_display_libs", lambda **k: None)
    monkeypatch.setattr(sm, "create_application", FakeApp)
    monkeypatch.setattr(sm, "quit_on_signals", lambda app: None)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(sm, "GuiControllerBridge", FakeBridge)
    monkeypatch.setattr(sm, "_start_ipc_server", lambda ui, path: None)
    monkeypatch.setattr(qml_app, "TuneDeckUi", FakeUi)
    assert sm.main(["--sim"]) == 0
    assert built == {"daemon_mode": True, "shown": True, "started": True, "closed": True, "bridge_down": True}


def test_run_gui_builds_standalone_studio(monkeypatch):
    import tunedeck_gui.app as app_mod

    built = {}

    class FakeUi:
        def __init__(self, bridge, with_deck, standalone_studio):
            built.update(with_deck=with_deck, standalone=standalone_studio)

        def open_studio(self, tab):
            built["tab"] = tab

        def close(self):
            built["closed"] = True

    class FakeApp:
        def exec(self):
            return 0

    class FakeBridge:
        def __init__(self, **_):
            pass

        def start(self, auto_connect):
            pass

        def shutdown(self):
            pass

    monkeypatch.setattr(app_mod, "create_application", FakeApp)
    monkeypatch.setattr(app_mod, "quit_on_signals", lambda app: None)
    monkeypatch.setattr(app_mod, "GuiControllerBridge", FakeBridge)
    monkeypatch.setattr(qml_app, "TuneDeckUi", FakeUi)
    assert app_mod.run_gui(simulate=True, initial_tab="health") == 0
    assert built == {"with_deck": False, "standalone": True, "tab": "health", "closed": True}


def test_non_hyprland_wayland_uses_plain_window_flag(qapp, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "wayland"))
    flags = deck_window_flags()
    assert (flags & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Window
    assert flags & Qt.WindowType.FramelessWindowHint
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "x")
    assert (deck_window_flags() & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Tool


def test_offscreen_disables_animations(qapp):
    assert qml_app.animations_enabled() is False


@pytest.mark.parametrize("anchor, expect_shift", [("bottom-left", True), ("bottom-right", True), ("left", False)])
def test_hyprland_deck_growth_keeps_bottom_edge(make_ui, monkeypatch, anchor, expect_shift):
    moves = []
    ui = make_ui()
    monkeypatch.setattr(qml_app, "is_hyprland", lambda: True)
    monkeypatch.setattr(qml_app, "move_window_relative", lambda dx, dy, title: moves.append((dx, dy, title)))
    ui.backend.snapshot.sidebar.anchor = anchor
    ui.show_deck()
    settle()
    base = ui.deck.height()
    ui.backend.setCustomizeMode(True)
    settle()
    grown = ui.deck.height()
    ui.backend.setCustomizeMode(False)
    settle()
    if expect_shift:
        assert moves == [(0, base - grown, "TuneDeck Sidebar"), (0, grown - base, "TuneDeck Sidebar")]
    else:
        assert moves == []


def test_close_is_idempotent_and_warning_free(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.open_studio("sound")
    ui.close()
    ui.close()
    assert ui.deck is None and ui.studio is None
    assert ui.qml_warnings == []


# ── Tray ────────────────────────────────────────────────────────────────────


@pytest.fixture
def tray_available(monkeypatch):
    from PySide6.QtWidgets import QSystemTrayIcon

    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))


def _menu_titles(menu):
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def _submenu(menu, title):
    act = next(a for a in menu.actions() if a.text() == title)
    return act.menu()


def test_tray_menu_mirrors_deck(make_ui, tray_available):
    ui = make_ui(daemon_mode=True)
    tray = ui.tray
    assert wait_for(lambda: tray._menu is not None)
    top = _menu_titles(tray._menu)
    assert top[0].startswith("JBL Tune 770NC")
    assert "Toggle Quick Deck" in top and "Quit TuneDeck" in top
    assert _menu_titles(_submenu(tray._menu, "Noise control")) == ["ANC", "Ambient Aware", "TalkThru", "Off"]
    assert _menu_titles(_submenu(tray._menu, "Quick actions")) == ["Focus Mode", "Quick Chat"]
    assert len(_menu_titles(_submenu(tray._menu, "EQ curves"))) == 3

    talk = next(a for a in _submenu(tray._menu, "Noise control").actions() if a.text() == "TalkThru")
    talk.trigger()
    assert wait_for(lambda: ui.backend.noiseMode == "talkthru")


def test_tray_toggle_action_rebuilds_menu_safely(make_ui, tray_available):
    """Toggling from the menu changes the menu itself; the rebuild is deferred
    so the emitting menu is never destroyed inside its own signal."""
    ui = make_ui(daemon_mode=True)
    tray = ui.tray
    assert wait_for(lambda: tray._menu is not None)
    first = tray._menu
    focus = next(a for a in _submenu(first, "Quick actions").actions() if a.text() == "Focus Mode")
    focus.trigger()  # toggled -> luaChanged -> refresh
    assert tray._menu is first, "menu must not be replaced synchronously"
    assert wait_for(lambda: tray._menu is not first)
    focus_now = next(a for a in _submenu(tray._menu, "Quick actions").actions() if a.text() == "Focus Mode")
    assert focus_now.isChecked() is True


def test_tray_status_updates_in_place_without_rebuild(make_ui, tray_available):
    ui = make_ui(daemon_mode=True)
    tray = ui.tray
    assert wait_for(lambda: tray._menu is not None)
    menu = tray._menu
    tray.refresh()
    settle()
    assert tray._menu is menu  # same structure -> no rebuild


def test_studio_only_tray_has_no_deck_toggle(make_ui, tray_available):
    ui = make_ui(with_deck=False)
    assert wait_for(lambda: ui.tray._menu is not None)
    assert "Toggle Quick Deck" not in _menu_titles(ui.tray._menu)


def test_tray_icon_renders_for_every_state(qapp):
    from tunedeck_gui.tray import create_dynamic_tray_icon

    for battery, connected, mode in ((80, True, NoiseMode.ANC), (10, True, NoiseMode.OFF), (-1, False, NoiseMode.OFF)):
        icon = create_dynamic_tray_icon(battery=battery, connected=connected, noise_mode=mode, accent_hex="#FF6600")
        assert not icon.isNull()


def test_builtin_presets_report_real_headroom(make_ui):
    """Boosted built-in curves need negative trim; the UI used to show 0.0 dB for all."""
    from jblpc.dsp import calculate_preamp_headroom

    ui = make_ui()
    presets = ui.backend.builtinPresets
    assert presets
    for p in presets:
        assert p["headroom"] == calculate_preamp_headroom(p["bands"])
    assert any(p["headroom"] < 0 for p in presets)


def test_customize_mode_tile_text_fits(make_ui):
    ui = make_ui()
    ui.show_deck()
    ui.backend.setCustomizeMode(True)
    settle()
    truncated = [
        lbl.property("text")
        for tile in visible_tiles(ui.deck).values()
        for lbl in _descendants(tile)
        if lbl.metaObject().className().startswith("QQuickLabel") and lbl.isVisible() and lbl.property("truncated")
    ]
    assert truncated == []


def test_status_file_follows_a_real_headset_only(make_ui, monkeypatch):
    ui = make_ui()
    b, state = ui.backend, ui.bridge.current_state
    path = Path(os.environ["XDG_RUNTIME_DIR"]) / "tunedeck-status.json"
    b._on_state(state)
    assert not path.exists()  # simulated values must not reach the desktop

    monkeypatch.setattr(ui.bridge, "simulate", False)
    state.battery_level, state.noise_mode, state.protocol_verified = 80, NoiseMode.ANC, True
    b._on_state(state)
    seen = json.loads(path.read_text())
    assert (seen["battery"], seen["noise_mode"], seen["noise_label"]) == (80, "anc", "ANC")
    assert {"key": "off", "label": "Off"} in seen["noise_modes"]

    state.protocol_verified = False  # read-only link: the mode is unknown
    b._on_state(state)
    seen = json.loads(path.read_text())
    assert seen["noise_mode"] is None and seen["noise_modes"] == []

    state.battery_case, state.charging = 40, ("case",)
    state.noise_mode_reported, state.battery_left, state.battery_right = True, 90, 70  # unless it is reported
    b._on_state(state)
    seen = json.loads(path.read_text())
    assert (seen["noise_mode"], seen["battery_left"], seen["battery_right"]) == ("anc", 90, 70)
    assert (seen["battery_case"], seen["charging"]) == (40, ["case"])

    state.connected = False
    b._on_state(state)
    assert not path.exists()


def test_status_file_is_removed_on_quit(make_ui, monkeypatch):
    ui = make_ui()
    monkeypatch.setattr(ui.bridge, "simulate", False)
    ui.backend._on_state(ui.bridge.current_state)
    path = Path(os.environ["XDG_RUNTIME_DIR"]) / "tunedeck-status.json"
    assert path.exists()
    ui.close()
    assert not path.exists()


@pytest.mark.parametrize("method, label", [("git", "Install"), ("windows_installer", "Open download page"), ("pacman", "")])
def test_update_dialog_only_offers_what_it_can_do(make_ui, method, label):
    from jblpc.updater import UpdateStatus

    ui = make_ui()
    ui.open_studio("sound")
    ui.backend._on_update_checked(UpdateStatus(True, True, method, "0.5.0", message="New version"))
    settle()
    button = items(ui.studio, "updateActionButton")[0]
    assert button.property("text") == label
    assert button.isVisible() == bool(label)
    assert ui.qml_warnings == []


def test_slider_moves_made_while_one_is_applied_are_merged(qapp, isolated_env):
    """Each change is a Bluetooth round trip on a speaker; a drag must not queue one per step."""
    from unittest.mock import Mock

    from tunedeck_gui.bridge import GuiControllerBridge

    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Go 4")
    try:
        queued = []
        bridge._spawn = queued.append
        bridge._controller = Mock(state=Mock(eq_bands=[0] * 5))
        for index, gain in ((0, 1), (0, 2), (3, -4), (9, 5)):
            bridge.set_eq_band(index, gain)
        for job in queued:
            job()
        bridge._controller.set_eq_bands.assert_called_once_with([2, 0, 0, -4, 0])
    finally:
        del bridge._spawn
        bridge.shutdown()
