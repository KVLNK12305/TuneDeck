"""
Hardware-path contract per model, against a frame-level fake headset.

Simulation tests (test_models.py) prove the capability gating; these prove
what actually goes over RFCOMM for every cataloged model:

- connect() verifies the RACE session whether or not the headset sends a
  greeting frame (regression: priming queries were skipped during connect,
  so greeting-less headsets were marked unverified and rescanned each time),
- noise commands are the exact documented frames and are confirmed,
- unverified opcodes (EQ, power-off) never leave the host without
  TUNEDECK_EXPERIMENTAL=1, and carry the documented payload when they do,
- models without a hardware protocol refuse to connect and dial nothing.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from jblpc.controller import PRESET_CURVES, HeadsetController, supported_noise_modes
from jblpc.models import SUPPORTED_MODELS, DeviceProfile
from jblpc.protocol import (
    NOISE_SETTERS,
    OP_BATTERY_GET,
    OP_BATTERY_PERCENTAGE,
    OP_EQ_SET,
    OP_NOISE_GET,
    OP_NOISE_GET_PAYLOAD,
    OP_NOISE_SET,
    OP_POWER_OFF,
    EQPreset,
    NoiseMode,
    build_request,
    get_cached_race_channel,
)
from tests.conftest import FakeRaceHeadset, HeadsetConnection

ADDR = "AA:BB:CC:DD:EE:01"
RACE_MODELS = [p for p in SUPPORTED_MODELS if p.is_hardware_supported]
SIM_ONLY_MODELS = [p for p in SUPPORTED_MODELS if not p.is_hardware_supported]


def _id(p: DeviceProfile) -> str:
    return p.model_id


@pytest.fixture
def os_ready():
    """OS-level Bluetooth checks pass; no real discovery, SDP, or battery query."""
    with (
        patch("jblpc.controller.rfcomm_unsupported_reason", return_value=None),
        patch("jblpc.controller.check_bluetooth_adapter_powered"),
        patch("jblpc.controller.check_device_paired", return_value=True),
        patch("jblpc.controller.check_device_connected", return_value=True),
        patch("jblpc.controller.find_jbl_devices", return_value=[]),
        patch("jblpc.controller.get_active_jbl_device", return_value=None),
        patch("jblpc.controller.get_system_battery_level", return_value=None),
        patch("jblpc.controller.discover_race_rfcomm_channel", return_value=None),
    ):
        yield


def owned_controller(profile: DeviceProfile, headset: FakeRaceHeadset) -> tuple[HeadsetController, HeadsetConnection]:
    """Controller that owns its connection (auto channel scan enabled), dialing the fake."""
    ctrl = HeadsetController(bt_address=ADDR, model_id=profile.model_id)
    conn = HeadsetConnection(ADDR, channel=profile.rfcomm_channel, headset=headset)
    ctrl._connection = conn
    return ctrl, conn


def connected(profile: DeviceProfile, **headset_kw) -> tuple[HeadsetController, FakeRaceHeadset]:
    headset = FakeRaceHeadset(**headset_kw)
    ctrl, _ = owned_controller(profile, headset)
    with patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl.connect() is True, ctrl.last_error
        scan.assert_not_called()
    headset.sent.clear()
    return ctrl, headset


# ─── Session verification (priming regression) ──────────────────────────────


@pytest.mark.parametrize("greeting", [False, True], ids=["no-greeting", "greeting"])
@pytest.mark.parametrize("profile", RACE_MODELS, ids=_id)
def test_connect_verifies_race_with_or_without_greeting(profile, greeting, os_ready, isolated_env):
    headset = FakeRaceHeadset(mode=0x0A, greeting=greeting)
    ctrl, conn = owned_controller(profile, headset)
    with patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl.connect() is True
        scan.assert_not_called()  # a channel that answers RACE must not trigger a rescan
    assert OP_NOISE_GET in headset.sent_opcodes(), "connect must query the noise mode"
    assert ctrl.state.protocol_verified is True
    assert ctrl.state.protocol_warning == ""
    assert ctrl.state.connected and ctrl.connected
    assert ctrl.state.noise_mode is NoiseMode.AMBIENT_AWARE, "state must reflect the headset, not a default"
    assert conn.connect_calls == 1
    assert get_cached_race_channel(ADDR) == profile.rfcomm_channel


def test_noise_query_frame_is_exact(os_ready, isolated_env):
    ctrl, _ = owned_controller(RACE_MODELS[0], headset := FakeRaceHeadset())
    with patch("jblpc.controller.find_race_rfcomm_channel"):
        ctrl.connect()
    assert build_request(OP_NOISE_GET, OP_NOISE_GET_PAYLOAD) in headset.sent
    assert build_request(OP_NOISE_GET, OP_NOISE_GET_PAYLOAD) == bytes.fromhex("05 5a 04 00 01 09 05 00")


def test_silent_headset_triggers_scan_and_warns(os_ready, isolated_env):
    profile = RACE_MODELS[0]
    ctrl, conn = owned_controller(profile, FakeRaceHeadset(answers=False))
    with patch("jblpc.controller.find_race_rfcomm_channel", return_value=(None, [])) as scan:
        assert ctrl.connect() is True
    scan.assert_called_once()
    assert scan.call_args.kwargs["skip"] == (profile.rfcomm_channel,)
    assert ctrl.state.protocol_verified is False
    assert "never replied in the Airoha RACE protocol" in ctrl.state.protocol_warning
    assert get_cached_race_channel(ADDR) is None


def test_battery_opcodes_never_sent_without_experimental(os_ready, isolated_env):
    """0x0403/0x0402 hit unverified PMU registers; the OS battery path is the default."""
    ctrl, headset = connected(RACE_MODELS[0])
    ctrl.get_battery()
    assert not {OP_BATTERY_PERCENTAGE, OP_BATTERY_GET} & set(headset.sent_opcodes())


# ─── Noise control on the wire ──────────────────────────────────────────────


@pytest.mark.parametrize("profile", RACE_MODELS, ids=_id)
def test_noise_commands_are_exact_and_confirmed(profile, os_ready, isolated_env):
    ctrl, headset = connected(profile, mode=0x00)
    for mode in supported_noise_modes(profile):
        headset.sent.clear()
        assert ctrl.set_noise_mode(mode) is True, ctrl.last_error
        assert headset.sent == [build_request(OP_NOISE_SET, NOISE_SETTERS[mode])]
        assert ctrl.state.noise_mode is mode
        assert headset.mode == int(mode), "fake headset must have applied the mode"
        assert any("Confirmed" in line for line in ctrl.get_log()[-3:])


@pytest.mark.parametrize("profile", RACE_MODELS, ids=_id)
def test_unsupported_noise_modes_send_nothing(profile, os_ready, isolated_env):
    ctrl, headset = connected(profile)
    for mode in set(NoiseMode) - set(supported_noise_modes(profile)):
        assert ctrl.set_noise_mode(mode) is False
    assert headset.sent == []


@pytest.mark.parametrize(
    "mode, payload",
    [
        (NoiseMode.ANC, "000a01"),
        (NoiseMode.OFF, "000b"),
        (NoiseMode.AMBIENT_AWARE, "000a0a"),
        (NoiseMode.TALKTHRU, "000a09"),
    ],
)
def test_noise_setter_payloads_are_pinned(mode, payload):
    """These payloads are confirmed on hardware; any change must be deliberate."""
    assert NOISE_SETTERS[mode].hex() == payload


def test_noise_command_on_dead_link_reports_error(os_ready, isolated_env):
    ctrl, headset = connected(RACE_MODELS[0])
    headset.closed = True  # link dropped under us: sendall raises
    assert ctrl.set_noise_mode(NoiseMode.OFF) is False
    assert ctrl.last_error and "Send error" in ctrl.last_error
    assert not ctrl.connected


# ─── Experimental (unverified) opcodes ──────────────────────────────────────


@pytest.mark.parametrize("profile", [p for p in RACE_MODELS if p.supports_eq], ids=_id)
def test_eq_is_gated_then_sent_with_documented_payload(profile, os_ready, isolated_env, monkeypatch):
    ctrl, headset = connected(profile)
    n = profile.eq_type.band_count
    bands = [(-5 if i % 2 else 7) for i in range(n)]

    assert ctrl.set_eq_bands(bands) is False
    assert ctrl.set_eq_preset(EQPreset.BASS) is False
    assert "TUNEDECK_EXPERIMENTAL=1" in ctrl.last_error
    assert headset.sent == [], "unverified EQ opcode must not leave the host"
    assert ctrl.state.eq_bands == [0] * n

    monkeypatch.setenv("TUNEDECK_EXPERIMENTAL", "1")
    assert ctrl.set_eq_bands(bands) is True
    expected = bytes([n] + [b & 0xFF for b in bands])
    assert headset.sent[-1] == build_request(OP_EQ_SET, expected)
    assert ctrl.state.eq_preset is EQPreset.CUSTOM

    assert ctrl.set_eq_preset(EQPreset.BASS) is True
    assert headset.sent[-1] == build_request(OP_EQ_SET, bytes([EQPreset.BASS.value]))
    assert ctrl.state.eq_bands == PRESET_CURVES[n][EQPreset.BASS]


@pytest.mark.parametrize("value", ["", "0", "true", "yes", " 2"])
def test_experimental_gate_requires_exactly_one(value, os_ready, isolated_env, monkeypatch):
    monkeypatch.setenv("TUNEDECK_EXPERIMENTAL", value)
    ctrl, headset = connected(RACE_MODELS[0])
    assert ctrl.set_eq_bands([1] * RACE_MODELS[0].eq_type.band_count) is False
    assert headset.sent == []


@pytest.mark.parametrize("profile", RACE_MODELS, ids=_id)
def test_power_off_gating_per_model(profile, os_ready, isolated_env, monkeypatch):
    ctrl, headset = connected(profile)
    assert ctrl.power_off() is False
    assert headset.sent == []
    assert ctrl.connected, "a refused power-off must not drop the link"

    monkeypatch.setenv("TUNEDECK_EXPERIMENTAL", "1")
    ok = ctrl.power_off()
    assert ok is profile.has_power_off_command
    if ok:
        assert headset.sent == [build_request(OP_POWER_OFF)]
        assert not ctrl.connected
    else:
        assert headset.sent == [] and ctrl.connected
        assert "charging case" in ctrl.last_error


# ─── Models without a hardware protocol ─────────────────────────────────────


@pytest.mark.parametrize("profile", SIM_ONLY_MODELS, ids=_id)
def test_sim_only_models_refuse_hardware_and_dial_nothing(profile, os_ready, isolated_env):
    ctrl = HeadsetController(bt_address=ADDR, model_id=profile.model_id)
    conn = HeadsetConnection(ADDR, headset=FakeRaceHeadset())
    ctrl._connection = conn
    with patch("jblpc.controller.find_race_rfcomm_channel") as scan:
        assert ctrl.connect() is False
        scan.assert_not_called()
    assert conn.connect_calls == 0
    assert "not implemented" in ctrl.last_error
    assert "--sim" in ctrl.last_error
    assert profile.support_label == "Simulator only"
    assert not ctrl.connected


@pytest.mark.parametrize("profile", SIM_ONLY_MODELS, ids=_id)
def test_sim_only_models_still_work_in_simulation(profile, isolated_env):
    ctrl = HeadsetController(simulate=True, model_id=profile.model_id)
    assert ctrl.connect() is True
    assert ctrl.state.firmware_version == "Unknown (simulation)", "never invent a firmware version"


@pytest.mark.parametrize("profile", RACE_MODELS, ids=_id)
def test_race_models_are_labelled_hardware(profile):
    assert profile.support_label == "Hardware"


# ─── Driver selection ───────────────────────────────────────────────────────


@pytest.mark.parametrize("profile", SUPPORTED_MODELS, ids=_id)
def test_driver_matches_protocol_family(profile, isolated_env):
    from jblpc.drivers import AirohaRaceDriver, JblPortableDriver

    with patch("jblpc.controller.find_jbl_devices", return_value=[]):
        ctrl = HeadsetController(bt_address=ADDR, model_id=profile.model_id)
    expected = AirohaRaceDriver if profile.is_hardware_supported else JblPortableDriver
    assert isinstance(ctrl.driver, expected)
