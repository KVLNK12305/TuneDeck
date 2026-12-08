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


def test_default_init_lua_loads_cleanly(tmp_path, lua_bin):
    """The bundled default_init.lua must parse and expose sidebar, presets, actions, and hooks."""
    dest = tmp_path / "init.lua"
    ensure_default_lua_config(dest)
    assert dest.exists()

    engine = LuaEngine(script_path=dest, lua_binary=lua_bin)
    snap = engine.reload()

    assert snap.ok is True, f"Lua error: {snap.error}"
    assert snap.sidebar.anchor == "bottom-left"
    assert snap.sidebar.width == 350
    assert snap.sidebar.height == 340
    assert snap.sidebar.caelestia_sync is True
    assert len(snap.presets) == 3
    assert snap.presets[0].id == "harman_warm"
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
