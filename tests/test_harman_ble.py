"""
Harman BLE control: framing, protocol detection, and the controller path.

Frames are from published captures: Tune 255NC (issue #2), Live 770NC, Tune 780NC.
"""

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from jblpc.controller import HeadsetController
from jblpc.drivers import harman_ble as hb
from jblpc.models import ProtocolFamily
from jblpc.protocol import AIROHA_SPP_UUID, NoiseMode, race_channel_from_services

ADDR = "AA:BB:CC:00:25:5C"
AA, V4 = ProtocolFamily.HARMAN_BLE, ProtocolFamily.HARMAN_BLE_V4


def h(text: str) -> bytes:
    return bytes.fromhex(text)


@pytest.mark.parametrize("family, mode, frame", [
    (AA, NoiseMode.ANC, "aa910710010102000300"),
    (AA, NoiseMode.AMBIENT_AWARE, "aa910710010002010300"),
    (AA, NoiseMode.TALKTHRU, "aa910710010002000301"),
    (AA, NoiseMode.OFF, "aa910113"),
    (V4, NoiseMode.ANC, "00dd02000100050018000100ff"),
    (V4, NoiseMode.AMBIENT_AWARE, "00dd02000100050019000100ff"),
    (V4, NoiseMode.TALKTHRU, "00dd0200010005001a000100ff"),
    (V4, NoiseMode.OFF, "00dd020001000500180001007f"),
])
def test_noise_commands_match_the_captures(family, mode, frame):
    assert hb.noise_command(family, mode) == h(frame)


def test_status_queries_only_read():
    assert hb.status_queries(AA) == [h("aa250100"), h("aa910111")]
    host_type, query = hb.status_queries(V4)
    assert host_type == h("00dd0200010005002f00010001")
    assert query == h("00dd010001000a000d000e00180019001a00")


@pytest.mark.parametrize("data, expected", [
    ("aa910712010102000300", {"mode": NoiseMode.ANC}),
    ("aa910712010002010300", {"mode": NoiseMode.AMBIENT_AWARE}),
    ("aa910712010002000300", {"mode": NoiseMode.OFF}),
    ("aa250d0100005a5affffffffffffffff", {"battery": 90}),
    ("aa250d010000d528ffffffffffffffff", {"battery": 40}),  # one bud charging at 85 %
    ("aa910712010002000301aa250d0100005a5affffffffffffffff", {"mode": NoiseMode.TALKTHRU, "battery": 90}),
    ("00dd030001001100000018000100ff190001007f1a0001007f", {"mode": NoiseMode.ANC}),
    ("00dd0300010011000000180001007f190001007f1a0001007f", {"mode": NoiseMode.OFF}),
    ("00dd01000100070000000d00010030", {"battery": 48}),
    ("aa120300444b", {"battery": 75}),  # Go 4 speaker
    ("aa12030043 44", {}),  # its colour, not its battery
    ("aa1204004a4464", {}),
    # Acknowledgements, our own echoes, and damaged frames say nothing.
    ("00dd0200010002000000", {}),
    ("aa910710010102000300", {}),
    ("aa9107120101", {}),
    ("00dd0300010011000000180001", {}),
    ("aa", {}),
    ("", {}),
])
def test_reports(data, expected):
    assert hb.parse_report(h(data)) == expected


@pytest.mark.parametrize("paired, advertised, same", [
    ("JBL Tune 255NC", "JBL Tune 255NC", True),
    ("JBL Tune 255NC", "LE-JBL Tune 255NC", True),
    ("JBL LIVE770NC", "JBL Live 770NC", True),
    ("JBL Endurance Peak 4", "JBL Endurance Peak 4-LE", True),
    ("JBL Tune Buds", "JBL Tune Buds 2", False),
    ("JBL Tune 770NC", "JBL Live 770NC", False),
    ("JBL Quantum 810", "JBL Tune 750BTNC", False),  # both only match a generic profile
    ("JBL Tune 255NC", "", False),
    ("", "", False),
])
def test_only_the_paired_headset_is_picked(paired, advertised, same):
    assert hb.is_same_headset(paired, advertised) is same


