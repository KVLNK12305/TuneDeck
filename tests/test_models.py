"""
Per-model contract tests for the device catalog (jblpc.models).

Every profile in SUPPORTED_MODELS (plus the generic fallbacks) is checked at
three layers:

1. Catalog invariants: data that must be internally consistent for the UIs
   not to crash or lie (band counts, capability/category combinations).
2. Name resolution: every model is reachable from the names a user or the
   OS will actually hand us, and no entry shadows another.
3. Controller behaviour in simulation: what each model's capability flags
   promise is exactly what HeadsetController allows, no more and no less.
"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest

from jblpc.controller import (
    PRESET_CURVES,
    eq_presets,
    HeadsetController,
    supported_noise_modes,
)
from jblpc.models import (
    FREQS_3_BAND,
    GENERIC_HEADPHONES,
    GENERIC_PROFILES,
    GENERIC_SPEAKER,
    GENERIC_TWS,
    SUPPORTED_MODELS,
    BatteryScheme,
    DeviceCategory,
    DeviceProfile,
    EQType,
    HARMAN_BLE_FAMILIES,
    ProtocolFamily,
    get_profile_by_display_name,
    get_profile_by_id,
    list_supported_models,
    match_device_profile,
    resolve_profile,
)
from jblpc.protocol import EQPreset, MODE_NAMES, NoiseMode

ALL_PROFILES = [*SUPPORTED_MODELS, *GENERIC_PROFILES]
HEADSET_CATEGORIES = (DeviceCategory.OVER_EAR, DeviceCategory.TWS)
SPEAKER_CATEGORIES = (DeviceCategory.SPEAKER, DeviceCategory.PARTYBOX)


def _id(p: DeviceProfile) -> str:
    return p.model_id


def broadcast_name(p: DeviceProfile) -> str:
    """The name the device would advertise over Bluetooth.

    Display names are broadcast names except for combined marketing names
    like "JBL Wave / Vibe Beam", which advertise as one or the other.
    """
    return re.sub(r"\s*/\s*Vibe", "", p.display_name)


def _freq_hz(label: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(k?)Hz", label)
    assert m, f"unparseable frequency label {label!r}"
    return float(m.group(1)) * (1000 if m.group(2) else 1)


# ─── 1. Catalog invariants ──────────────────────────────────────────────────


class TestCatalogIntegrity:
    def test_catalog_is_not_empty_and_list_is_a_copy(self):
        models = list_supported_models()
        assert len(models) == len(SUPPORTED_MODELS) > 0
        models.clear()
        assert SUPPORTED_MODELS, "list_supported_models must not expose the registry itself"

    def test_model_ids_are_unique(self):
        ids = [p.model_id for p in ALL_PROFILES]
        assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)

    def test_model_ids_are_unique_case_insensitively(self):
        """get_profile_by_id is case-insensitive, so ids may not differ only by case."""
        ids = [p.model_id.lower() for p in ALL_PROFILES]
        assert len(ids) == len(set(ids))

    def test_display_names_are_unique(self):
        names = [p.display_name.lower() for p in ALL_PROFILES]
        assert len(names) == len(set(names))

    def test_profiles_are_distinct_objects(self):
        assert len({id(p) for p in ALL_PROFILES}) == len(ALL_PROFILES)


@pytest.mark.parametrize("profile", ALL_PROFILES, ids=_id)
class TestProfileInvariants:
    def test_model_id_is_a_lowercase_slug(self, profile):
        assert re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", profile.model_id)

    def test_display_name_is_branded_and_trimmed(self, profile):
        assert profile.display_name == profile.display_name.strip()
        assert re.search(r"\bJBL\b", profile.display_name)

    def test_eq_label_count_matches_eq_type(self, profile):
        assert len(profile.eq_band_frequencies) == profile.eq_type.band_count

    def test_eq_labels_are_unique(self, profile):
        labels = profile.eq_band_frequencies
        assert len(labels) == len(set(labels))

    def test_parametric_bands_ascend_in_frequency(self, profile):
        if profile.eq_type not in (EQType.PARAMETRIC_5_BAND, EQType.PARAMETRIC_10_BAND):
            pytest.skip("not a frequency-labelled EQ")
        hz = [_freq_hz(f) for f in profile.eq_band_frequencies]
        assert hz == sorted(hz) and len(set(hz)) == len(hz)
        assert 20 <= hz[0] and hz[-1] <= 20000, "bands must sit in the audible range"

    def test_speaker_eq_uses_tone_labels(self, profile):
        if profile.eq_type is not EQType.SPEAKER_3_BAND:
            pytest.skip("not a 3-band speaker EQ")
        assert profile.eq_band_frequencies == FREQS_3_BAND

    def test_no_eq_means_no_presets(self, profile):
        if not profile.supports_eq:
            assert profile.eq_presets == []
        else:
            assert profile.eq_presets, "an EQ-capable model needs at least one preset label"

    def test_every_band_count_has_preset_curves(self, profile):
        if profile.supports_eq:
            assert profile.eq_type.band_count in PRESET_CURVES

    def test_battery_scheme_matches_category(self, profile):
        is_tws = profile.category is DeviceCategory.TWS
        assert (profile.battery_scheme is BatteryScheme.TWS_TRIO) == is_tws

    def test_earbuds_cannot_be_powered_off_remotely(self, profile):
        if profile.category is DeviceCategory.TWS:
            assert profile.has_power_off_command is False

    def test_speakers_have_no_noise_control(self, profile):
        if profile.category in SPEAKER_CATEGORIES:
            assert not profile.has_noise_control
            assert not profile.has_spatial_audio

    def test_speaker_features_only_on_speakers(self, profile):
        if profile.category in HEADSET_CATEGORIES:
            assert not (profile.has_partyboost or profile.has_auracast or profile.has_lightshow)

    def test_protocol_family_matches_category(self, profile):
        if profile.category in HEADSET_CATEGORIES:
            assert profile.protocol_family in (
                ProtocolFamily.AIROHA_RACE, *HARMAN_BLE_FAMILIES, ProtocolFamily.GENERIC_BT
            )
            assert profile.is_hardware_supported == (profile.protocol_family is not ProtocolFamily.GENERIC_BT)
        elif profile.model_id in ("go_4", "clip_5"):  # the speakers TuneDeck can read
            assert profile.protocol_family is ProtocolFamily.HARMAN_BLE
        else:
            assert profile.protocol_family in (ProtocolFamily.JBL_PORTABLE, ProtocolFamily.PARTYBOX)
            assert not profile.is_hardware_supported

    def test_partybox_category_and_family_agree(self, profile):
        assert (profile.category is DeviceCategory.PARTYBOX) == (
            profile.protocol_family is ProtocolFamily.PARTYBOX
        )

    def test_rfcomm_channel_is_the_race_default(self, profile):
        assert profile.rfcomm_channel == 21

    def test_name_patterns_are_valid_regexes(self, profile):
        assert profile.name_patterns
        for pat in profile.name_patterns:
            re.compile(pat)

    def test_supports_eq_mirrors_eq_type(self, profile):
        assert profile.supports_eq == (profile.eq_type is not EQType.NONE)

    def test_has_noise_control_mirrors_flags(self, profile):
        assert profile.has_noise_control == any(
            (profile.has_anc, profile.has_ambient_aware, profile.has_talkthru)
        )


class TestEQType:
    @pytest.mark.parametrize(
        "eq_type, count",
        [(EQType.NONE, 0), (EQType.SPEAKER_3_BAND, 3), (EQType.PARAMETRIC_5_BAND, 5), (EQType.PARAMETRIC_10_BAND, 10)],
    )
    def test_band_count(self, eq_type, count):
        assert eq_type.band_count == count

    def test_every_member_has_a_band_count(self):
        for t in EQType:
            assert isinstance(t.band_count, int)


class TestProfileValidation:
    """DeviceProfile must reject inconsistent definitions when constructed."""

    BASE = dict(model_id="x", display_name="JBL X", name_patterns=[r"JBL\s*X"])

    def test_defaults_are_valid(self):
        p = DeviceProfile(**self.BASE)
        assert p.eq_type is EQType.PARAMETRIC_10_BAND and len(p.eq_band_frequencies) == 10

    @pytest.mark.parametrize(
        "eq_type, labels",
        [
            (EQType.PARAMETRIC_5_BAND, None),  # inherits the 10 default labels
            (EQType.PARAMETRIC_10_BAND, ["64Hz", "250Hz", "1kHz", "4kHz", "16kHz"]),
            (EQType.SPEAKER_3_BAND, ["Bass", "Treble"]),
        ],
    )
    def test_label_count_mismatch_is_rejected(self, eq_type, labels):
        kwargs = dict(self.BASE, eq_type=eq_type)
        if labels is not None:
            kwargs["eq_band_frequencies"] = labels
        with pytest.raises(ValueError, match="band labels"):
            DeviceProfile(**kwargs)

    @pytest.mark.parametrize("field", ["eq_band_frequencies", "eq_presets"])
    def test_no_eq_with_bands_or_presets_is_rejected(self, field):
        kwargs = dict(self.BASE, eq_type=EQType.NONE, eq_band_frequencies=[], eq_presets=[])
        kwargs[field] = ["Flat"]
        with pytest.raises(ValueError, match="NONE"):
            DeviceProfile(**kwargs)

    @pytest.mark.parametrize("channel", [0, -1, 31, 255])
    def test_out_of_range_rfcomm_channel_is_rejected(self, channel):
        with pytest.raises(ValueError, match="RFCOMM"):
            DeviceProfile(**self.BASE, rfcomm_channel=channel)

    @pytest.mark.parametrize("channel", [1, 30])
    def test_rfcomm_channel_bounds_are_inclusive(self, channel):
        assert DeviceProfile(**self.BASE, rfcomm_channel=channel).rfcomm_channel == channel

    def test_invalid_regex_fails_at_construction(self):
        with pytest.raises(re.error):
            DeviceProfile(**dict(self.BASE, name_patterns=["JBL ("]))

    def test_profile_without_patterns_never_matches(self):
        p = DeviceProfile(**dict(self.BASE, name_patterns=[]))
        assert not p.matches_name("JBL X")

    def test_dataclasses_replace_revalidates(self):
        with pytest.raises(ValueError):
            replace(GENERIC_HEADPHONES, eq_type=EQType.PARAMETRIC_5_BAND)


# ─── 2. Name resolution ─────────────────────────────────────────────────────


def _broadcast_variants(name: str) -> list[str]:
    """Spellings of one broadcast name seen in the wild (OS caches, LE audio, renames)."""
    return [
        name,
        name.upper(),
        name.lower(),
        name.replace(" ", ""),
        name.replace(" ", "  "),
        f"  {name}\t",
        f"LE-{name}",
        f"{name} LE",
        f"{name} (2)",
    ]


@pytest.mark.parametrize("profile", SUPPORTED_MODELS, ids=_id)
class TestNameResolutionPerModel:
    def test_lookup_by_id_any_case(self, profile):
        assert get_profile_by_id(profile.model_id) is profile
        assert get_profile_by_id(profile.model_id.upper()) is profile

    def test_lookup_by_display_name_any_case(self, profile):
        assert get_profile_by_display_name(profile.display_name) is profile
        assert get_profile_by_display_name(profile.display_name.upper()) is profile
        assert get_profile_by_display_name(f"  {profile.display_name} ") is profile

    def test_resolve_accepts_id_display_and_broadcast_names(self, profile):
        assert resolve_profile(profile.model_id) is profile
        assert resolve_profile(profile.display_name) is profile
        assert resolve_profile(broadcast_name(profile)) is profile

    def test_every_broadcast_spelling_resolves_to_this_model(self, profile):
        """Also proves no earlier catalog entry shadows this one."""
        for variant in _broadcast_variants(broadcast_name(profile)):
            got = match_device_profile(variant)
            assert got is profile, f"{variant!r} matched {got.model_id}, expected {profile.model_id}"

    def test_own_patterns_match_own_broadcast_name(self, profile):
        assert profile.matches_name(broadcast_name(profile))

    def test_matches_name_tolerates_empty_input(self, profile):
        assert profile.matches_name("") is False
        assert profile.matches_name(None) is False


class TestNameResolutionEdgeCases:
    @pytest.mark.parametrize(
        "name, expected",
        [
            # Numbered successor listed before its prefix.
            ("JBL Tune Beam 2", "tune_beam_2"),
            ("JBL Tune Beam", "tune_beam"),
            ("JBL Tune Buds 2", "tune_buds_2"),
            ("JBL Tune Buds", "tune_buds"),
            ("JBL Tune Flex 2", "tune_flex_2"),
            ("JBL Tune Flex", "tune_flex"),
            ("JBL Tour Pro 3", "tour_pro_3"),
            ("JBL Tour Pro 2", "tour_pro_2"),
            # Same model number across product lines.
            ("JBL Tune 770NC", "tune_770nc"),
            ("JBL Live 770NC", "live_770nc"),
            ("JBL Tune 670NC", "tune_670nc"),
            ("JBL Live 670NC", "live_670nc"),
            ("JBL Tune 660NC", "tune_660nc"),
            ("JBL Live 660NC", "live_660nc"),
            # Regional / renamed marketing names.
            ("JBL Vibe Beam", "wave_beam"),
            ("JBL Vibe Flex", "wave_flex"),
            ("JBL Vibe Buds", "wave_buds"),
            ("JBL Tour One", "tour_one_m2"),
            ("JBL Endurance Peak 3", "endurance_peak_3"),
            ("JBL Endurance Peak II", "endurance_peak_3"),
            # A numbered successor can speak another protocol than its prefix.
            ("JBL Wave Beam 2", "wave_beam_2"),
            ("JBL Vibe Buds 2", "wave_buds_2"),
            ("JBL Tour One M3", "tour_one_m3"),
            ("JBL Tune Beam 3", "tune_beam_3"),
            ("JBL Wave Beam 3", "generic_jbl_tws"),
            ("JBL Endurance Peak 4", "generic_jbl_tws"),
            ("JBL Tour One M4", "generic_jbl_headphones"),
            # PartyBox sub-lines must not collapse into each other.
            ("JBL PartyBox Stage 320", "partybox_stage_320"),
            ("JBL PartyBox Club 120", "partybox_club_120"),
            ("JBL PartyBox 310", "partybox_310"),
            ("JBL PartyBox 110", "partybox_110"),
        ],
    )
    def test_confusable_names(self, name, expected):
        assert match_device_profile(name).model_id == expected

    @pytest.mark.parametrize(
        "name",
        ["JBL Tune 299NC", "JBL Tune 125TWS", "JBL Reflect Aero TWS", "JBL Wave 300 Buds", "JBL Live Free NC+ TWS"],
    )
    def test_unknown_earbuds_get_generic_tws(self, name):
        assert match_device_profile(name) is GENERIC_TWS

    @pytest.mark.parametrize(
        "name",
        ["JBL GO 3", "JBL Clip 4", "JBL Flip 7", "JBL Charge 6", "JBL Xtreme 3", "JBL PartyBox 710", "JBL Pulse 4"],
    )
    def test_unknown_speakers_get_generic_speaker(self, name):
        assert match_device_profile(name) is GENERIC_SPEAKER

    @pytest.mark.parametrize(
        "name",
        [
            "JBL Quantum 810",
            "JBL Tune 750BTNC",
            "JBL Club One",
            # Keyword hints are whole words: these used to hit the speaker path.
            "JBL GOOD VIBES",
            "JBL Flipside",
            "JBL Charger Cable",
            "JBL Gold Edition",
        ],
    )
    def test_unknown_jbl_names_get_generic_headphones(self, name):
        assert match_device_profile(name) is GENERIC_HEADPHONES

    @pytest.mark.parametrize("name", ["", "   ", None, "Sony WH-1000XM5", "My Headphones", "AirPods Pro"])
    def test_names_without_any_hint_get_generic_headphones(self, name):
        """Never claim a specific catalog model for a name that doesn't name one."""
        assert match_device_profile(name) is GENERIC_HEADPHONES

    def test_combined_display_names_only_resolve_through_resolve_profile(self):
        """'JBL Wave / Vibe Beam' is a picker label, not a broadcast name."""
        assert match_device_profile("JBL Wave / Vibe Beam") is GENERIC_TWS
        assert resolve_profile("JBL Wave / Vibe Beam").model_id == "wave_beam"

    @pytest.mark.parametrize("ref", ["", "nope", "tune_9999", "JBL"])
    def test_lookups_return_none_for_unknown(self, ref):
        assert get_profile_by_id(ref) is None
        if ref != "JBL":
            assert get_profile_by_display_name(ref) is None

    def test_generic_profiles_resolve_by_display_name(self):
        for g in GENERIC_PROFILES:
            assert get_profile_by_display_name(g.display_name) is g
            assert resolve_profile(g.model_id) is g or resolve_profile(g.display_name) is g

    def test_resolve_prefers_id_over_pattern(self):
        assert resolve_profile("tune_beam").model_id == "tune_beam"


