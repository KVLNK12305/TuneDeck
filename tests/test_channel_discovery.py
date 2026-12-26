"""
Connecting through the device's advertised channels, the read-only status
fallback, and the diagnostic report.
"""

import json
from unittest.mock import patch

import pytest

from jblpc.controller import HeadsetController
from jblpc.fastpair import FAST_PAIR_UUID, build_message
from jblpc.protocol import (
    AIROHA_RACE_UUID,
    BluetoothConnection,
    NoiseMode,
    find_race_rfcomm_channel,
    get_cached_race_channel,
    probe_rfcomm_channels,
)
from tests.conftest import FakeRaceHeadset
from tests.test_fastpair import GREETING, StreamSocket, status_of

ADDR = "AA:BB:CC:00:25:5C"
HFP_UUID = "0000111e-0000-1000-8000-00805f9b34fb"


# ─── Probing ─────────────────────────────────────────────────────────────────

def test_probe_recognises_fast_pair_and_sends_it_no_race_frames():
    sock = StreamSocket()
    with patch("jblpc.protocol.rfcomm_unsupported_reason", return_value=None), patch("jblpc.protocol.socket.socket", return_value=sock):
        (entry,) = probe_rfcomm_channels(ADDR, channels=[6])
    assert entry["fast_pair"] is True
    assert entry["race_responded"] is False
    assert sock.sent == []


def test_scan_never_dials_unadvertised_channels():
    with patch("jblpc.protocol.probe_rfcomm_channels", return_value=[]) as probe:
        find_race_rfcomm_channel(ADDR, skip=(4,), channels=[4, 5])
        assert probe.call_args.kwargs["channels"] == [5]
        probe.reset_mock()
        find_race_rfcomm_channel(ADDR, channels=[])
        probe.assert_not_called()


# ─── Controller ──────────────────────────────────────────────────────────────

class _Conn(BluetoothConnection):
    """Dials a RACE headset on `race_channel`; other channels are down."""

    def __init__(self, race_channel=None):
        super().__init__(ADDR)
        self.race_channel, self.dialed, self.headset = race_channel, [], FakeRaceHeadset()

    def connect(self, timeout=5.0):
        if self.connected:
            return True
        self.dialed.append(self.channel)
        if self.channel != self.race_channel:
            self.last_error = "[WinError 10064]"
            return False
        self._sock, self.rx_frame_count, self.headset.closed = self.headset, 0, False
        return True

    def receive(self, timeout=2.0):
        return super().receive(min(timeout, 0.05))


@pytest.fixture
def os_ready(isolated_env):
    with (
        patch("jblpc.controller.rfcomm_unsupported_reason", return_value=None),
        patch("jblpc.controller.check_bluetooth_adapter_powered"),
        patch("jblpc.controller.check_device_paired", return_value=True),
        patch("jblpc.controller.check_device_connected", return_value=True),
        patch("jblpc.controller.find_jbl_devices", return_value=[]),
        patch("jblpc.controller.get_system_battery_level", return_value=None),
    ):
        yield


def _controller(conn):
    ctrl = HeadsetController(bt_address=ADDR, model_id="tune_255nc")
    ctrl._connection = conn
    return ctrl


def _services(*pairs):
    return [{"name": "", "uuids": [u], "channel": c} for u, c in pairs]


def test_connect_goes_straight_to_the_advertised_race_channel(os_ready):
    conn = _Conn(race_channel=13)
    ctrl = _controller(conn)
    services = _services((HFP_UUID, 2), (FAST_PAIR_UUID, 6), (AIROHA_RACE_UUID, 13))
    with patch("jblpc.controller.browse_rfcomm_services", return_value=services), patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl.connect() is True
        scan.assert_not_called()
    assert conn.dialed == [13]
    assert get_cached_race_channel(ADDR) == 13
    assert ctrl.set_noise_mode(NoiseMode.AMBIENT_AWARE) is True
    assert conn.headset.mode == int(NoiseMode.AMBIENT_AWARE)


@pytest.fixture
def status_only(os_ready):
    """A 255NC-like device: Fast Pair on ch 6, nothing answering RACE."""
    stream = StreamSocket()
    ctrl = _controller(_Conn())
    scan_results = [{"channel": 4, "status": "open", "race_responded": False}]
    services = _services((HFP_UUID, 2), ("0000beef-0000-1000-8000-00805f9b34fb", 4), (FAST_PAIR_UUID, 6))
    with (
        patch("jblpc.controller.browse_rfcomm_services", return_value=services),
        patch("jblpc.controller.find_race_rfcomm_channel", return_value=(None, scan_results)) as scan,
        patch("jblpc.fastpair.socket.socket", return_value=stream),
    ):
        assert ctrl.connect() is True
        assert scan.call_args.kwargs["channels"] == [4]
    return ctrl, stream


def test_uncontrollable_device_still_connects_for_battery(status_only):
    ctrl, _ = status_only
    assert ctrl._connection.dialed == []  # ch 21 is not advertised, so never dialed
    assert ctrl.connected is True
    s = ctrl.state
    assert (s.battery_left, s.battery_right, s.battery_case, s.battery_level) == (100, 99, 74, 99)
    assert s.firmware_version == "0.1.4.0"
    assert s.protocol_verified is False
    assert "noise control and EQ are unavailable" in s.protocol_warning


def test_status_link_refuses_control_instead_of_faking_success(status_only, monkeypatch):
    monkeypatch.setenv("TUNEDECK_EXPERIMENTAL", "1")
    ctrl, stream = status_only
    before, sent = ctrl.state.noise_mode, list(stream.sent)
    assert ctrl.set_noise_mode(NoiseMode.ANC) is False
    assert ctrl.set_eq_bands([0] * len(ctrl.state.eq_bands)) is False
    assert "unavailable" in ctrl.last_error
    assert ctrl.state.noise_mode == before
    assert stream.sent == sent


def test_status_link_follows_live_updates_and_disconnects(status_only):
    ctrl, stream = status_only
    stream.pending.append(build_message(3, 3, bytes([40, 38, 74])))
    ctrl.poll()
    assert (ctrl.state.battery_left, ctrl.state.battery_right) == (40, 38)
    stream.pending.append(b"")  # device went away
    ctrl.poll()
    assert ctrl.connected is False


# ─── Shareable reports ───────────────────────────────────────────────────────

def test_diagnostic_dump_hides_the_device_identity():
    from jblpc.cli import _redacted_dump

    data = {
        "bluetooth_address": ADDR,
        "bluetooth_services": {"windows_pnp": [{"InstanceId": "BTHENUM\\DEV_AABBCC00255C\\9"}]},
        "rfcomm_probe": [{"channel": 6, "fast_pair": True, "unsolicited_hex": GREETING.hex(" ")}],
    }
    text = _redacted_dump(data, ADDR)
    assert "00255c" not in text.lower() and "00:25:5c" not in text.lower()
    assert "c0 ff ee" not in text and b"nonce-08".hex(" ") not in text
    out = json.loads(text)
    assert out["bluetooth_address"] == "AA:BB:CC:XX:XX:XX"
    assert status_of(bytes.fromhex(out["rfcomm_probe"][0]["unsolicited_hex"])).firmware == "0.1.4.0"


def test_diagnostics_do_not_page_a_disconnected_device():
    import jblpc.protocol as proto

    with patch("jblpc.protocol.browse_rfcomm_services") as browse, patch("jblpc.protocol.subprocess.run", side_effect=OSError):
        proto.inspect_bluetooth_services(ADDR, connected=False)
        browse.assert_not_called()
