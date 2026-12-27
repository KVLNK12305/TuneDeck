"""
Unit tests for the sandboxed Lua scripting engine (jblpc.lua_engine).

Exercises real LuaJIT / Lua execution, sandbox isolation, timeout protection,
persistent state, sandboxed local require, rate-limiting, EQ gain clamping,
UI customization persistence, and safe action dispatching.
"""

from pathlib import Path

import pytest

from jblpc.controller import HeadsetController
from jblpc.lua_engine import (
    LuaEngine,
    ensure_default_lua_config,
    find_lua_binary,
)
from jblpc.protocol import NoiseMode


@pytest.fixture
def lua_bin():
    b = find_lua_binary()
    if not b:
        pytest.skip("No lua or luajit binary installed")
    return b


def test_default_init_lua_loads_cleanly(tmp_path, lua_bin, monkeypatch):
    """The bundled default_init.lua must parse and expose sidebar, presets, actions, and hooks."""
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    dest = tmp_path / "init.lua"
    ensure_default_lua_config(dest)
    assert dest.exists()

    engine = LuaEngine(script_path=dest, lua_binary=lua_bin)
    snap = engine.reload()

    assert snap.ok is True, f"Lua error: {snap.error}"
    assert snap.sidebar.anchor == "auto"
    assert snap.sidebar.width == 350
    assert snap.sidebar.height == 340
    assert snap.sidebar.caelestia_sync is True
    assert len(snap.presets) == 3
    assert snap.presets[0].id == "warm_tilt"
    assert snap.presets[0].headroom_db == -3.0
    assert len(snap.actions) == 3
    assert snap.actions[0].icon == "bolt"
    assert snap.actions[0].subtitle == "ANC · 60%"
    assert "on_connect" in snap.hooks


def test_lua_sandbox_blocks_os_execute_and_io_popen(tmp_path, lua_bin):
    """Dangerous stdlib functions (os.execute, io.popen, debug) must be nil in sandbox."""
    script = tmp_path / "evil.lua"
    script.write_text(
        """
        return {
            hooks = {
                on_connect = function(ev, api)
                    if os.execute ~= nil then error("os.execute leaked!") end
                    if io ~= nil then error("io leaked!") end
                    if debug ~= nil then error("debug leaked!") end
                    api.log("sandbox_verified")
                end
            }
        }
        """,
        encoding="utf-8",
    )
    engine = LuaEngine(script_path=script, lua_binary=lua_bin)
    snap = engine.reload()
    assert snap.ok is True

    actions, err = engine.trigger_hook("on_connect", {})
    assert err is None
    assert actions == [{"type": "log", "message": "sandbox_verified"}]


def test_lua_infinite_loop_timeout(tmp_path, lua_bin):
    """Infinite loops in user Lua hooks must be killed by timeout without hanging."""
    script = tmp_path / "loop.lua"
    script.write_text(
        """
        return {
            hooks = {
                on_connect = function()
                    while true do end
                end
            }
        }
        """,
        encoding="utf-8",
    )
    engine = LuaEngine(script_path=script, lua_binary=lua_bin, timeout_s=0.3)
    snap = engine.reload()
    assert snap.ok is True

    actions, err = engine.trigger_hook("on_connect", {})
    assert err is not None
    assert "timed out" in err.lower()
    assert actions == []


def test_lua_eq_clamping_and_rate_limiting(isolated_env, tmp_path, lua_bin):
    """EQ bands from Lua are clamped to [-12, +12] and rapid hardware commands are rate-limited."""
    script = tmp_path / "spam.lua"
    script.write_text(
        """
        return {
            presets = {
                { id = "extreme", name = "Extreme", bands = { 50, -50, 0, 0, 0, 0, 0, 0, 0, 0 } }
            },
            hooks = {
                on_connect = function(ev, api)
                    api.set_noise_mode("anc")
                    api.set_noise_mode("ambient") -- should be rate-limited
                    api.set_eq_bands({ 25, -25, 0, 0, 0, 0, 0, 0, 0, 0 }) -- also rate-limited
                end
            }
        }
        """,
        encoding="utf-8",
    )
    engine = LuaEngine(script_path=script, lua_binary=lua_bin, min_hw_interval_s=1.0)
    snap = engine.reload()
    assert snap.ok is True
    assert snap.presets[0].bands == [12, -12, 0, 0, 0, 0, 0, 0, 0, 0]
    assert snap.presets[0].headroom_db == -12.0

    ctrl = HeadsetController(simulate=True, model_id="tune_770nc")
    ctrl.connect()

    actions, err = engine.trigger_hook("on_connect", {})
    assert err is None
    logs = []
    executed = engine.apply_actions(actions, ctrl, log_fn=logs.append)
    assert executed == ["set_noise_mode:anc"]
    assert ctrl.state.noise_mode == NoiseMode.ANC
    assert any("Rate-limited" in line for line in logs)