class FakeHeadset:
    """Stands in for bleak.BleakClient; answers in one framing only."""

    address = "7A:00:00:00:00:01"

    def __init__(self, family, applies=True):
        self.family, self.applies = family, applies
        self.mode, self.sent, self.is_connected, self.on_data = NoiseMode.OFF, [], False, None
        self.services = SimpleNamespace(get_service=lambda uuid: uuid == hb.SERVICE_UUID)

    async def connect(self):
        self.is_connected = True

    async def disconnect(self):
        self.is_connected = False

    async def start_notify(self, _uuid, callback):
        self.on_data = callback

    async def write_gatt_char(self, uuid, frame, response):
        assert uuid == hb.WRITE_UUID and self.is_connected
        self.sent.append(frame)
        for mode in NoiseMode:
            if frame == hb.noise_command(self.family, mode) and self.applies:
                self.mode = mode
                return self.report()
        if frame in hb.status_queries(self.family):
            self.report()

    def report(self):
        keys = {k: self.mode is m for m, k in hb._MODE_KEYS.items()}
        if self.family is AA:
            self.on_data(None, b"\xaa\x91\x07\x12" + bytes(b for k, on in keys.items() for b in (k, on)))
            self.on_data(None, h("aa250d0100005a28ffffffffffffffff"))
        else:
            tlvs = b"".join(bytes([0x17 + k, 0, 1, 0, 0xFF if on else 0x7F]) for k, on in keys.items())
            self.on_data(None, hb._v4_frame(3, b"\0\0" + tlvs + h("0d00010028")))


@pytest.fixture
def connect(isolated_env, monkeypatch):
    """connect(headset, model) -> controller, with every OS check passing."""
    monkeypatch.setattr(hb, "_REPLY_TIMEOUT", 0.1)
    monkeypatch.setattr(hb, "find_jbl_devices", lambda: [])
    made = []

    async def found(self, name):
        return object()

    def _connect(headset, model, services=()):
        ctrl = HeadsetController(bt_address=ADDR, model_id=model)
        made.append(ctrl)
        with (
            patch("jblpc.controller.browse_rfcomm_services", return_value=list(services)),
            patch("jblpc.controller.BluetoothConnection.connect", side_effect=AssertionError("dialed RFCOMM")),
            patch.object(hb.HarmanBleDriver, "_find", found),
            patch("bleak.BleakClient", return_value=headset),
        ):
            ok = ctrl.connect()
        return ctrl, ok

    with (
        patch("jblpc.controller.rfcomm_unsupported_reason", return_value=None),
        patch("jblpc.controller.check_bluetooth_adapter_powered"),
        patch("jblpc.controller.check_device_paired", return_value=True),
        patch("jblpc.controller.check_device_connected", return_value=True),
        patch("jblpc.controller.find_jbl_devices", return_value=[]),
        patch("jblpc.controller.get_system_battery_level", return_value=None),
    ):
        yield _connect
        for ctrl in made:
            ctrl.disconnect()


@pytest.mark.parametrize("model", ["tune_255nc", "tune_780nc"])
@pytest.mark.parametrize("family", [AA, V4], ids=["AA", "V4"])
def test_control_works_whatever_the_catalog_guessed(connect, model, family):
    headset = FakeHeadset(family)
    ctrl, ok = connect(headset, model)
    assert ok, ctrl.last_error
    assert ctrl.connected and ctrl.state.protocol_verified
    assert ctrl.driver.family is family
    assert ctrl.state.battery_level == 40
    for mode in (NoiseMode.ANC, NoiseMode.AMBIENT_AWARE, NoiseMode.TALKTHRU, NoiseMode.OFF):
        assert ctrl.set_noise_mode(mode) is True, ctrl.last_error
        assert headset.mode is mode and ctrl.state.noise_mode is mode


def test_button_presses_and_link_loss_are_noticed(connect):
    headset = FakeHeadset(AA)
    ctrl, _ = connect(headset, "tune_255nc")
    headset.mode = NoiseMode.TALKTHRU
    headset.report()
    ctrl.poll()
    assert ctrl.state.noise_mode is NoiseMode.TALKTHRU
    headset.is_connected = False
    assert ctrl.connected is False
    assert ctrl.set_noise_mode(NoiseMode.ANC) is False


def test_an_ignored_command_is_a_failure(connect):
    headset = FakeHeadset(AA, applies=False)
    ctrl, _ = connect(headset, "tune_255nc")
    assert ctrl.set_noise_mode(NoiseMode.ANC) is False
    assert "did not confirm" in ctrl.last_error
    assert ctrl.state.noise_mode is NoiseMode.OFF


def test_eq_and_power_off_send_nothing(connect, monkeypatch):
    monkeypatch.setenv("TUNEDECK_EXPERIMENTAL", "1")
    headset = FakeHeadset(V4)
    ctrl, _ = connect(headset, "tune_780nc")
    headset.sent.clear()
    assert ctrl.set_eq_bands([1] * 10) is False
    assert ctrl.power_off() is False
    assert headset.sent == []


def test_disconnect_releases_the_headset(connect):
    headset = FakeHeadset(AA)
    ctrl, _ = connect(headset, "tune_255nc")
    ctrl.disconnect()
    assert headset.is_connected is False and ctrl.connected is False


