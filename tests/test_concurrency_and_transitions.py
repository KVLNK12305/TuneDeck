"""
Regression tests for RFCOMM serialization, bridge concurrency, atomic Lua state,
Windows backslash safe_require, and hotkey/daemon argument parsing.
"""

import os
import sys
import threading
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication

from jblpc.lua_engine import LuaEngine, find_lua_binary
from jblpc.protocol import (
    FRAME_TYPE_RESPONSE,
    MAGIC_BYTE,
    OP_NOISE_GET,
    NoiseMode,
)
from tests.conftest import FakeBluetoothConnection, FakeRFCOMMSocket
from tunedeck_gui.app import create_application
from tunedeck_gui.bridge import GuiControllerBridge


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = create_application()
    return app


def test_bluetooth_connection_thread_safe_io():
    """Concurrent send/receive calls on BluetoothConnection are serialized without buffer corruption."""
    # Response frame: MAGIC(0x05), RSP(0x5B), len=6, op=0x0901, payload=05 00 00 01 (ANC)
    frame = bytes([MAGIC_BYTE, FRAME_TYPE_RESPONSE, 6, 0, 0x01, 0x09, 0x05, 0x00, 0x00, 0x01])
    fake_sock = FakeRFCOMMSocket(response_queue=[frame] * 20)
    conn = FakeBluetoothConnection("11:22:33:44:55:66", fake_socket=fake_sock)
    assert conn.connect() is True

    errors = []
    received_counts = []

    def _sender():
        try:
            for _ in range(10):
                conn.send_command(OP_NOISE_GET, b"\x05\x00")
        except Exception as exc:
            errors.append(exc)

    def _receiver():
        try:
            for _ in range(10):
                frames = conn.receive(timeout=0.05)
                received_counts.append(len(frames))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_sender), threading.Thread(target=_receiver)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    assert not errors
    assert len(fake_sock.sent_data) == 10
    assert sum(received_counts) >= 1


def test_bridge_serializes_commands_and_handoff(qapp, isolated_env):
    """GuiControllerBridge serializes controller work and disconnects cleanly before handoff."""
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    bridge.start(auto_connect=True)

    t0 = time.time()
    while not bridge.current_state.connected and (time.time() - t0 < 1.0):
        qapp.processEvents()
        time.sleep(0.01)
    assert bridge.current_state.connected is True

    # Rapidly enqueue conflicting commands; all execute sequentially on single worker
    bridge.set_noise_mode(NoiseMode.ANC)
    bridge.set_noise_mode(NoiseMode.TALKTHRU)
    bridge.set_noise_mode(NoiseMode.OFF)

    handoff_tabs = []
    bridge.signals.handoff_ready.connect(handoff_tabs.append)
    bridge.request_handoff("eq")

    t1 = time.time()
    while not handoff_tabs and (time.time() - t1 < 1.0):
        qapp.processEvents()
        time.sleep(0.01)

    assert handoff_tabs == ["eq"]
    assert bridge.current_state.noise_mode == NoiseMode.OFF
    bridge.shutdown()


def test_lua_atomic_state_and_windows_backslash_require(isolated_env, tmp_path):
    """Lua safe_require handles backslash paths and concurrent state writes stay valid JSON."""
    lua_bin = find_lua_binary()
    if not lua_bin:
        pytest.skip("No lua or luajit binary installed")

    mod_dir = tmp_path / "lua"
    mod_dir.mkdir()
    (mod_dir / "helper.lua").write_text('return { tag = "win_ok" }\n', encoding="utf-8")

    init_path = tmp_path / "init.lua"
    init_path.write_text(
        """
        local h = require("helper")
        return {
            hooks = {
                on_connect = function(ev, api)
                    api.set_state("tag", h.tag)
                    api.log(h.tag)
                end
            }
        }
        """,
        encoding="utf-8",
    )

    # Pass explicit Windows-style backslash path string when on Windows, or verify normal Path
    engine = LuaEngine(script_path=init_path, lua_binary=lua_bin)
    snap = engine.reload()
    assert snap.ok is True, snap.error

    # Exercise backslash splitting directly in runner.lua via subprocess
    # Only meaningful on Windows: on POSIX a backslash path is just a nonexistent filename.
    if sys.platform.startswith("win"):
        win_style = str(init_path).replace("/", "\\")
        engine.script_path = type(init_path)(win_style)
        actions, err = engine.trigger_hook("on_connect", {})
        assert err is None
        assert actions == [{"type": "log", "message": "win_ok"}]
    else:
        actions, err = engine.trigger_hook("on_connect", {})
        assert err is None
        assert actions == [{"type": "log", "message": "win_ok"}]

    # Concurrent save_state / update_ui_override calls must never corrupt state JSON
    errs = []

    def _writer(idx: int):
        try:
            for j in range(15):
                engine.update_ui_override(action_id=f"a{idx}", label=f"Lbl-{j}")
        except Exception as exc:
            errs.append(exc)

    ws = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for w in ws:
        w.start()
    for w in ws:
        w.join(timeout=5.0)

    assert not errs
    loaded = engine.load_state()
    assert isinstance(loaded.get("_ui"), dict)


def test_hotkey_parsing_and_daemon_args():
    """Global hotkey parser and deck daemon flags (mapped commands: test_qml_gui.py)."""
    from tunedeck_gui.sidebar_main import parse_args as parse_sidebar_args
    from tunedeck_gui.win_hotkeys import MOD_ALT, MOD_CONTROL, MOD_WIN, parse_hotkey

    assert parse_hotkey("Ctrl+Alt+J") == (MOD_CONTROL | MOD_ALT, ord("J"))
    assert parse_hotkey("Win+F9") == (MOD_WIN, 0x70 + 8)
    assert parse_hotkey("none") is None
    assert parse_hotkey("J") is None  # modifier required for global hotkey

    sb_args = parse_sidebar_args(["--daemon", "--replace"])
    assert sb_args.daemon is True and sb_args.replace is True
    assert parse_sidebar_args(["--quit"]).quit is True