def test_lua_blocks_unsafe_or_unknown_actions(isolated_env):
    """apply_actions must ignore unknown/unsafe action types (e.g. raw opcodes or power_off)."""
    engine = LuaEngine(script_path=Path("/nonexistent/init.lua"))
    ctrl = HeadsetController(simulate=True, model_id="tune_770nc")
    ctrl.connect()

    logs = []
    executed = engine.apply_actions(
        [
            {"type": "power_off"},
            {"type": "raw_rfcomm", "hex": "055A02000401"},
            {"type": "log", "message": "safe"},
        ],
        ctrl,
        log_fn=logs.append,
    )
    assert executed == ["log"]
    assert ctrl.connected is True
    assert any("Ignored unknown/unsafe" in line for line in logs)


def test_lua_custom_action_and_persistent_state(isolated_env, tmp_path, lua_bin):
    """Clicking a custom Lua action executes its callback, dispatches toasts/badges, and persists state."""
    ensure_default_lua_config(tmp_path / "init.lua")
    engine = LuaEngine(script_path=tmp_path / "init.lua", lua_binary=lua_bin)
    engine.reload()

    ctrl = HeadsetController(simulate=True, model_id="tune_770nc")
    ctrl.connect()
    ctrl.set_noise_mode(NoiseMode.OFF)

    actions, err = engine.trigger_hook(
        "on_action",
        {"action_id": "focus_anc", "value": True, "device": {"has_anc": True}},
    )
    assert err is None
    ui_events = []
    executed = engine.apply_actions(actions, ctrl, ui_callback=ui_events.append)
    assert "set_noise_mode:anc" in executed
    assert "set_badge:FOCUS" in executed
    assert "toast" in executed
    assert "badge:FOCUS" in ui_events
    assert any(ev.startswith("toast:Focus Mode|") for ev in ui_events)
    assert ctrl.state.noise_mode == NoiseMode.ANC
    assert engine.load_state().get("focus_enabled") is True


def test_lua_ui_customization_and_sandboxed_require(isolated_env, tmp_path, lua_bin):
    """Sandboxed require loads local modules under <config>/lua/, and UI overrides persist cleanly."""
    mod_dir = tmp_path / "lua"
    mod_dir.mkdir()
    (mod_dir / "my_presets.lua").write_text(
        'return { id = "custom_calm", name = "Calm", bands = { 1, 1, 0, 0, 0, 0, 0, 0, -1, -1 } }\n',
        encoding="utf-8",
    )

    script = tmp_path / "init.lua"
    script.write_text(
        """
        local calm = require("my_presets")
        return {
            presets = { calm },
            actions = {
                { id = "a1", type = "button", icon = "music", label = "First" },
                { id = "a2", type = "button", icon = "moon", label = "Second" },
            },
            hooks = {
                on_connect = function(ev, api)
                    local ok_escape = pcall(require, "../etc/passwd")
                    if ok_escape then error("Directory traversal must fail!") end
                    api.log("ok")
                end
            }
        }
        """,
        encoding="utf-8",
    )
    engine = LuaEngine(script_path=script, lua_binary=lua_bin)
    snap = engine.reload()
    assert snap.ok is True, snap.error
    assert snap.presets[0].name == "Calm"
    assert [a.id for a in snap.actions] == ["a1", "a2"]

    _, err = engine.trigger_hook("on_connect", {})
    assert err is None

    # Save drag-reorder + icon customization
    engine.update_ui_override(action_order=["a2", "a1"], action_id="a2", icon="flame", label="Sub")
    snap2 = engine.reload()
    assert [a.id for a in snap2.actions] == ["a2", "a1"]
    assert snap2.actions[0].icon == "flame"
    assert snap2.actions[0].label == "Sub"


def test_builtin_fallback_works_without_lua_binary(isolated_env, tmp_path):
    """When LuaJIT/Lua isn't installed (e.g. fresh Windows/Ubuntu), Quick Deck still runs built-in controls."""
    engine = LuaEngine(script_path=tmp_path / "init.lua", lua_binary="")
    engine.lua_binary = None
    snap = engine.reload()

    assert snap.ok is True
    assert len(snap.presets) == 3
    assert [a.id for a in snap.actions] == ["focus_anc", "quick_chat", "safe_cap"]

    ctrl = HeadsetController(simulate=True, model_id="tune_770nc")
    ctrl.connect()
    actions, err = engine.trigger_hook("on_action", {"action_id": "focus_anc", "value": True, "device": {"has_anc": True}})
    assert err is None
    ui_events = []
    executed = engine.apply_actions(actions, ctrl, ui_callback=ui_events.append)
    assert "set_noise_mode:anc" in executed
    assert "set_badge:FOCUS" in executed
    assert "toast" in executed


