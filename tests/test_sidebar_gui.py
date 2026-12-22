"""
Headless Qt6 tests for Caelestia dynamic theming, icons, fancy controls, and SidebarWindow.
"""

import json
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication

from jblpc.lua_engine import LuaEngine, ensure_default_lua_config
from jblpc.protocol import NoiseMode
from tunedeck_gui.__main__ import parse_args as parse_gui_args
from tunedeck_gui.app import create_application
from tunedeck_gui.bridge import GuiControllerBridge
from tunedeck_gui.caelestia_theme import build_sidebar_stylesheet, resolve_sidebar_palette
from tunedeck_gui.icons import get_qicon, render_icon_pixmap, render_mini_eq_pixmap
from tunedeck_gui.windows.sidebar_window import SidebarWindow, create_dynamic_tray_icon


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = create_application()
    return app


def test_caelestia_palette_resolution(tmp_path):
    """Caelestia scheme.json colors are parsed and overridden cleanly by Lua theme config."""
    scheme_file = tmp_path / "scheme.json"
    scheme_file.write_text(
        json.dumps(
            {
                "name": "catppuccin",
                "flavour": "macchiato",
                "colours": {
                    "base": "131317",
                    "surfaceContainer": "1f1f23",
                    "primary": "bac3ff",
                    "text": "e4e1e7",
                },
            }
        ),
        encoding="utf-8",
    )

    pal = resolve_sidebar_palette(
        caelestia_sync=True,
        lua_overrides={"accent": "#FF6600"},
        scheme_path=scheme_file,
    )
    assert pal.source == "caelestia+lua"
    assert pal.background == "#131317"
    assert pal.surface == "#1f1f23"
    assert pal.accent == "#FF6600"
    assert pal.text_primary == "#e4e1e7"

    qss = build_sidebar_stylesheet(pal, opacity=0.9)
    assert "#sidebarRoot" in qss
    assert "#FF6600" in qss


def test_caelestia_palette_fallback_when_missing(tmp_path):
    """Missing scheme.json falls back cleanly to TuneDeck default palette."""
    pal = resolve_sidebar_palette(
        caelestia_sync=True,
        scheme_path=tmp_path / "does_not_exist.json",
    )
    assert pal.source == "tunedeck-default"
    assert pal.accent == "#FF6600"


def test_vector_icon_engine_and_mini_eq_curve(qapp):
    """Crisp QPainter vector icons and mini EQ curve thumbnails render cleanly."""
    for key in ("anc", "ambient", "talkthru", "off", "bolt", "chat", "sliders", "health", "battery", "arrow_right", "arrow_left"):
        pm = render_icon_pixmap(key, size=24, color_hex="#BAC3FF")
        assert pm.isNull() is False
        assert get_qicon(key).isNull() is False

    eq_pm = render_mini_eq_pixmap([3, 2, 1, 0, -1, 0, 2, 3, 2, 1])
    assert eq_pm.isNull() is False


def test_gui_tab_cli_flag():
    """tunedeck-gui --tab accepts sound, eq, and health deep links."""
    args = parse_gui_args(["--sim", "--tab", "health"])
    assert args.sim is True
    assert args.tab == "health"