def test_headset_out_of_range_reports_why(connect, monkeypatch):
    headset = FakeHeadset(AA)
    headset.services = SimpleNamespace(get_service=lambda uuid: None)
    ctrl, ok = connect(headset, "tune_255nc")
    assert ok is False
    assert "Bluetooth LE" in ctrl.last_error and "no Harman control service" in ctrl.last_error
    assert headset.is_connected is False


def test_airoha_spp_service_is_recognised_as_race():
    assert race_channel_from_services([{"name": "", "uuids": [AIROHA_SPP_UUID], "channel": 21}]) == 21


def test_shared_reports_hide_the_le_address():
    from jblpc.cli import _probe_harman_ble

    def fail(self):
        self.last_error = "Device 7A:11:22:33:44:55 (dev_7A_11_22_33_44_55) failed"
        return False

    with patch.object(hb.HarmanBleDriver, "connect", fail):
        result = _probe_harman_ble({"address": ADDR, "name": "JBL Tune 255NC"})
    assert "7A" not in json.dumps(result)


def test_a_running_connect_can_be_cancelled(isolated_env, monkeypatch):
    searching, cleaned = threading.Event(), []

    async def never_found(self, name):
        searching.set()
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.05)  # like bleak dropping a half-open link
            cleaned.append(True)

    monkeypatch.setattr(hb.HarmanBleDriver, "_find", never_found)
    monkeypatch.setattr(hb, "find_jbl_devices", lambda: [])
    driver = hb.HarmanBleDriver(ADDR)
    results = []
    thread = threading.Thread(target=lambda: results.append(driver.connect()))
    thread.start()
    assert searching.wait(3)
    driver.cancel()
    thread.join(timeout=3)
    assert results == [False] and driver.last_error == "cancelled" and cleaned == [True]


def test_a_link_opened_by_another_app_is_left_up(connect):
    headset = FakeHeadset(AA)
    headset.stop_notify = AsyncMock()
    ctrl, _ = connect(headset, "tune_255nc")
    ctrl.driver._borrowed = True
    ctrl.disconnect()
    assert headset.is_connected and headset.stop_notify.await_count == 1


def test_poll_reports_a_lost_link(connect):
    headset = FakeHeadset(AA)
    ctrl, _ = connect(headset, "tune_255nc")
    headset.is_connected = False
    ctrl.poll()
    assert not ctrl.state.connected and "lost" in ctrl.last_error


class FakeSpeaker(FakeHeadset):
    """A Go 4: the reply is from a published capture (JBLControl issue 37)."""

    level = 0x4B

    async def write_gatt_char(self, uuid, frame, response):
        self.sent.append(frame)
        if frame == h("aa1100"):
            for reply in ("aa12040042 20e4", "aa12030043 03", f"aa12030044 {self.level:02x}", "aa12030047 01"):
                self.on_data(None, h(reply))


def test_go_4_reads_its_battery_and_is_never_sent_anything_else(connect):
    speaker = FakeSpeaker(AA)
    ctrl, ok = connect(speaker, "go_4")
    assert ok, ctrl.last_error
    assert ctrl.connected and ctrl.state.battery_level == 75
    speaker.level = 0x46  # a speaker does not announce changes: it has to be asked
    ctrl.poll_battery()
    ctrl.poll_battery()
    assert ctrl.state.battery_level == 70
    assert ctrl.set_noise_mode(NoiseMode.ANC) is False
    assert set(speaker.sent) == {h("aa1100")}


def test_a_silent_go_4_gets_no_headset_frames(connect):
    speaker = FakeSpeaker(V4)
    with patch.object(hb, "parse_report", return_value={}):
        ctrl, ok = connect(speaker, "go_4")
    assert not ok
    assert set(speaker.sent) == {h("aa1100")}


@pytest.mark.parametrize("name, data, found", [
    ("JBL Go 4 von Mathias", {}, True),
    (None, {0x57: h("e42003345164949e0900")}, True),  # some broadcast no name
    (None, {0x57: h("0721")}, False),
    ("JBL Tune 255NC", {}, False),
])
def test_go_4_is_found_by_name_or_product_id(monkeypatch, name, data, found):
    import bleak

    from jblpc.models import get_profile_by_id

    async def scan(matches, timeout):
        device = SimpleNamespace(name=name)
        return device if matches(device, SimpleNamespace(local_name=name, manufacturer_data=data)) else None

    monkeypatch.undo()  # conftest keeps _find off the radio; only the scan is faked here
    monkeypatch.setattr(bleak.BleakAdapter, "get", AsyncMock(side_effect=OSError))
    monkeypatch.setattr(bleak.BleakScanner, "find_device_by_filter", scan)
    link = hb.HarmanBleDriver(ADDR, profile=get_profile_by_id("go_4"))
    assert (asyncio.run(link._find("JBL Go 4")) is not None) is found