def test_lua_utf8_roundtrip_without_mojibake(isolated_env, tmp_path, lua_bin):
    """Non-ASCII UTF-8 characters (e.g. middle dot '·') roundtrip cleanly without cp1252 mojibake."""
    dest = tmp_path / "init.lua"
    ensure_default_lua_config(dest)
    # Prepend UTF-8 BOM (as Windows PowerShell 5.1 Set-Content -Encoding UTF8 does)
    dest.write_bytes(b"\xef\xbb\xbf" + dest.read_bytes())

    engine = LuaEngine(script_path=dest, lua_binary=lua_bin)
    snap = engine.reload()
    assert snap.ok is True, f"BOM/UTF-8 reload error: {snap.error}"
    assert snap.actions[0].subtitle == "ANC · 60%"
    assert snap.actions[1].subtitle == "TalkThru · 25%"

    actions, err = engine.trigger_hook(
        "on_action",
        {"action_id": "focus_anc", "value": True, "device": {"has_anc": True}},
    )
    assert err is None
    assert any(a.get("body") == "ANC · 60%" for a in actions if a.get("type") == "toast")


# ── Safe Volume Cap: a ceiling, never a volume knob ─────────────────────────
#
# Regression: dragging the shield "Safe Volume Cap" slider used to call
# set_system_volume(val) unconditionally, so the OS volume followed the cap
# slider up and down. A cap may only ever *lower* a volume that is above it.


def _volume_writes(actions):
    return [a["percent"] for a in actions if a.get("type") == "set_system_volume"]


@pytest.fixture
def default_engine(isolated_env, tmp_path, lua_bin):
    dest = tmp_path / "init.lua"
    ensure_default_lua_config(dest)
    engine = LuaEngine(script_path=dest, lua_binary=lua_bin)
    assert engine.reload().ok
    return engine


@pytest.mark.parametrize(
    "cap, current, expected",
    [
        (65, 40, []),      # quieter than the cap: untouched
        (65, 65, []),      # exactly at the cap: untouched
        (65, 66, [65]),    # just above: pulled down to the cap
        (20, 100, [20]),   # minimum cap from full volume
        (85, 10, []),      # raising the cap never raises the volume
        (50, None, []),    # mixer unavailable: never guess a level
    ],
)
def test_safe_cap_slider_only_lowers_volume_above_cap(default_engine, cap, current, expected):
    actions, err = default_engine.trigger_hook(
        "on_action", {"action_id": "safe_cap", "value": cap, "device": {"system_volume": current}}
    )
    assert err is None
    assert _volume_writes(actions) == expected
    assert default_engine.load_state()["volume_cap"] == cap


def test_safe_cap_enforced_when_volume_raised_past_it(default_engine):
    default_engine.trigger_hook("on_action", {"action_id": "safe_cap", "value": 50, "device": {"system_volume": 30}})

    below, err = default_engine.trigger_hook("on_volume_change", {"volume": 45})
    assert err is None and _volume_writes(below) == []

    above, err = default_engine.trigger_hook("on_volume_change", {"volume": 80})
    assert err is None
    assert _volume_writes(above) == [50]
    assert any(a.get("type") == "toast" for a in above)


def test_volume_change_without_cap_set_is_untouched(default_engine):
    actions, err = default_engine.trigger_hook("on_volume_change", {"volume": 100})
    assert err is None
    assert _volume_writes(actions) == []


@pytest.mark.parametrize(
    "cap, current, expected",
    [(65, 40, []), (65, 90, [65]), (85, 10, []), (50, None, []), (50, True, [])],
)
def test_safe_cap_builtin_fallback_is_a_ceiling(isolated_env, tmp_path, cap, current, expected):
    engine = LuaEngine(script_path=tmp_path / "init.lua", lua_binary="")
    engine.lua_binary = None
    engine.reload()
    actions, err = engine.trigger_hook(
        "on_action", {"action_id": "safe_cap", "value": cap, "device": {"system_volume": current}}
    )
    assert err is None
    assert _volume_writes(actions) == expected


def test_starter_deck_config_is_desktop_neutral(tmp_path, monkeypatch):
    from jblpc import lua_engine

    monkeypatch.setattr(lua_engine.sys, "platform", "linux")
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert 'anchor = "auto"' in lua_engine.ensure_default_lua_config(tmp_path / "a.lua").read_text()
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "x")
    assert 'anchor = "bottom-left"' in lua_engine.ensure_default_lua_config(tmp_path / "b.lua").read_text()


def test_headset_pictures(tmp_path, lua_bin):
    from tunedeck_gui.device_art import headset_art

    picture = tmp_path / "left bud.png"
    picture.touch()
    script = tmp_path / "init.lua"
    script.write_text(
        'return { headsets = { { style = "stem" }, "junk", '
        '{ match = "acme", style = "../x", color = "red\\"/>", left = "' + picture.as_posix() + '", case = "/missing.png" }, '
        '{ match = "Nord", color = "#EEECE6" } } }'
    )
    snap = LuaEngine(script_path=script, lua_binary=lua_bin).reload()
    assert snap.ok and len(snap.headsets) == 2  # an entry needs a match
    assert headset_art("Acme Buds", snap.headsets) == {"style": "bean", "color": "#4a4d55", "left": picture.as_uri()}
    assert headset_art("OnePlus Nord Buds 3", snap.headsets) == {"style": "nord", "color": "#EEECE6"}
    assert headset_art("JBL Tune Beam", [])["style"] == "stem"