# ─── 3. Controller behaviour per model (simulation) ─────────────────────────


def sim(profile: DeviceProfile) -> HeadsetController:
    ctrl = HeadsetController(simulate=True, model_id=profile.model_id)
    assert ctrl.connect() is True
    return ctrl


@pytest.mark.parametrize("profile", SUPPORTED_MODELS, ids=_id)
class TestSimulatedControllerPerModel:
    def test_controller_adopts_profile(self, profile, isolated_env):
        ctrl = HeadsetController(simulate=True, model_id=profile.model_id)
        assert ctrl.state.profile is profile
        assert ctrl.state.device_name == profile.display_name
        assert len(ctrl.state.eq_bands) == profile.eq_type.band_count
        assert ctrl.driver is None, "simulation must never build a hardware driver"

    def test_controller_accepts_display_name_as_model(self, profile, isolated_env):
        assert HeadsetController(simulate=True, model=profile.display_name).state.profile is profile

    def test_connect_populates_battery_per_scheme(self, profile, isolated_env):
        st = sim(profile).state
        assert st.connected and st.protocol_verified and st.protocol_warning == ""
        assert 0 <= st.battery_level <= 100
        if profile.battery_scheme is BatteryScheme.TWS_TRIO:
            assert all(0 <= v <= 100 for v in (st.battery_left, st.battery_right, st.battery_case))
            assert st.battery_level == min(st.battery_left, st.battery_right)
            assert st.shows_tws_trio
        else:
            assert (st.battery_left, st.battery_right, st.battery_case) == (-1, -1, -1)
            assert not st.shows_tws_trio

    def test_connect_initial_noise_mode(self, profile, isolated_env):
        expected = NoiseMode.ANC if profile.has_anc else NoiseMode.OFF
        assert sim(profile).state.noise_mode is expected

    @pytest.mark.parametrize("mode", list(NoiseMode), ids=lambda m: m.name)
    def test_set_noise_mode_honours_capabilities(self, profile, mode, isolated_env):
        ctrl = sim(profile)
        before = ctrl.state.noise_mode
        ok = ctrl.set_noise_mode(mode)
        allowed = mode in supported_noise_modes(profile)
        assert ok is allowed
        if allowed:
            assert ctrl.state.noise_mode is mode and ctrl.last_error is None
        else:
            assert ctrl.state.noise_mode is before, "a rejected mode must not change state"
            assert "not supported" in ctrl.last_error
            assert profile.display_name in ctrl.last_error
            if mode is not NoiseMode.OFF:
                assert MODE_NAMES[mode] in ctrl.last_error

    def test_cycle_noise_mode_visits_exactly_supported_modes(self, profile, isolated_env):
        ctrl = sim(profile)
        modes = supported_noise_modes(profile)
        if not modes:
            assert ctrl.cycle_noise_mode() is None
            assert "not supported" in ctrl.last_error
            return
        ctrl.set_noise_mode(NoiseMode.OFF)
        seen = [ctrl.cycle_noise_mode() for _ in range(len(modes))]
        assert seen == modes[1:] + [NoiseMode.OFF], "cycle order must be OFF→ANC→Ambient→TalkThru→OFF"

    def test_eq_presets_produce_profile_shaped_curves(self, profile, isolated_env):
        ctrl = sim(profile)
        for preset in eq_presets(profile) or [EQPreset.FLAT]:
            ok = ctrl.set_eq_preset(preset)
            assert ok is profile.supports_eq
            if ok:
                assert ctrl.state.eq_preset is preset
                assert ctrl.state.eq_bands == eq_presets(profile)[preset]
            else:
                assert "Equalizer is not supported" in ctrl.last_error

    def test_cycle_eq_preset_wraps(self, profile, isolated_env):
        ctrl = sim(profile)
        if not profile.supports_eq:
            assert ctrl.cycle_eq_preset() is None
            return
        cycle = list(eq_presets(profile))
        got = [ctrl.cycle_eq_preset() for _ in range(len(cycle) + 1)]
        assert got == cycle[1:] + cycle[:2]

    def test_custom_preset_cycles_back_to_first_preset(self, profile, isolated_env):
        ctrl = sim(profile)
        if not profile.supports_eq:
            pytest.skip("no EQ")
        ctrl.set_eq_bands([1] * profile.eq_type.band_count)
        assert ctrl.state.eq_preset is EQPreset.CUSTOM
        assert ctrl.cycle_eq_preset() is EQPreset.FLAT

    def test_custom_bands_are_clamped_and_mark_custom(self, profile, isolated_env):
        ctrl = sim(profile)
        n = profile.eq_type.band_count
        if not n:
            assert ctrl.set_eq_bands([]) is False
            assert ctrl.set_eq_bands([0] * 10) is False
            return
        raw = [(-40 if i % 2 else 40) for i in range(n)]
        assert ctrl.set_eq_bands(raw) is True
        assert ctrl.state.eq_bands == [(-12 if i % 2 else 12) for i in range(n)]
        assert ctrl.state.eq_preset is EQPreset.CUSTOM

    def test_custom_bands_accept_floats_and_numeric_strings(self, profile, isolated_env):
        n = profile.eq_type.band_count
        if not n:
            pytest.skip("no EQ")
        ctrl = sim(profile)
        assert ctrl.set_eq_bands([2.9] * (n - 1) + ["-3"]) is True
        assert ctrl.state.eq_bands == [2] * (n - 1) + [-3]

    @pytest.mark.parametrize("delta", [-1, 1])
    def test_wrong_band_count_is_rejected_without_side_effects(self, profile, delta, isolated_env):
        n = profile.eq_type.band_count
        if not n:
            pytest.skip("no EQ")
        ctrl = sim(profile)
        before = list(ctrl.state.eq_bands)
        assert ctrl.set_eq_bands([3] * (n + delta)) is False
        assert f"exactly {n} bands" in ctrl.last_error
        assert ctrl.state.eq_bands == before

    def test_non_numeric_bands_are_rejected(self, profile, isolated_env):
        n = profile.eq_type.band_count
        if not n:
            pytest.skip("no EQ")
        ctrl = sim(profile)
        before = list(ctrl.state.eq_bands)
        assert ctrl.set_eq_bands(["loud"] * n) is False
        assert ctrl.set_eq_bands([None] * n) is False
        assert ctrl.state.eq_bands == before

    def test_power_off_honours_capability(self, profile, isolated_env):
        ctrl = sim(profile)
        ok = ctrl.power_off()
        assert ok is profile.has_power_off_command
        if ok:
            assert not ctrl.state.connected and ctrl.state.battery_level == -1
        else:
            assert ctrl.state.connected, "a refused power-off must leave the device connected"
            assert "not supported" in ctrl.last_error

    def test_status_dict_reflects_profile(self, profile, isolated_env):
        d = sim(profile).get_status_dict()
        assert d["device"] == profile.display_name
        assert d["category"] == profile.category.value
        assert d["battery_scheme"] == profile.battery_scheme.value
        assert d["eq_type"] == profile.eq_type.value
        assert d["has_anc"] is profile.has_anc
        assert len(d["eq_bands"]) == profile.eq_type.band_count
        assert d["simulating"] is True and d["connected"] is True

    def test_disconnect_then_reconnect(self, profile, isolated_env):
        ctrl = sim(profile)
        ctrl.disconnect()
        assert not ctrl.connected
        assert ctrl.connect() and ctrl.connected

    def test_listeners_are_notified_and_isolated(self, profile, isolated_env):
        ctrl = HeadsetController(simulate=True, model_id=profile.model_id)
        seen = []
        ctrl.add_listener(lambda st: seen.append(st.connected))
        ctrl.add_listener(lambda st: 1 / 0)  # a broken listener must not break the others
        ctrl.connect()
        assert seen and seen[-1] is True
        assert any("Listener error" in line for line in ctrl.get_log())


