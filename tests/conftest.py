"""
Pytest configuration, fixtures, fake RFCOMM transports, and isolated environments.
"""

import os
import sys
import tempfile
import pytest
from pathlib import Path
from typing import Optional

from jblpc.protocol import (
    BluetoothConnection,
    Frame,
    FRAME_TYPE_RESPONSE,
    OP_NOISE_SET,
    OP_NOISE_GET,
    OP_BATTERY_GET,
    OP_POWER_OFF,
    build_request,
)


def pytest_addoption(parser):
    """Add CLI flags for optional real-hardware testing."""
    parser.addoption(
        "--hardware",
        action="store_true",
        default=False,
        help="Run real-hardware Bluetooth tests against a paired physical JBL device.",
    )


def pytest_configure(config):
    """Register custom markers."""
    config.addinivalue_line("markers", "hardware: real Bluetooth hardware test")
    config.addinivalue_line("markers", "cli: CLI end-to-end test")
    config.addinivalue_line("markers", "tui: Textual TUI test")
    config.addinivalue_line("markers", "protocol: protocol parser/builder test")
    config.addinivalue_line("markers", "fault: fault injection test")
    config.addinivalue_line("markers", "health: battery health test")


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """
    Provides a completely isolated filesystem environment for tests.
    Sets isolated HOME, XDG_CONFIG_HOME, XDG_DATA_HOME, and XDG_RUNTIME_DIR.
    """
    home = tmp_path / "home"
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    runtime_dir = tmp_path / "runtime"

    home.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_dir))
    monkeypatch.setenv("XDG_DATA_HOME", str(data_dir))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))

    # Clear every TuneDeck env knob so a developer's shell (an exported
    # address, or experimental opcodes enabled) cannot change test outcomes.
    for var in ("JBL_BD", "TUNEDECK_BD", "TUNEDECK_EXPERIMENTAL", "XDG_STATE_HOME", "XDG_CACHE_HOME", "APPDATA"):
        monkeypatch.delenv(var, raising=False)

    return {
        "home": home,
        "config_dir": config_dir,
        "data_dir": data_dir,
        "runtime_dir": runtime_dir,
    }


class FakeRFCOMMSocket:
    """Mock socket simulating RFCOMM behavior with programmable failure injection."""

    def __init__(
        self,
        fail_on_connect: Optional[Exception] = None,
        fail_on_send: Optional[Exception] = None,
        fail_on_recv: Optional[Exception] = None,
        disconnect_mid_read: bool = False,
        response_queue: Optional[list[bytes]] = None,
    ):
        self.fail_on_connect = fail_on_connect
        self.fail_on_send = fail_on_send
        self.fail_on_recv = fail_on_recv
        self.disconnect_mid_read = disconnect_mid_read
        self.response_queue = response_queue or []
        self.sent_data: list[bytes] = []
        self.closed = False
        self._connected = False
        self._timeout = 5.0

    def settimeout(self, timeout: float):
        self._timeout = timeout

    def connect(self, addr_tuple):
        if self.fail_on_connect:
            raise self.fail_on_connect
        self._connected = True

    def sendall(self, data: bytes):
        if self.closed or not self._connected:
            raise BrokenPipeError("Socket is closed or not connected.")
        if self.fail_on_send:
            raise self.fail_on_send
        self.sent_data.append(data)

    def recv(self, bufsize: int = 4096) -> bytes:
        if self.closed:
            return b""
        if self.fail_on_recv:
            raise self.fail_on_recv
        if self.disconnect_mid_read:
            self.closed = True
            return b""
        if self.response_queue:
            return self.response_queue.pop(0)
        return b""

    def close(self):
        self.closed = True
        self._connected = False


class FakeBluetoothConnection(BluetoothConnection):
    """Subclass of BluetoothConnection injected with a FakeRFCOMMSocket."""

    def __init__(
        self,
        address: str = "AA:BB:CC:DD:EE:FF",
        channel: int = 21,
        fake_socket: Optional[FakeRFCOMMSocket] = None,
    ):
        super().__init__(address=address, channel=channel)
        self.fake_socket = fake_socket or FakeRFCOMMSocket()

    def connect(self, timeout: float = 5.0) -> bool:
        if self.connected:
            return True
        if self.fake_socket.fail_on_connect:
            err = self.fake_socket.fail_on_connect
            if isinstance(err, PermissionError):
                self.last_error = f"Permission denied connecting to Bluetooth socket: {err}"
            elif isinstance(err, ConnectionRefusedError):
                self.last_error = f"Connection refused by {self.address} on RFCOMM channel {self.channel}: {err}"
            elif isinstance(err, TimeoutError):
                self.last_error = f"Connection timeout after {timeout}s connecting to {self.address}: {err}"
            else:
                self.last_error = f"Failed to connect to {self.address}: {err}"
            return False

        self._sock = self.fake_socket
        self.fake_socket._connected = True
        return True