def test_sidebar_window_fancy_controls_and_customization(qapp, isolated_env, tmp_path):
    """SidebarWindow renders as a compact Quick Settings deck with inline sub-pages & customization."""
    lua_path = tmp_path / "init.lua"
    ensure_default_lua_config(lua_path)
    engine = LuaEngine(script_path=lua_path)

    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    win = SidebarWindow(bridge, lua_engine=engine, daemon_mode=True)

    assert len(win._action_widgets) == 3
    assert len(win._preset_buttons) == 3
    assert win.width() == 350
    assert win._stack.currentIndex() == win.PAGE_MAIN

    # Exercise state update & battery pill
    bridge.controller.connect()
    win._on_state_updated(bridge.controller.state)
    assert win._lbl_device.text() == "JBL Tune 770NC"
    assert "%" in win._battery_pill._pct_lbl.text()

    # Exercise inline sub-pages (Noise Control & EQ Curves)
    win._switch_page(win.PAGE_NOISE)
    assert win._stack.currentIndex() == win.PAGE_NOISE
    win._switch_page(win.PAGE_EQ)
    assert win._stack.currentIndex() == win.PAGE_EQ
    win._switch_page(win.PAGE_MAIN)

    # Exercise interactive volume bar + toast + badge
    win._vol_bar.set_value(72)
    assert win._vol_bar.value() == 72

    win._handle_lua_ui_cmd("badge:FOCUS")
    assert win._lbl_lua_badge.isHidden() is False
    assert win._lbl_lua_badge.text() == "FOCUS"

    win._handle_lua_ui_cmd("toast:Focus Mode|ANC enabled")
    assert win._toast_banner.isHidden() is False
    assert "Focus Mode" in win._toast_lbl.text()

    # Exercise Customize mode + icon/subtitle change + drag reorder
    win._btn_customize.setChecked(True)
    assert win._customize_mode is True
    win._on_icon_customized("focus_anc", "flame", "Deep Work", "ANC · 50%", False)
    assert any(
        a.icon == "flame" and a.label == "Deep Work" and a.subtitle == "ANC · 50%"
        for a in win.lua_snapshot.actions
    )

    win._on_actions_reordered("quick_chat", "focus_anc")
    assert win.lua_snapshot.actions[0].id == "quick_chat"

    win._btn_customize.setChecked(False)
    assert win._customize_mode is False

    # Dynamic tray icon rendering
    dyn_icon = create_dynamic_tray_icon(battery=45, connected=True, noise_mode=NoiseMode.ANC)
    assert dyn_icon.isNull() is False

    # Visibility toggle
    win.show_sidebar()
    assert win.isVisible() is True
    win.toggle_sidebar()
    assert win.isVisible() is False

    win.close()
    bridge.shutdown()


