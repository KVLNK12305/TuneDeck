"""
RACE channel auto-detection: a device whose Airoha RACE service is not on the
default RFCOMM channel must be found, remembered, and reported clearly when absent.

Reproduces a Windows report: Tune 255NC, connect to ch 21 failed with
WinError 10064 while channels 2/4/5/6 were open.
"""

import socket
import struct
from unittest.mock import patch

import pytest

from jblpc.controller import HeadsetController
from jblpc.protocol import (
    BluetoothConnection,
    DEFAULT_PROBE_CHANNELS,
    FRAME_TYPE_RESPONSE,
    OP_NOISE_GET,
    OP_NOISE_GET_PAYLOAD,
    build_request,
    get_cached_race_channel,
    is_race_reply,
    parse_frames,
    save_cached_race_channel,
)
from tests.conftest import FakeRFCOMMSocket

ADDR = "AA:BB:CC:00:25:5C"


def race_noise_response(mode: int = 0x01) -> bytes:
    payload = bytes([0x05, 0x00, 0x00, mode])
    body = struct.pack("<H", OP_NOISE_GET) + payload
    return struct.pack("<BBH", 0x05, FRAME_TYPE_RESPONSE, len(body)) + body


class _QuietSocket(FakeRFCOMMSocket):
    """Stays open; times out instead of reporting EOF when it has nothing to say."""

    def recv(self, bufsize: int = 4096) -> bytes:
        if self.response_queue:
            return self.response_queue.pop(0)
        raise socket.timeout("timed out")


class ChannelMapConnection(BluetoothConnection):
    """Connection whose behaviour depends on the RFCOMM channel it dials."""

    def __init__(self, address, channel=21, race_channels=(), open_channels=()):
        super().__init__(address, channel=channel)
        self.race_channels = set(race_channels)
        self.open_channels = set(open_channels) | self.race_channels
        self.dialed: list[int] = []

    def connect(self, timeout: float = 5.0) -> bool:
        if self.connected:
            return True
        self.dialed.append(self.channel)
        if self.channel not in self.open_channels:
            self.last_error = (
                f"Failed to connect to {self.address}: [WinError 10064] A socket operation "
                f"failed because the destination host was down"
            )
            return False
        replies = [race_noise_response()] * 4 if self.channel in self.race_channels else []
        self._sock = _QuietSocket(response_queue=list(replies))
        self._sock._connected = True
        self.rx_frame_count = 0
        return True


def _controller_with(conn: ChannelMapConnection) -> HeadsetController:
    ctrl = HeadsetController(bt_address=ADDR, model_id="tune_255nc")
    assert ctrl._auto_probe is True
    ctrl._connection = conn
    return ctrl


def _fake_scan(race_channels=(), open_channels=()):
    def scan(address, skip=(), timeout=1.2, channels=None):
        results = []
        for ch in [c for c in DEFAULT_PROBE_CHANNELS if c not in skip]:
            is_race = ch in race_channels
            status = "open" if (is_race or ch in open_channels) else "error"
            results.append({"channel": ch, "status": status, "race_responded": is_race})
            if is_race:
                return ch, results
        return None, results
    return scan


@pytest.fixture
def os_ready():
    with (
        patch("jblpc.controller.check_bluetooth_adapter_powered"),
        patch("jblpc.controller.check_device_paired", return_value=True),
        patch("jblpc.controller.check_device_connected", return_value=True),
        patch("jblpc.controller.find_jbl_devices", return_value=[]),
        patch("jblpc.controller.get_active_jbl_device", return_value=None),
        patch("jblpc.controller.get_system_battery_level", return_value=None),
        patch("jblpc.controller.browse_rfcomm_services", return_value=[]),
        patch("jblpc.controller.rfcomm_unsupported_reason", return_value=None),
    ):
        yield


def test_probe_scans_every_rfcomm_channel():
    assert sorted(DEFAULT_PROBE_CHANNELS) == list(range(1, 31))
    assert DEFAULT_PROBE_CHANNELS[0] == 21


def test_echoed_request_is_not_mistaken_for_race():
    echo, _ = parse_frames(build_request(OP_NOISE_GET, OP_NOISE_GET_PAYLOAD))
    assert echo and not is_race_reply(echo)
    reply, _ = parse_frames(race_noise_response())
    assert is_race_reply(reply)


def test_dead_default_channel_finds_race_elsewhere_and_remembers_it(os_ready, isolated_env):
    conn = ChannelMapConnection(ADDR, race_channels={13}, open_channels={2, 4, 5, 6})
    ctrl = _controller_with(conn)
    with patch("jblpc.controller.find_race_rfcomm_channel", side_effect=_fake_scan({13}, {2, 4, 5, 6})):
        assert ctrl.connect() is True
    assert conn.channel == 13
    assert ctrl.state.protocol_verified is True
    assert ctrl.state.protocol_warning == ""
    assert get_cached_race_channel(ADDR) == 13

    # Next session goes straight to the remembered channel, no scan.
    conn2 = ChannelMapConnection(ADDR, race_channels={13}, open_channels={2, 4, 5, 6})
    ctrl2 = _controller_with(conn2)
    with patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl2.connect() is True
        scan.assert_not_called()
    assert conn2.dialed == [13]


def test_no_race_anywhere_gives_clear_error_not_raw_socket_error(os_ready, isolated_env):
    conn = ChannelMapConnection(ADDR, open_channels={2, 4, 5, 6})
    ctrl = _controller_with(conn)
    with patch("jblpc.controller.find_race_rfcomm_channel", side_effect=_fake_scan((), {2, 4, 5, 6})):
        assert ctrl.connect() is False
    assert "WinError" not in ctrl.last_error
    assert "2, 4, 5, 6" in ctrl.last_error
    assert "isn't available for this model" in ctrl.last_error


def test_silent_channel_keeps_connection_with_definitive_warning(os_ready, isolated_env):
    conn = ChannelMapConnection(ADDR, open_channels={21, 2})
    ctrl = _controller_with(conn)
    with patch("jblpc.controller.find_race_rfcomm_channel", side_effect=_fake_scan((), {2})):
        assert ctrl.connect() is True
    assert conn.channel == 21
    assert ctrl.state.protocol_verified is False
    assert "never replied in the Airoha RACE protocol" in ctrl.state.protocol_warning
    assert get_cached_race_channel(ADDR) is None


def test_stale_cached_channel_is_rescanned_and_replaced(os_ready, isolated_env):
    save_cached_race_channel(ADDR, 7)
    conn = ChannelMapConnection(ADDR, race_channels={13})
    ctrl = _controller_with(conn)
    with patch("jblpc.controller.find_race_rfcomm_channel", side_effect=_fake_scan({13})) as scan:
        assert ctrl.connect() is True
    assert scan.call_args.kwargs["skip"] == (7,)
    assert get_cached_race_channel(ADDR) == 13


def test_injected_connection_never_auto_scans(os_ready, isolated_env):
    conn = ChannelMapConnection(ADDR, race_channels={13})
    ctrl = HeadsetController(bt_address=ADDR, model_id="tune_255nc", connection=conn)
    with patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl.connect() is False
        scan.assert_not_called()