@pytest.mark.parametrize("profile", ALL_PROFILES, ids=_id)
def test_supported_noise_modes_shape(profile):
    modes = supported_noise_modes(profile)
    if not profile.has_noise_control:
        assert modes == []
        return
    assert modes[0] is NoiseMode.OFF
    assert (NoiseMode.ANC in modes) is profile.has_anc
    assert (NoiseMode.AMBIENT_AWARE in modes) is profile.has_ambient_aware
    assert (NoiseMode.TALKTHRU in modes) is profile.has_talkthru
    assert len(modes) == len(set(modes))


class TestSavedEqBands:
    """Saved bands from config.json are only applied to a profile with the same band count."""

    @pytest.mark.parametrize("profile", SUPPORTED_MODELS, ids=_id)
    def test_saved_bands_applied_only_when_shape_matches(self, profile, isolated_env):
        from jblpc.protocol import save_config

        save_config({"eq_bands": [4] * 10})
        bands = HeadsetController(simulate=True, model_id=profile.model_id).state.eq_bands
        n = profile.eq_type.band_count
        assert bands == ([4] * 10 if n == 10 else [0] * n)

    @pytest.mark.parametrize(
        "saved, expected",
        [([30] * 10, [12] * 10), ([-30] * 10, [-12] * 10), ([1.7] * 10, [1] * 10)],
    )
    def test_saved_bands_are_clamped(self, saved, expected, isolated_env):
        from jblpc.protocol import save_config

        save_config({"eq_bands": saved})
        assert HeadsetController(simulate=True, model_id="tune_770nc").state.eq_bands == expected

    @pytest.mark.parametrize("saved", [["x"] * 10, [None] * 10, "flat", 7])
    def test_garbage_saved_bands_fall_back_to_flat(self, saved, isolated_env):
        from jblpc.protocol import save_config

        save_config({"eq_bands": saved})
        ctrl = HeadsetController(simulate=True, model_id="tune_770nc")
        assert ctrl.state.eq_bands == [0] * 10