def test_pywal_theme_and_cross_platform_port_ipc(qapp, isolated_env, tmp_path, monkeypatch):
    """Pywal colors.json resolves cleanly and loopback .port IPC works on non-AF_UNIX hosts."""
    cache_home = tmp_path / "cache"
    wal_dir = cache_home / "wal"
    wal_dir.mkdir(parents=True)
    (wal_dir / "colors.json").write_text(
        json.dumps(
            {
                "special": {"background": "#101218", "foreground": "#eceff4"},
                "colors": {"color1": "#bf616a", "color4": "#88c0d0"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "empty_state"))
    pal = resolve_sidebar_palette(caelestia_sync=True)
    assert pal.source == "pywal"
    assert pal.accent == "#88c0d0"
    assert pal.accent_text == "#131317"

    # Exercise Windows-style TCP loopback IPC server & client
    import tunedeck_gui.sidebar_main as sm
    lua_path = tmp_path / "init.lua"
    ensure_default_lua_config(lua_path)
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    win = SidebarWindow(bridge, lua_engine=LuaEngine(script_path=lua_path), daemon_mode=True)
    port_file = tmp_path / "deck.port"
    srv = sm._start_ipc_server(win, port_file)
    assert srv is not None and port_file.exists()
    assert sm.send_ipc_command("toggle", port_file) is True
    win._ipc_stop.set()
    srv.close()
    win.close()
    bridge.shutdown()


def test_cross_platform_system_audio_backends(monkeypatch):
    """System audio helper supports wpctl, pactl (PulseAudio/Ubuntu/Fedora), and amixer gracefully."""
    import jblpc.system_audio as sa
    from types import SimpleNamespace

    monkeypatch.setattr(sa.sys, "platform", "linux")
    monkeypatch.setattr(sa.shutil, "which", lambda name: "/usr/bin/pactl" if name == "pactl" else None)

    calls = []
    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if "get-sink-volume" in cmd:
            return SimpleNamespace(returncode=0, stdout="Volume: front-left: 49152 /  75% / -7.50 dB")
        if "get-sink-mute" in cmd:
            return SimpleNamespace(returncode=0, stdout="Mute: yes")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(sa.subprocess, "run", fake_run)
    vol, muted = sa.get_system_volume()
    assert vol == 75
    assert muted is True
    assert sa.set_system_volume(55) is True
    assert ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "55%"] in calls


def test_builtin_themes_unified_with_web():
    """Built-in desktop presets match web themes with deliberate orange/lavender pairing."""
    from tunedeck_gui.caelestia_theme import BUILTIN_THEMES

    assert set(BUILTIN_THEMES) == {"onyx", "caelestia", "catppuccin", "nord", "amber"}

    onyx = resolve_sidebar_palette(caelestia_sync=False, lua_overrides={"preset": "onyx"})
    assert onyx.accent == "#FF6600"
    assert onyx.secondary == "#B8C1FF"

    mocha = resolve_sidebar_palette(caelestia_sync=True, lua_overrides={"preset": "catppuccin"})
    assert mocha.scheme_name == "Catppuccin Mocha"
    assert mocha.accent == "#CBA6F7"

    nord = resolve_sidebar_palette(preset_override="nord")
    assert nord.scheme_name == "Nordic Studio"
    assert nord.accent == "#88C0D0"


def test_run_gui_delegates_to_running_sidebar_ipc(monkeypatch):
    """tunedeck-gui delegates to a running Quick Deck daemon over IPC so both share RFCOMM/state."""
    import tunedeck_gui.app as app_mod
    import tunedeck_gui.sidebar_main as sm

    sent = []
    monkeypatch.setattr(sm, "send_ipc_command", lambda cmd, sock=None: sent.append(cmd) or True)

    def fail_bridge(*_a, **_kw):
        raise AssertionError("GuiControllerBridge should not be spawned when delegating via IPC")

    monkeypatch.setattr(app_mod, "GuiControllerBridge", fail_bridge)
    assert app_mod.run_gui(simulate=False, initial_tab="eq") == 0
    assert sent == ["studio:eq"]


def test_sidebar_studio_ipc_and_theme_sync(qapp, tmp_path, monkeypatch):
    """IPC 'studio:<tab>' opens Studio in-process and tray theme presets sync Studio's palette."""
    import time
    import tunedeck_gui.sidebar_main as sm

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))

    lua_path = tmp_path / "init.lua"
    ensure_default_lua_config(lua_path)
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    win = SidebarWindow(bridge, lua_engine=LuaEngine(script_path=lua_path), daemon_mode=True)

    port_file = tmp_path / "deck_studio.port"
    srv = sm._start_ipc_server(win, port_file)
    assert srv is not None
    try:
        assert sm.send_ipc_command("studio:eq", port_file) is True
        deadline = time.monotonic() + 2.0
        while win._studio_window is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)

        assert win._studio_window is not None
        assert win._studio_window.tabs.currentIndex() == 0

        win._set_theme_preset("amber")
        assert win._studio_window.palette.accent == "#FFB000"
        assert win._studio_window.palette.scheme_name == "Cyber Amber"
    finally:
        if win._studio_window is not None:
            win._studio_window.close()
        win._ipc_stop.set()
        srv.close()
        win.close()
        bridge.shutdown()


def test_linux_display_platform_selection(monkeypatch):
    """Hyprland prefers native Wayland; other Linux desktops prefer X11/XWayland when xcb-cursor exists."""
    import ctypes.util
    import tunedeck_gui.app as app_mod

    monkeypatch.setattr(app_mod.sys, "platform", "linux")

    # 1. Hyprland Wayland -> native wayland
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(ctypes.util, "find_library", lambda _name: "libxcb-cursor.so.0")
    assert app_mod.check_linux_display_libs(prefer_wayland=True) is None
    assert app_mod.os.environ["QT_QPA_PLATFORM"] == "wayland"

    # 2. Non-Hyprland Linux with DISPLAY + xcb-cursor -> keep xcb (QT_QPA_PLATFORM unset)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    assert app_mod.check_linux_display_libs(prefer_wayland=False) is None
    assert "QT_QPA_PLATFORM" not in app_mod.os.environ

    # 3. Non-Hyprland pure Wayland (no xcb-cursor) -> fallback to wayland
    monkeypatch.setattr(ctypes.util, "find_library", lambda _name: None)
    assert app_mod.check_linux_display_libs(prefer_wayland=False) is None
    assert app_mod.os.environ["QT_QPA_PLATFORM"] == "wayland"