class FakeRaceHeadset:
    """Socket double that behaves like an Airoha RACE headset at the frame level.

    Unlike FakeRFCOMMSocket (a scripted byte queue whose idle recv() reports
    EOF), this one stays open when idle (recv times out, as a real socket
    does) and answers each request frame it is sent:

    - OP_NOISE_GET  -> 0x5B response carrying the current mode
    - OP_NOISE_SET  -> 0x5C notification echoing the new mode
    - anything else -> silence (unverified opcodes are never acknowledged)

    `greeting=True` pushes one unsolicited noise notification on connect,
    which some firmware does and some does not; code must work either way.
    """

    def __init__(self, mode: int = 0x01, greeting: bool = False, answers: bool = True):
        self.mode = mode
        self.answers = answers
        self.sent: list[bytes] = []
        self.closed = False
        self._pending: list[bytes] = [self._noise_frame(0x5C)] if greeting else []

    def _noise_frame(self, frame_type: int) -> bytes:
        import struct
        from jblpc.protocol import OP_NOISE_GET
        body = struct.pack("<H", OP_NOISE_GET) + bytes([0x05, 0x00, 0x00, self.mode])
        return struct.pack("<BBH", 0x05, frame_type, len(body)) + body

    def settimeout(self, timeout):
        pass

    def sendall(self, data: bytes):
        import struct
        from jblpc.protocol import NOISE_SETTERS, OP_NOISE_GET, OP_NOISE_SET
        if self.closed:
            raise BrokenPipeError("closed")
        self.sent.append(bytes(data))
        if not self.answers or len(data) < 6:
            return
        opcode = struct.unpack_from("<H", data, 4)[0]
        payload = bytes(data[6:])
        if opcode == OP_NOISE_GET:
            self._pending.append(self._noise_frame(0x5B))
        elif opcode == OP_NOISE_SET:
            for mode, setter in NOISE_SETTERS.items():
                if payload == setter:
                    self.mode = int(mode)
                    self._pending.append(self._noise_frame(0x5C))

    def recv(self, bufsize: int = 4096) -> bytes:
        import socket as _socket
        if self.closed:
            return b""
        if self._pending:
            return self._pending.pop(0)
        raise _socket.timeout("timed out")

    def close(self):
        self.closed = True

    def sent_opcodes(self) -> list[int]:
        import struct
        return [struct.unpack_from("<H", f, 4)[0] for f in self.sent if len(f) >= 6]


class HeadsetConnection(BluetoothConnection):
    """BluetoothConnection that dials a FakeRaceHeadset instead of a real socket."""

    def __init__(self, address: str = "AA:BB:CC:DD:EE:FF", channel: int = 21, headset: Optional[FakeRaceHeadset] = None):
        super().__init__(address=address, channel=channel)
        self.headset = headset or FakeRaceHeadset()
        self.connect_calls = 0

    def connect(self, timeout: float = 5.0) -> bool:
        if self.connected:
            return True
        self.connect_calls += 1
        self.headset.closed = False
        self._sock = self.headset
        self._buffer = b""
        self.rx_frame_count = 0
        return True

    def receive(self, timeout: float = 2.0):
        # The fake replies synchronously, so a long wait only burns test time.
        return super().receive(timeout=min(timeout, 0.05))


@pytest.fixture(autouse=True)
def _no_real_bluetooth_browse(monkeypatch):
    """Never query a real device's service directory, or scan over LE, from the test suite."""

    async def nothing_in_range(self, name):
        return None

    monkeypatch.setattr("jblpc.drivers.harman_ble.HarmanBleDriver._find", nothing_in_range)
    monkeypatch.setattr("jblpc.controller.browse_rfcomm_services", lambda *a, **k: [])
    monkeypatch.setattr("jblpc.protocol.browse_rfcomm_services", lambda *a, **k: [])


@pytest.fixture(autouse=True, scope="session")
def _no_real_notifications(tmp_path_factory):
    """Lua's api.notify runs notify-send; keep it off the developer's desktop, in subprocesses too."""
    fake = tmp_path_factory.mktemp("bin") / "notify-send"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PATH", str(fake.parent), prepend=os.pathsep)
        yield


@pytest.fixture(autouse=True)
def _no_real_audio(monkeypatch):
    """Never start the equalizer in the developer's own sound system."""
    monkeypatch.setattr("jblpc.host_eq.unavailable_reason", lambda: "no audio system in tests")
