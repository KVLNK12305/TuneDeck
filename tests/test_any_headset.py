"""
Headsets of any brand: discovery, a connection that sends no JBL command,
left/right battery and noise mode where they can be read, and the equalizer that runs on this computer (jblpc/host_eq.py).
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from jblpc import host_eq
from jblpc.controller import HeadsetController, supported_noise_modes
from jblpc.models import ProtocolFamily, profile_for_device
from jblpc.oppo import OPPO_UUID, OppoStatus, build_query, parse_frames
from jblpc.protocol import EQPreset, NoiseMode, find_jbl_devices, get_active_jbl_device

ADDR = "AA:BB:CC:00:00:01"
OTHER = {"address": ADDR, "name": "Acme Buds 3", "connected": True, "other_brand": True}
TEN = ["32Hz", "64Hz", "125Hz", "250Hz", "500Hz", "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"]


def bluez(name, connected=True, jbl=False, icon="audio-headset"):
    return {"address": name, "name": name, "alias": "", "connected": connected, "is_jbl": jbl, "icon": icon}


def test_discovery_adds_connected_headsets_after_jbl_ones(isolated_env):
    devices = [
        bluez("Acme Buds"), bluez("Acme Off", connected=False), bluez("Mouse", icon="input-mouse"),
        bluez("Car", icon="audio-card"), bluez("JBL Away", connected=False, jbl=True),
    ]
    with patch("jblpc.protocol.sys.platform", "linux"), patch(
        "jblpc.protocol._bluez_dbus_state", return_value={"powered": True, "devices": devices}
    ):
        found = find_jbl_devices()
        assert [(d["name"], d.get("other_brand", False)) for d in found] == [("JBL Away", False), ("Acme Buds", True)]
        assert get_active_jbl_device()["name"] == "Acme Buds"  # the connected one wins
        devices.append(bluez("JBL Here", jbl=True))
        assert get_active_jbl_device()["name"] == "JBL Here"  # but a connected JBL comes first


def test_discovery_through_bluetoothctl(isolated_env):
    out = {
        ("devices", "Connected"): f"Device {ADDR} Acme Buds\nDevice AA:BB:CC:00:00:02 Mouse\n",
        ("devices",): f"Device {ADDR} Acme Buds\nDevice AA:BB:CC:00:00:02 Mouse\nDevice AA:BB:CC:00:00:03 JBL Away\n",
        ("info", ADDR): "\tName: Acme Buds\n\tIcon: audio-headset\n\tModalias: bluetooth:v02B0p0000d001F\n",
        ("info", "AA:BB:CC:00:00:02"): "\tName: Mouse\n\tIcon: input-mouse\n",
    }
    with (
        patch("jblpc.protocol.sys.platform", "linux"),
        patch("jblpc.protocol._bluez_dbus_state", return_value=None),
        patch("jblpc.protocol.check_bluetoothctl_available"),
        patch("jblpc.protocol.subprocess.run", side_effect=lambda cmd, **_: SimpleNamespace(stdout=out[tuple(cmd[1:])].encode())),
    ):
        assert [(d["name"], d.get("other_brand", False)) for d in find_jbl_devices()] == [("JBL Away", False), ("Acme Buds", True)]


@pytest.fixture
def other(isolated_env):
    """Everything the OS reports for a connected headset of another brand; any JBL traffic fails."""
    never = AssertionError("spoke a JBL protocol to another brand")
    with (
        patch("jblpc.controller.find_jbl_devices", return_value=[OTHER]),
        patch("jblpc.controller.get_active_jbl_device", return_value=OTHER),
        patch("jblpc.controller.rfcomm_unsupported_reason", return_value=None),
        patch("jblpc.controller.check_bluetooth_adapter_powered"),
        patch("jblpc.controller.check_device_paired", return_value=True),
        patch("jblpc.controller.check_device_connected", return_value=True) as online,
        patch("jblpc.controller.get_system_battery_level", return_value=90),
        patch("jblpc.controller.browse_rfcomm_services", return_value=[]),
        patch("jblpc.controller.BluetoothConnection.connect", side_effect=never),
        patch("jblpc.controller.HarmanBleDriver.connect", side_effect=never),
    ):
        yield online


@pytest.mark.parametrize("picked", [None, "tune_770nc", "tune_255nc"])
def test_other_brand_connects_without_any_protocol(other, picked):
    ctrl = HeadsetController(bt_address=None if picked is None else ADDR, model=picked)
    assert ctrl.connect(), ctrl.last_error
    assert ctrl.connected and ctrl.state.device_name == "Acme Buds 3" and ctrl.state.battery_level == 90
    assert ctrl.state.profile.protocol_family is ProtocolFamily.OS_ONLY
    assert not ctrl.set_noise_mode(NoiseMode.ANC) and not ctrl.power_off()
    other.return_value = False
    ctrl.poll()
    assert not ctrl.connected and "lost" in ctrl.last_error


def frame(command, payload):
    return build_query(command, bytes.fromhex(payload))


# Shapes captured from OnePlus Nord Buds 3.
PRODUCT, BATTERY, NOISE_OFF = (
    frame(0x8103, "00145006"), frame(0x8106, "0003015a02640300"), frame(0x810C, "00010102"),
)
WEAR = frame(0x8109, "0003010302010304")


def oppo_status(*frames):
    status = OppoStatus()
    for f in parse_frames(b"".join(frames))[0]:
        status.apply(f)
    return status


def test_oppo_status_decoding():
    s = oppo_status(PRODUCT, BATTERY, NOISE_OFF)
    assert (s.battery_left, s.battery_right, s.battery_case, s.noise_mode) == (90, 100, -1, NoiseMode.OFF)
    # Changes made on the buds are pushed; the top battery bit means charging.
    s = oppo_status(NOISE_OFF, PRODUCT, frame(0x0204, "03010101"), frame(0x0204, "010201da0200"))
    assert (s.battery_left, s.battery_right, s.noise_mode) == (90, -1, NoiseMode.ANC)
    assert s.charging == ("left",)
    assert oppo_status(PRODUCT, frame(0x810C, "00010104")).noise_mode is NoiseMode.AMBIENT_AWARE
    s = oppo_status(PRODUCT, WEAR)
    assert (s.wear_left, s.wear_right) == ("ear", "out")
    s = oppo_status(PRODUCT, BATTERY, WEAR, frame(0x0204, "0203010002030304"))
    assert (s.wear_left, s.wear_right, s.battery_left) == ("case", "ear", 90)
    # The touch-gesture list is not the current mode, and an unlisted model's bits are not guessed.
    assert oppo_status(PRODUCT, frame(0x0204, "03020103")).noise_mode is None
    assert oppo_status(frame(0x8103, "00145406"), NOISE_OFF).noise_mode is None


def test_oppo_framing():
    big = b"\xaa\xcf\x01\x00\x00\x04\x02\x01\xc8\x00" + b"\x06" * 200  # two-byte length
    stream = b"\x00\xaa\x01" + big + BATTERY
    assert [c for c, _ in parse_frames(stream)[0]] == [0x0204, 0x8106]
    for cut in range(3, len(stream)):
        head, rest = parse_frames(stream[:cut])
        assert head + parse_frames(rest + stream[cut:])[0] == parse_frames(stream)[0]


def test_other_brand_status_link(other):
    class Buds:
        sent, pending = b"", [PRODUCT + NOISE_OFF, BATTERY]

        def settimeout(self, _t): pass
        def connect(self, _a): pass
        def close(self): pass
        def sendall(self, data): Buds.sent += data

        def recv(self, _n):
            if self.pending:
                return self.pending.pop(0)
            raise TimeoutError

    services = [{"channel": 12, "uuids": [OPPO_UUID]}]
    ctrl = HeadsetController()
    with (
        patch("jblpc.controller.browse_rfcomm_services", return_value=services),
        patch("jblpc.fastpair.socket.socket", return_value=Buds()),
        patch("jblpc.fastpair.socket.AF_BLUETOOTH", 31, create=True),
        patch("jblpc.fastpair.socket.BTPROTO_RFCOMM", 3, create=True),
    ):
        assert ctrl.connect(), ctrl.last_error
        state = ctrl.state
        assert (state.battery_left, state.battery_right) == (90, 100)
        assert state.noise_mode_reported and state.noise_mode is NoiseMode.OFF
        assert {c for c, _ in parse_frames(Buds.sent)[0]} == {0x0103, 0x0106, 0x0109, 0x010C}  # reads only
        assert supported_noise_modes(state.profile) == [NoiseMode.OFF, NoiseMode.ANC, NoiseMode.AMBIENT_AWARE]

        Buds.sent, Buds.pending = b"", [frame(0x8404, "00") + frame(0x0204, "03010101")]
        assert ctrl.set_noise_mode(NoiseMode.ANC) and state.noise_mode is NoiseMode.ANC
        assert [p for c, p in parse_frames(Buds.sent)[0] if c == 0x0404] == [b"\x01\x01\x01"]
        assert not ctrl.set_noise_mode(NoiseMode.OFF)  # never confirmed
        assert state.noise_mode is NoiseMode.ANC and "did not change" in ctrl.last_error

        # Losing the link hides its values but keeps the headset.
        ctrl._status_link.disconnect()
        ctrl.poll()
        assert ctrl.connected and state.battery_left == -1 and not state.noise_mode_reported
        assert not supported_noise_modes(state.profile) and not ctrl.set_noise_mode(NoiseMode.ANC)
        ctrl._brand_link_retry = 0
        Buds.pending = [PRODUCT + BATTERY]
        ctrl.poll()
        assert state.battery_left == 90


class FakePipeWire:
    """Records what HostEq runs; `nodes` are the filters that exist."""

    def __init__(self, monkeypatch):
        self.nodes, self.sent, self.started, self.stopped = {}, [], [], 0
        monkeypatch.setattr(host_eq, "unavailable_reason", lambda: None)
        monkeypatch.setattr(host_eq, "_find_node", self.nodes.get)
        monkeypatch.setattr(host_eq.subprocess, "run", lambda cmd, **k: self.sent.append(json.loads(cmd[-1])["params"]))
        monkeypatch.setattr(host_eq.subprocess, "Popen", self._popen)

    def _popen(self, cmd, **_):
        text = open(cmd[-1], encoding="utf-8").read()
        assert "\n" in text  # PipeWire ignores the single-line form
        outer, conf = self, json.loads(text)
        name = conf["context.modules"][-1]["args"]["capture.props"]["node.name"]
        self.started.append(conf)
        self.nodes[name] = 7

        class Proc:
            code = None

            def poll(self):
                return self.code

            def terminate(self):
                self.code = 0
                outer.nodes.pop(name, None)
                outer.stopped += 1

            def wait(self, timeout=None):
                return 0

        return Proc()


def test_equalizer_lifecycle(other, monkeypatch):
    pw = FakePipeWire(monkeypatch)
    ctrl = HeadsetController(run_eq=True)
    assert ctrl.connect() and not pw.started  # flat: audio is left alone

    assert ctrl.set_eq_preset(EQPreset.BASS), ctrl.last_error
    assert len(pw.started) == 1
    target = pw.started[0]["context.modules"][-1]["args"]["capture.props"]["filter.smart.target"]
    assert target["api.bluez5.address"] == ADDR

    # The CLI adjusts the running filter; it must never add a second one.
    cli = HeadsetController()
    assert cli.connect() and cli.set_eq_bands([0] * 9 + [6]), cli.last_error
    assert len(pw.started) == 1 and pw.sent[-1][-2:] == ["band9:Gain", 6.0]
    cli.disconnect()
    assert pw.stopped == 0

    ctrl.disconnect()
    assert pw.stopped == 1 and not pw.nodes
    assert cli.connect() and not cli.set_eq_bands([1] * 10) and "open one" in cli.last_error


def test_saved_curve_is_applied_on_connect(other, monkeypatch, isolated_env):
    from jblpc.protocol import save_config

    pw = FakePipeWire(monkeypatch)
    save_config({"eq_bands": [3] + [0] * 9})
    ctrl = HeadsetController(run_eq=True)
    assert ctrl.connect() and len(pw.started) == 1
    assert ctrl.state.eq_preset is EQPreset.CUSTOM
    ctrl.disconnect()


def test_failed_equalizer_is_reported_and_not_shown(other):
    ctrl = HeadsetController(run_eq=True)
    assert ctrl.connect()
    assert ctrl.set_eq_preset(EQPreset.BASS) is False
    assert ctrl.last_error == "no audio system in tests" and not any(ctrl.state.eq_bands)


def test_preamp_covers_the_whole_curve():
    freqs = host_eq.band_frequencies(TEN)
    assert freqs == [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    assert host_eq.band_frequencies(["Bass", "Mid", "Treble"]) == [100, 1000, 10000]
    assert host_eq.peak_gain_db(freqs, [0] * 10) == 0 == host_eq.peak_gain_db(freqs, [-12] * 10)
    assert host_eq.peak_gain_db(freqs, [0] * 5 + [6] + [0] * 4) == pytest.approx(6, abs=0.1)
    assert host_eq.peak_gain_db(freqs, [6] * 10) > 8  # neighbours add up
    assert host_eq._controls(freqs, [0] * 10)["preamp:Mult"] == 1


def test_renamed_jbl_is_still_a_jbl():
    assert profile_for_device({"name": "My Cans"}).protocol_family is ProtocolFamily.AIROHA_RACE


def test_windows_lists_connected_headsets_of_any_brand(monkeypatch):
    import ctypes

    from jblpc import protocol
    from jblpc.platform import windows_bt as wb

    assert ctypes.sizeof(wb._BT_DEVICE_INFO) == 560 and ctypes.sizeof(wb._BT_SEARCH_PARAMS) == 40  # 64-bit Windows
    paired = [  # name, address, class of device, connected
        ("OnePlus Nord Buds 3", 0xA1B2C3D4E5F6, 0x240404, 1),
        ("Écouteurs d'été", 0x0000C3D4E5F7, 0x240418, 1),
        ("Old Headphones", 0xA1B2C3D4E5F8, 0x240418, 0),
        ("Phone", 0xA1B2C3D4E5F9, 0x5A020C, 1),
        ("JBL TUNE770NC", 0xA1B2C3D4E5FA, 0x240404, 0),
    ]

    class Api:
        def fill(self, ref):
            if not self.left:
                return 0
            info, (name, info.Address, info.ulClassofDevice, info.fConnected) = ref._obj, self.left.pop(0)
            raw = name.encode("utf-16-le").ljust(496, b"\0")
            ctypes.memmove(info.szName, raw, 496)
            return 1

        def BluetoothFindFirstDevice(self, _params, ref):  # noqa: N802
            self.left = list(paired)
            return self.fill(ref)

        def BluetoothFindNextDevice(self, _handle, ref):  # noqa: N802
            return self.fill(ref)

        def BluetoothFindDeviceClose(self, _handle):  # noqa: N802
            pass

    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(wb, "_load_bluetooth_apis", Api)
    # Windows calls a paired JBL "OK" even while it is switched off.
    jbl = {"address": "A1:B2:C3:D4:E5:FA", "name": "JBL TUNE770NC", "connected": True}
    monkeypatch.setattr(protocol, "find_windows_jbl_devices", lambda: [dict(jbl)])

    found = protocol.find_jbl_devices()
    assert [(d["name"], d["connected"], d.get("other_brand", False)) for d in found] == [
        ("JBL TUNE770NC", False, False),
        ("OnePlus Nord Buds 3", True, True),
        ("Écouteurs d'été", True, True),
    ]
    assert found[2]["address"] == "00:00:C3:D4:E5:F7"
    assert protocol.get_active_jbl_device()["name"] == "OnePlus Nord Buds 3"
    assert protocol.check_device_connected("A1:B2:C3:D4:E5:F6") is True
    assert protocol.check_device_connected("A1:B2:C3:D4:E5:F8") is False