def test_sidebar_non_hyprland_wayland_uses_window_flag_and_no_fade(qapp, tmp_path, monkeypatch):
    """On non-Hyprland Wayland, SidebarWindow uses Qt.Window (not Tool) and disables opacity anims."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "wayland"))

    lua_path = tmp_path / "init.lua"
    ensure_default_lua_config(lua_path)
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    win = SidebarWindow(bridge, lua_engine=LuaEngine(script_path=lua_path), daemon_mode=False)
    try:
        flags = win.windowFlags()
        assert (flags & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Window
        assert win._animations_enabled() is False
    finally:
        win.close()
        bridge.shutdown()


# ── Deck geometry & state across reload / customize (regressions) ───────────
#
# Reload and customize rebuild the tile grid while the deck is visible. Qt only
# shows widgets added to a visible layout on the next event-loop pass, so the
# deck used to measure itself too early: Reload collapsed it to the 240 px floor
# (sliders overlapping, tiles cut off) and leaving customize mode kept the
# taller customize height.


@pytest.fixture
def shown_deck(qapp, isolated_env, tmp_path):
    from PySide6.QtTest import QTest

    lua_path = tmp_path / "init.lua"
    ensure_default_lua_config(lua_path)
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    win = SidebarWindow(bridge, lua_engine=LuaEngine(script_path=lua_path), daemon_mode=True)
    win._animations_enabled = lambda: False  # assert final geometry, not tween frames
    bridge.controller.connect()
    win._on_state_updated(bridge.controller.state)
    win.show()
    QTest.qWait(50)

    def settle():
        QTest.qWait(50)
        return win.height(), max(240, win._root.sizeHint().height())

    yield win, settle
    win._closing = True
    win.close()


def test_reload_keeps_deck_sized_to_content(shown_deck):
    win, settle = shown_deck
    height, want = settle()
    assert height == want
    for _ in range(3):
        win._btn_reload.click()
        height, after = settle()
        assert after == want, "reload must not change the content"
        assert height == want, f"deck collapsed to {height}px after reload (content needs {want}px)"


def test_customize_toggle_grows_then_restores_height(shown_deck):
    win, settle = shown_deck
    base, _ = settle()
    win._btn_customize.setChecked(True)
    grown, want = settle()
    assert grown == want and grown > base  # customize bar adds a row
    win._btn_reload.click()                # reload while customizing
    assert settle()[0] == grown
    win._btn_customize.setChecked(False)
    assert settle()[0] == base, "leaving customize mode must drop the extra height"


def test_lua_slider_value_survives_reload(shown_deck):
    win, settle = shown_deck

    def cap_slider():
        return next(w for w in win._action_widgets if getattr(w, "action_id", None) == "safe_cap")

    assert cap_slider().value() == 65  # script default on first build
    win._on_lua_slider_committed("safe_cap", 40)
    win._btn_reload.click()
    settle()
    assert cap_slider().value() == 40
    win._btn_customize.setChecked(True)
    settle()
    assert cap_slider().value() == 40


def test_hidden_controls_are_dimmed_in_customize_mode(shown_deck):
    win, settle = shown_deck
    win.lua.update_ui_override(action_id="quick_chat", icon="chat", label="Quick Chat", subtitle="", hidden=True)
    win.reload_lua()
    settle()
    assert "quick_chat" not in [w.action_id for w in win._action_widgets]  # hidden outside customize

    win._btn_customize.setChecked(True)
    settle()
    tiles = {w.action_id: w for w in win._action_widgets}
    assert tiles["quick_chat"].graphicsEffect() is not None
    assert tiles["quick_chat"].graphicsEffect().opacity() < 1
    assert tiles["focus_anc"].graphicsEffect() is None


@pytest.mark.parametrize("anchor, expect_shift", [("bottom-left", True), ("bottom-right", True), ("left", False)])
def test_hyprland_deck_growth_keeps_bottom_edge(shown_deck, monkeypatch, anchor, expect_shift):
    import tunedeck_gui.windows.sidebar_window as sw

    win, settle = shown_deck
    moves = []
    monkeypatch.setattr(sw, "move_window_relative", lambda dx, dy, title: moves.append((dx, dy, title)))
    monkeypatch.setattr(SidebarWindow, "_is_hyprland_wayland", staticmethod(lambda: True))
    win.lua_snapshot.sidebar.anchor = anchor

    base, _ = settle()
    win._btn_customize.setChecked(True)
    grown, _ = settle()
    win._btn_customize.setChecked(False)
    settle()

    if expect_shift:
        # Grow -> shift up by the delta; shrink back -> shift down by the same delta.
        assert moves == [(0, base - grown, "TuneDeck Sidebar"), (0, grown - base, "TuneDeck Sidebar")]
    else:
        assert moves == []


# ── Duplicate daemon launches (systemd restart loop regression) ─────────────
#
# A second `tunedeck-sidebar --daemon` used to send "reclaim", which reloads
# init.lua and rebuilds every tile; the shipped unit's Restart=always relaunched
# that duplicate every 2 s, so a running deck was rebuilt mid-interaction.


def _wait_for(cond, timeout_ms: int = 3000) -> bool:
    """Pump the Qt loop until ``cond()`` is truthy (PySide6 lacks QTest.qWaitFor)."""
    import time

    from PySide6.QtTest import QTest

    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if cond():
            return True
        QTest.qWait(10)
    return bool(cond())


def test_duplicate_daemon_sends_cheap_reconnect_and_exits_zero(monkeypatch):
    import tunedeck_gui.sidebar_main as sm

    sent = []
    monkeypatch.setattr(sm, "send_ipc_command", lambda cmd, sock=None: sent.append(cmd) or True)
    monkeypatch.setattr(sm, "create_application", lambda: pytest.fail("duplicate daemon must not start a GUI"))
    assert sm.main(["--daemon"]) == 0  # 0 => Restart=on-failure does not relaunch
    assert sent == ["reconnect"]


def test_reconnect_ipc_never_reloads_lua(shown_deck, monkeypatch, tmp_path):
    import tunedeck_gui.sidebar_main as sm
    from PySide6.QtTest import QTest

    win, settle = shown_deck
    reloads, probes = [], []
    monkeypatch.setattr(win, "reload_lua", lambda: reloads.append(1))
    monkeypatch.setattr(win.bridge, "probe_and_connect_async", lambda: probes.append(1))
    monkeypatch.setattr(win.bridge, "simulate", False)
    monkeypatch.setattr(type(win.bridge.controller), "connected", property(lambda self: False))

    port_file = tmp_path / "deck.sock"  # never the user's live deck socket
    srv = sm._start_ipc_server(win, port_file)
    try:
        for _ in range(5):  # a restart loop hammering the socket
            assert sm.send_ipc_command("reconnect", port_file) is True
        assert _wait_for(lambda: probes), "reconnect command never dispatched"
        QTest.qWait(200)  # let the remaining commands drain through the dispatcher
    finally:
        win._ipc_stop.set()
        srv.close()
    assert reloads == []
    assert len(probes) == 1, "reconnects share the hotplug rate limit"


def test_reconnect_is_noop_when_connected(shown_deck, monkeypatch):
    win, _ = shown_deck
    probes = []
    monkeypatch.setattr(win.bridge, "probe_and_connect_async", lambda: probes.append(1))
    monkeypatch.setattr(win.bridge, "simulate", False)
    win.ensure_connected()  # sim controller is connected by the fixture
    assert probes == []


def test_reload_ipc_reloads_lua(shown_deck, monkeypatch, tmp_path):
    import tunedeck_gui.sidebar_main as sm
    from PySide6.QtTest import QTest

    win, _ = shown_deck
    reloads = []
    monkeypatch.setattr(win, "reload_lua", lambda: reloads.append(1))
    port_file = tmp_path / "deck.sock"  # never the user's live deck socket
    srv = sm._start_ipc_server(win, port_file)
    try:
        assert sm.send_ipc_command("reload", port_file) is True
        assert _wait_for(lambda: reloads), "reload command never dispatched"
    finally:
        win._ipc_stop.set()
        srv.close()
    assert reloads == [1]
