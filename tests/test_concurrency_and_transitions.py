"""
Regression tests for RFCOMM serialization, bridge concurrency, atomic Lua state,
Windows backslash safe_require, and hotkey/daemon argument parsing.
"""

import os
import subprocess
import sys
import threading
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication

from jblpc.controller import HeadsetController
from jblpc.lua_engine import LuaEngine, find_lua_binary
from jblpc.protocol import (
    FRAME_TYPE_RESPONSE,
    MAGIC_BYTE,
    OP_NOISE_GET,
    NoiseMode,
    edit_config,
    load_config,
    save_config,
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


# ── Slow connects, refused commands and lost links ──────────────────────────


class SlowController:
    """A hardware controller whose connect() blocks until cancelled or released."""

    def __init__(self, link_up=True, blocks=False):
        self.state = HeadsetController(simulate=True, model_id="tune_255nc").state
        self.connect_cancelled = threading.Event()
        self.started, self.release = threading.Event(), threading.Event()
        self.link_up, self.blocks, self.disconnects, self.last_error = link_up, blocks, 0, None

    @property
    def connected(self):
        self.state.connected = self.state.connected and self.link_up
        return self.state.connected

    def connect(self):
        self.started.set()
        while self.blocks and not self.release.is_set():
            if self.connect_cancelled.wait(0.01):
                self.last_error = "cancelled"
                return False
        self.state.connected = True
        return True

    def cancel_connect(self):
        self.connect_cancelled.set()

    def disconnect(self):
        self.disconnects += 1
        self.state.connected = False

    def poll_battery(self):
        return 50

    def power_off(self):
        self.last_error = "refused"
        return False


@pytest.fixture
def hw_bridge(qapp, isolated_env, monkeypatch):
    bridge = GuiControllerBridge(simulate=False)
    bridge.made, bridge.seen = [SlowController()], []
    bridge._controller = bridge.made[0]

    def _new():
        bridge.made.append(SlowController(blocks=True))
        return bridge.made[-1]

    monkeypatch.setattr(bridge, "_new_controller", _new)
    bridge.signals.connection_changed.connect(lambda ok, msg: bridge.seen.append((ok, msg)))
    bridge.signals.error_occurred.connect(lambda msg: bridge.seen.append(("error", msg)))
    yield bridge
    bridge.shutdown()


def drain(qapp, bridge):
    """Wait until the worker has run everything queued so far, then deliver its signals."""
    bridge._executor.submit(lambda: None).result(timeout=5)
    qapp.processEvents()


def test_ui_thread_stays_free_while_switching_models(qapp, hw_bridge):
    hw_bridge.switch_model("JBL Tune 780NC")
    deadline = time.monotonic() + 3
    while len(hw_bridge.made) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    new = hw_bridge.made[1]
    assert new.started.wait(3)
    t0 = time.monotonic()
    assert hw_bridge.controller is new  # takes the lock the UI thread needs
    assert time.monotonic() - t0 < 0.5
    assert hw_bridge.made[0].disconnects == 1
    t0 = time.monotonic()
    hw_bridge.shutdown()  # must cut the connect short, and release the headset
    assert time.monotonic() - t0 < 2
    assert new.disconnects == 1


def test_refused_power_off_is_an_error_not_a_success(qapp, hw_bridge):
    hw_bridge.connect_device()
    hw_bridge.power_off()
    drain(qapp, hw_bridge)
    assert hw_bridge.seen == [(True, "Connected"), ("error", "refused")]


def test_lost_link_is_reported_once(qapp, hw_bridge):
    hw_bridge.connect_device()
    drain(qapp, hw_bridge)
    ctrl = hw_bridge.made[0]
    ctrl.link_up = False
    assert ctrl.connected is False  # the hotplug timer may notice first
    for _ in range(2):
        hw_bridge._on_poll_tick()
        drain(qapp, hw_bridge)
    assert hw_bridge.seen[1:] == [(False, "Connection to the headset was lost.")]
    assert ctrl.disconnects == 1


def test_worker_exceptions_reach_the_ui(qapp, hw_bridge, monkeypatch):
    monkeypatch.setattr(hw_bridge, "_new_controller", lambda: 1 / 0)
    hw_bridge.switch_model("JBL Tune 780NC")
    drain(qapp, hw_bridge)
    assert hw_bridge.seen == [("error", "division by zero")]


def test_parallel_config_edits_are_all_kept(isolated_env):
    save_config({"n": 0})

    def _add():
        for _ in range(25):
            with edit_config() as cfg:
                cfg["n"] += 1

    threads = [threading.Thread(target=_add) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert load_config()["n"] == 100


def test_only_one_deck_process_and_lock_file_survives(isolated_env):
    from tunedeck_gui.sidebar_main import _claim_deck

    first = _claim_deck()
    assert _claim_deck(wait=0) is None
    threading.Timer(0.2, first.release).start()  # the old deck finishes shutting down
    second = _claim_deck(wait=3)
    assert second is not None and second.lock_path.exists()
    second.release()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_sigterm_quits_through_the_normal_path(tmp_path):
    code = (
        "from tunedeck_gui.app import create_application, quit_on_signals\n"
        "app = create_application(); t = quit_on_signals(app)\n"
        "print('up', flush=True); app.exec(); print('clean', flush=True)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline() == "up\n"
        time.sleep(0.2)
        proc.terminate()
        out, _ = proc.communicate(timeout=10)
    finally:
        proc.kill()
    assert out == "clean\n" and proc.returncode == 0
