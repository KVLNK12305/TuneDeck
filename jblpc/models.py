"""
Device profile registry and model definitions for JBL devices.

Capability profiles for JBL devices (Tune, Live, Tour, Club, Wave/Vibe TWS,
and portable speakers), matched by broadcast name. Profiles drive which
controls the UI shows; they are compiled from public product specs, not
tested against each model. JBL headsets do not share one control protocol: see
ProtocolFamily and docs/research/jbl_protocol_families.md. Speaker/PartyBox
profiles work in --sim only.
"""

from dataclasses import dataclass, field, replace
from enum import Enum
import re
from typing import Optional


class DeviceCategory(Enum):
    OVER_EAR = "Over-Ear / On-Ear Headphones"
    TWS = "True Wireless Earbuds (TWS)"
    SPEAKER = "Portable Speaker"
    PARTYBOX = "PartyBox High-Power Speaker"
    UNKNOWN = "Generic JBL Device"


class ProtocolFamily(Enum):
    """How a model is controlled. For headsets this is only where connect() starts
    looking: the services the device exposes decide."""
    AIROHA_RACE = "Airoha RACE (RFCOMM 21)"
    HARMAN_BLE = "Harman BLE (AA)"
    HARMAN_BLE_V4 = "Harman BLE (P4)"
    JBL_PORTABLE = "JBL Portable / PartyBoost"
    PARTYBOX = "JBL PartyBox"
    QUANTUM = "JBL Quantum Gaming"
    GENERIC_BT = "Generic Bluetooth (HFP/A2DP/AVRCP)"
    # Another brand: battery and EQ come from the OS, and nothing is ever sent to it.
    OS_ONLY = "Standard Bluetooth"


HARMAN_BLE_FAMILIES = (ProtocolFamily.HARMAN_BLE, ProtocolFamily.HARMAN_BLE_V4)


class BatteryScheme(Enum):
    SINGLE = "single"          # Standard single battery %
    TWS_TRIO = "tws_trio"      # Left bud, Right bud, Charging case
    SPEAKER = "speaker"        # Speaker battery + AC charging status


class EQType(Enum):
    NONE = "none"
    SPEAKER_3_BAND = "3_band"         # Bass, Mid, Treble (-6 to +6 dB)
    PARAMETRIC_5_BAND = "5_band"      # 5-band graphic/parametric EQ
    PARAMETRIC_10_BAND = "10_band"    # 10-band full EQ (Tune/Live/Tour)

    @property
    def band_count(self) -> int:
        """Number of gain bands this EQ layout exposes (0 for NONE)."""
        return _EQ_BAND_COUNTS[self]


_EQ_BAND_COUNTS = {
    EQType.NONE: 0,
    EQType.SPEAKER_3_BAND: 3,
    EQType.PARAMETRIC_5_BAND: 5,
    EQType.PARAMETRIC_10_BAND: 10,
}

# Band labels shared by every profile of a given EQ layout. Profiles that use
# a non-default layout must set eq_band_frequencies explicitly; __post_init__
# rejects a profile whose label count disagrees with its eq_type.
FREQS_5_BAND = ["64Hz", "250Hz", "1kHz", "4kHz", "16kHz"]
FREQS_3_BAND = ["Bass", "Mid", "Treble"]
# Centres of a Go 4's own equalizer bands, decoded from its captured presets.
FREQS_SPEAKER_5_BAND = ["100Hz", "1kHz", "2kHz", "7kHz", "10kHz"]
SPEAKER_PRESETS = ["Standard", "Bass Boost", "Voice", "Custom"]


@dataclass
class DeviceProfile:
    """Defines capabilities, protocol specs, and audio controls for a JBL model."""
    model_id: str
    display_name: str
    name_patterns: list[str]
    category: DeviceCategory = DeviceCategory.OVER_EAR
    protocol_family: ProtocolFamily = ProtocolFamily.AIROHA_RACE
    rfcomm_channel: int = 21

    # Audio & Noise features
    has_anc: bool = True
    has_ambient_aware: bool = True
    has_talkthru: bool = True
    has_spatial_audio: bool = False

    # EQ Configuration
    eq_type: EQType = EQType.PARAMETRIC_10_BAND
    eq_presets: list[str] = field(default_factory=lambda: [
        "Flat", "Jazz", "Vocal", "Bass Boost", "Club", "Custom"
    ])
    eq_band_frequencies: list[str] = field(default_factory=lambda: [
        "32Hz", "64Hz", "125Hz", "250Hz", "500Hz",
        "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"
    ])

    # Power & Battery
    battery_scheme: BatteryScheme = BatteryScheme.SINGLE
    has_power_off_command: bool = True
    has_auto_off_timer: bool = True

    # Speaker specific
    has_partyboost: bool = False
    has_auracast: bool = False
    has_lightshow: bool = False

    def __post_init__(self) -> None:
        # Catch catalog typos at import time instead of as an IndexError deep
        # inside an EQ slider: the label list *is* the band count everywhere.
        if self.eq_type is EQType.NONE:
            if self.eq_band_frequencies or self.eq_presets:
                raise ValueError(
                    f"{self.model_id}: eq_type NONE must not declare bands or presets"
                )
        elif len(self.eq_band_frequencies) != self.eq_type.band_count:
            raise ValueError(
                f"{self.model_id}: {self.eq_type.name} needs {self.eq_type.band_count} "
                f"band labels, got {len(self.eq_band_frequencies)}"
            )
        if not 1 <= self.rfcomm_channel <= 30:
            raise ValueError(f"{self.model_id}: RFCOMM channel {self.rfcomm_channel} out of range 1-30")
        self._compiled_patterns = [re.compile(p, re.IGNORECASE) for p in self.name_patterns]

    @property
    def supports_eq(self) -> bool:
        return self.eq_type is not EQType.NONE

    @property
    def has_noise_control(self) -> bool:
        return self.has_anc or self.has_ambient_aware or self.has_talkthru

    @property
    def is_hardware_supported(self) -> bool:
        """Whether TuneDeck can drive this model over Bluetooth (not just --sim)."""
        return self.protocol_family in (ProtocolFamily.AIROHA_RACE, *HARMAN_BLE_FAMILIES)

    @property
    def support_label(self) -> str:
        """Short label for model pickers: can TuneDeck control it, or only simulate it?"""
        if self.protocol_family is ProtocolFamily.OS_ONLY:
            return "Battery, EQ and noise control" if self.has_anc else "Battery and EQ"
        return "Hardware" if self.is_hardware_supported else "Demo only"

    def matches_name(self, device_name: str) -> bool:
        """Check if a Bluetooth broadcast name matches this model."""
        if not device_name:
            return False
        clean_name = device_name.strip()
        return any(p.search(clean_name) for p in self._compiled_patterns)


# ─── Pre-configured Device Catalog ──────────────────────────────────────────

SUPPORTED_MODELS: list[DeviceProfile] = [
    # ─── Tune Series (Over-Ear) ───
    DeviceProfile(
        model_id="tune_770nc",
        display_name="JBL Tune 770NC",
        name_patterns=[r"JBL\s*TUNE\s*770NC", r"TUNE\s*770NC"],
        category=DeviceCategory.OVER_EAR,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_760nc",
        display_name="JBL Tune 760NC",
        name_patterns=[r"JBL\s*TUNE\s*760NC", r"TUNE\s*760NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.GENERIC_BT,
        has_anc=True,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_720bt",
        display_name="JBL Tune 720BT",
        name_patterns=[r"JBL\s*TUNE\s*720BT", r"TUNE\s*720BT"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_710bt",
        display_name="JBL Tune 710BT",
        name_patterns=[r"JBL\s*TUNE\s*710BT", r"TUNE\s*710BT"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.GENERIC_BT,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_670nc",
        display_name="JBL Tune 670NC",
        name_patterns=[r"JBL\s*TUNE\s*670NC", r"TUNE\s*670NC"],
        category=DeviceCategory.OVER_EAR,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_660nc",
        display_name="JBL Tune 660NC",
        name_patterns=[r"JBL\s*TUNE\s*660NC", r"TUNE\s*660NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.GENERIC_BT,
        has_anc=True,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_520bt",
        display_name="JBL Tune 520BT",
        name_patterns=[r"JBL\s*TUNE\s*520BT", r"TUNE\s*520BT"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="tune_510bt",
        display_name="JBL Tune 510BT",
        name_patterns=[r"JBL\s*TUNE\s*510BT", r"TUNE\s*510BT"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.GENERIC_BT,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.NONE,
        eq_band_frequencies=[],
        eq_presets=[],
    ),

    # ─── Live Series (Premium Over-Ear) ───
    DeviceProfile(
        model_id="live_770nc",
        display_name="JBL Live 770NC",
        name_patterns=[r"JBL\s*LIVE\s*770NC", r"LIVE\s*770NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="live_670nc",
        display_name="JBL Live 670NC",
        name_patterns=[r"JBL\s*LIVE\s*670NC", r"LIVE\s*670NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="live_660nc",
        display_name="JBL Live 660NC",
        name_patterns=[r"JBL\s*LIVE\s*660NC", r"LIVE\s*660NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),
    DeviceProfile(
        model_id="live_460nc",
        display_name="JBL Live 460NC",
        name_patterns=[r"JBL\s*LIVE\s*460NC", r"LIVE\s*460NC"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),

    # ─── Tour Series (Flagship Over-Ear) ───
    DeviceProfile(
        model_id="tour_one_m2",
        display_name="JBL Tour One M2",
        name_patterns=[r"JBL\s*TOUR\s*ONE\s*M2", r"TOUR\s*ONE\s*M2", r"JBL\s*TOUR\s*ONE(?!\s*M[3-9])"],
        category=DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
    ),

    # ─── True Wireless Earbuds (TWS) ───
    DeviceProfile(
        model_id="tune_255nc",
        display_name="JBL Tune 255NC",
        name_patterns=[r"JBL\s*TUNE\s*255NC", r"TUNE\s*255NC"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_245nc",
        display_name="JBL Tune 245NC",
        name_patterns=[r"JBL\s*TUNE\s*245NC", r"TUNE\s*245NC"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_235nc",
        display_name="JBL Tune 235NC",
        name_patterns=[r"JBL\s*TUNE\s*235NC", r"TUNE\s*235NC"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_230nc_tws",
        display_name="JBL Tune 230NC TWS",
        name_patterns=[r"JBL\s*TUNE\s*230NC", r"TUNE\s*230NC"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,  # Earbuds turn off in case
    ),
    DeviceProfile(
        model_id="tune_130nc_tws",
        display_name="JBL Tune 130NC TWS",
        name_patterns=[r"JBL\s*TUNE\s*130NC", r"TUNE\s*130NC"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_beam_2",
        display_name="JBL Tune Beam 2",
        name_patterns=[r"JBL\s*TUNE\s*BEAM\s*2", r"TUNE\s*BEAM\s*2"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_beam",
        display_name="JBL Tune Beam",
        name_patterns=[r"JBL\s*TUNE\s*BEAM(?!\s*\d)", r"TUNE\s*BEAM(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_buds_2",
        display_name="JBL Tune Buds 2",
        name_patterns=[r"JBL\s*TUNE\s*BUDS\s*2", r"TUNE\s*BUDS\s*2"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_buds",
        display_name="JBL Tune Buds",
        name_patterns=[r"JBL\s*TUNE\s*BUDS(?!\s*\d)", r"TUNE\s*BUDS(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_flex_2",
        display_name="JBL Tune Flex 2",
        name_patterns=[r"JBL\s*TUNE\s*FLEX\s*2", r"TUNE\s*FLEX\s*2"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tune_flex",
        display_name="JBL Tune Flex",
        name_patterns=[r"JBL\s*TUNE\s*FLEX(?!\s*\d)", r"TUNE\s*FLEX(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="live_pro_2_tws",
        display_name="JBL Live Pro 2 TWS",
        name_patterns=[r"JBL\s*LIVE\s*PRO\s*2", r"LIVE\s*PRO\s*2"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="live_beam_3",
        display_name="JBL Live Beam 3",
        name_patterns=[r"JBL\s*LIVE\s*BEAM\s*3", r"LIVE\s*BEAM\s*3"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="live_buds_3",
        display_name="JBL Live Buds 3",
        name_patterns=[r"JBL\s*LIVE\s*BUDS\s*3", r"LIVE\s*BUDS\s*3"],
        category=DeviceCategory.TWS,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="live_flex_3",
        display_name="JBL Live Flex 3",
        name_patterns=[r"JBL\s*LIVE\s*FLEX\s*3", r"LIVE\s*FLEX\s*3"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tour_pro_3",
        display_name="JBL Tour Pro 3",
        name_patterns=[r"JBL\s*TOUR\s*PRO\s*3", r"TOUR\s*PRO\s*3"],
        category=DeviceCategory.TWS,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="tour_pro_2",
        display_name="JBL Tour Pro 2",
        name_patterns=[r"JBL\s*TOUR\s*PRO\s*2", r"TOUR\s*PRO\s*2"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=True,
        has_ambient_aware=True,
        has_talkthru=True,
        has_spatial_audio=True,
        eq_type=EQType.PARAMETRIC_10_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="wave_beam",
        display_name="JBL Wave / Vibe Beam",
        name_patterns=[r"JBL\s*WAVE\s*BEAM(?!\s*\d)", r"JBL\s*VIBE\s*BEAM(?!\s*\d)", r"WAVE\s*BEAM(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=False,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="wave_flex",
        display_name="JBL Wave / Vibe Flex",
        name_patterns=[r"JBL\s*WAVE\s*FLEX(?!\s*\d)", r"JBL\s*VIBE\s*FLEX(?!\s*\d)", r"WAVE\s*FLEX(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=False,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="wave_buds",
        display_name="JBL Wave / Vibe Buds",
        name_patterns=[r"JBL\s*WAVE\s*BUDS(?!\s*\d)", r"JBL\s*VIBE\s*BUDS(?!\s*\d)", r"WAVE\s*BUDS(?!\s*\d)"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=False,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),
    DeviceProfile(
        model_id="endurance_peak_3",
        display_name="JBL Endurance Peak 3",
        name_patterns=[r"JBL\s*ENDURANCE\s*PEAK(?!\s*[4-9])", r"ENDURANCE\s*PEAK(?!\s*[4-9])"],
        category=DeviceCategory.TWS,
        protocol_family=ProtocolFamily.HARMAN_BLE,
        battery_scheme=BatteryScheme.TWS_TRIO,
        has_anc=False,
        has_ambient_aware=True,
        has_talkthru=True,
        eq_type=EQType.PARAMETRIC_5_BAND,
        eq_band_frequencies=FREQS_5_BAND,
        has_power_off_command=False,
    ),

    # ─── Portable Speakers (Flip, Charge, Xtreme, Boombox) ───
    DeviceProfile(
        model_id="flip_6",
        display_name="JBL Flip 6",
        name_patterns=[r"JBL\s*FLIP\s*6", r"FLIP\s*6"],
        category=DeviceCategory.SPEAKER,
        protocol_family=ProtocolFamily.JBL_PORTABLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        eq_presets=SPEAKER_PRESETS,
        has_partyboost=True,
    ),
    DeviceProfile(
        model_id="charge_5",
        display_name="JBL Charge 5",
        name_patterns=[r"JBL\s*CHARGE\s*5", r"CHARGE\s*5"],
        category=DeviceCategory.SPEAKER,
        protocol_family=ProtocolFamily.JBL_PORTABLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        eq_presets=SPEAKER_PRESETS,
        has_partyboost=True,
    ),
    DeviceProfile(
        model_id="xtreme_4",
        display_name="JBL Xtreme 4",
        name_patterns=[r"JBL\s*XTREME\s*4", r"XTREME\s*4"],
        category=DeviceCategory.SPEAKER,
        protocol_family=ProtocolFamily.JBL_PORTABLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        eq_presets=SPEAKER_PRESETS,
        has_partyboost=True,
        has_auracast=True,
    ),
    DeviceProfile(
        model_id="boombox_3",
        display_name="JBL Boombox 3",
        name_patterns=[r"JBL\s*BOOMBOX\s*3", r"BOOMBOX\s*3"],
        category=DeviceCategory.SPEAKER,
        protocol_family=ProtocolFamily.JBL_PORTABLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        eq_presets=SPEAKER_PRESETS,
        has_partyboost=True,
    ),
    DeviceProfile(
        model_id="pulse_5",
        display_name="JBL Pulse 5",
        name_patterns=[r"JBL\s*PULSE\s*5", r"PULSE\s*5"],
        category=DeviceCategory.SPEAKER,
        protocol_family=ProtocolFamily.JBL_PORTABLE,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        has_partyboost=True,
        has_lightshow=True,
    ),

    # ─── PartyBox Series ───
    DeviceProfile(
        model_id="partybox_310",
        display_name="JBL PartyBox 310",
        name_patterns=[r"JBL\s*PARTYBOX\s*310", r"PARTYBOX\s*310"],
        category=DeviceCategory.PARTYBOX,
        protocol_family=ProtocolFamily.PARTYBOX,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        has_lightshow=True,
    ),
    DeviceProfile(
        model_id="partybox_110",
        display_name="JBL PartyBox 110",
        name_patterns=[r"JBL\s*PARTYBOX\s*110", r"PARTYBOX\s*110"],
        category=DeviceCategory.PARTYBOX,
        protocol_family=ProtocolFamily.PARTYBOX,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        has_lightshow=True,
    ),
    DeviceProfile(
        model_id="partybox_stage_320",
        display_name="JBL PartyBox Stage 320",
        name_patterns=[r"JBL\s*PARTYBOX\s*STAGE\s*320", r"PARTYBOX\s*STAGE\s*320", r"STAGE\s*320"],
        category=DeviceCategory.PARTYBOX,
        protocol_family=ProtocolFamily.PARTYBOX,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        has_auracast=True,
        has_lightshow=True,
    ),
    DeviceProfile(
        model_id="partybox_club_120",
        display_name="JBL PartyBox Club 120",
        name_patterns=[r"JBL\s*PARTYBOX\s*CLUB\s*120", r"PARTYBOX\s*CLUB\s*120", r"CLUB\s*120"],
        category=DeviceCategory.PARTYBOX,
        protocol_family=ProtocolFamily.PARTYBOX,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        eq_type=EQType.SPEAKER_3_BAND,
        eq_band_frequencies=FREQS_3_BAND,
        has_auracast=True,
        has_lightshow=True,
    ),
]

def _variant(base_id: str, model_id: str, name: str, family: ProtocolFamily, **changes) -> DeviceProfile:
    """A model with the same controls as `base_id` but its own name and protocol."""
    base = next(m for m in SUPPORTED_MODELS if m.model_id == base_id)
    pattern = r"\s*".join(name.replace("Wave / Vibe", "(WAVE|VIBE)").split())
    return replace(base, model_id=model_id, display_name=f"JBL {name}", name_patterns=[pattern],
                   protocol_family=family, **changes)


SUPPORTED_MODELS += [
    _variant("tune_770nc", "tune_775nc", "Tune 775NC", ProtocolFamily.AIROHA_RACE),
    _variant("wave_beam", "wave_beam_2", "Wave / Vibe Beam 2", ProtocolFamily.AIROHA_RACE, has_anc=True),
    _variant("live_770nc", "live_775nc", "Live 775NC", ProtocolFamily.HARMAN_BLE),
    _variant("live_670nc", "live_675nc", "Live 675NC", ProtocolFamily.HARMAN_BLE),
    _variant("wave_buds", "wave_buds_2", "Wave / Vibe Buds 2", ProtocolFamily.HARMAN_BLE, has_anc=True),
    _variant("wave_flex", "wave_flex_2", "Wave / Vibe Flex 2", ProtocolFamily.HARMAN_BLE, has_anc=True),
    _variant("tune_770nc", "tune_780nc", "Tune 780NC", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_670nc", "tune_680nc", "Tune 680NC", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_720bt", "tune_730bt", "Tune 730BT", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_520bt", "tune_530bt", "Tune 530BT", ProtocolFamily.HARMAN_BLE_V4),
    _variant("live_770nc", "live_780nc", "Live 780NC", ProtocolFamily.HARMAN_BLE_V4),
    _variant("live_670nc", "live_680nc", "Live 680NC", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tour_one_m2", "tour_one_m3", "Tour One M3", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_beam_2", "tune_beam_3", "Tune Beam 3", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_buds_2", "tune_buds_3", "Tune Buds 3", ProtocolFamily.HARMAN_BLE_V4),
    _variant("tune_flex_2", "tune_flex_3", "Tune Flex 3", ProtocolFamily.HARMAN_BLE_V4),
    _variant("live_beam_3", "live_beam_4", "Live Beam 4", ProtocolFamily.HARMAN_BLE_V4),
    _variant("live_buds_3", "live_buds_4", "Live Buds 4", ProtocolFamily.HARMAN_BLE_V4),
    _variant("live_flex_3", "live_flex_4", "Live Flex 4", ProtocolFamily.HARMAN_BLE_V4),
    *(_variant("flip_6", mid, name, ProtocolFamily.HARMAN_BLE,
               eq_type=EQType.PARAMETRIC_5_BAND, eq_band_frequencies=FREQS_SPEAKER_5_BAND,
               has_partyboost=False, has_auracast=True, has_power_off_command=False)
      for mid, name in (("go_4", "Go 4"), ("clip_5", "Clip 5"))),
]

# ─── Fallback Profiles for Unrecognized Models ──────────────────────────────

GENERIC_HEADPHONES = DeviceProfile(
    model_id="generic_jbl_headphones",
    display_name="Generic JBL Headphones",
    name_patterns=[r"JBL.*(TUNE|LIVE|TOUR|CLUB|HEADPHONES|BT|NC)"],
    category=DeviceCategory.OVER_EAR,
    protocol_family=ProtocolFamily.AIROHA_RACE,
    has_anc=True,
    has_ambient_aware=True,
    has_talkthru=True,
    eq_type=EQType.PARAMETRIC_10_BAND,
)

GENERIC_TWS = DeviceProfile(
    model_id="generic_jbl_tws",
    display_name="Generic JBL TWS Earbuds",
    name_patterns=[r"JBL.*(TWS|BUDS|BEAM|FLEX|WAVE|VIBE|PEAK)"],
    category=DeviceCategory.TWS,
    protocol_family=ProtocolFamily.AIROHA_RACE,
    battery_scheme=BatteryScheme.TWS_TRIO,
    has_anc=True,
    has_ambient_aware=True,
    has_talkthru=True,
    eq_type=EQType.PARAMETRIC_5_BAND,
    eq_band_frequencies=FREQS_5_BAND,
    has_power_off_command=False,
)

GENERIC_SPEAKER = DeviceProfile(
    model_id="generic_jbl_speaker",
    display_name="Generic JBL Speaker",
    name_patterns=[r"JBL.*(FLIP|CHARGE|XTREME|BOOMBOX|CLIP|GO|PULSE|PARTYBOX)"],
    category=DeviceCategory.SPEAKER,
    protocol_family=ProtocolFamily.JBL_PORTABLE,
    has_anc=False,
    has_ambient_aware=False,
    has_talkthru=False,
    eq_type=EQType.SPEAKER_3_BAND,
    eq_band_frequencies=FREQS_3_BAND,
    eq_presets=SPEAKER_PRESETS,
    has_partyboost=True,
)

GENERIC_PROFILES: tuple[DeviceProfile, ...] = (GENERIC_HEADPHONES, GENERIC_TWS, GENERIC_SPEAKER)

# Keyword heuristics for names that matched no catalog entry. A keyword must
# not be glued to other letters (a bare substring test sent "JBL GOOD VIBES"
# down the speaker path via "GO"), but digits may touch it: real names
# include "Tune 125TWS" and "Buds2".
def _keyword_hint(*words: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![A-Z])(" + "|".join(words) + r")(?![A-Z])", re.IGNORECASE)


_TWS_HINT = _keyword_hint("TWS", "BUDS", "BEAM", "FLEX", "WAVE", "VIBE", "EARBUDS", "PEAK")
_TWS_MODEL_NUMBER = re.compile(r"TUNE\s*[12]\d{2}NC", re.IGNORECASE)
_SPEAKER_HINT = _keyword_hint("FLIP", "CHARGE", "XTREME", "BOOMBOX", "CLIP", "GO", "PULSE", "SPEAKER", "PARTYBOX")


def get_profile_by_id(model_id: str) -> Optional[DeviceProfile]:
    """Retrieve a device profile by its unique model_id."""
    for model in SUPPORTED_MODELS:
        if model.model_id.lower() == model_id.lower():
            return model
    return None


def get_profile_by_display_name(display_name: str) -> Optional[DeviceProfile]:
    """Exact (case-insensitive) lookup by the name shown in model pickers."""
    wanted = (display_name or "").strip().lower()
    for model in (*SUPPORTED_MODELS, *GENERIC_PROFILES):
        if model.display_name.lower() == wanted:
            return model
    return None


def resolve_profile(name_or_id: str) -> DeviceProfile:
    """Resolve a user/UI supplied model reference to a profile.

    Tries, in order: model_id, display name, then broadcast-name matching.
    Display names need their own step because some (e.g. "JBL Wave / Vibe
    Beam") are not valid broadcast names and would otherwise fall through to
    a generic profile when picked from the GUI model selector.
    """
    return (
        get_profile_by_id(name_or_id)
        or get_profile_by_display_name(name_or_id)
        or match_device_profile(name_or_id)
    )


def match_device_profile(device_name: str) -> DeviceProfile:
    """Match a Bluetooth broadcast name to a catalog profile.

    Catalog order matters: more specific names ("Tune Beam 2") are listed
    before their prefixes ("Tune Beam"), which tests enforce. Names matching no
    entry get a generic profile picked by keyword; anything without a hint
    (including renamed devices found via Harman's vendor ID) is treated as
    generic over-ear headphones, the most common Airoha RACE device.
    """
    device_name = device_name or ""
    for model in SUPPORTED_MODELS:
        if model.matches_name(device_name):
            return model

    if _TWS_HINT.search(device_name) or _TWS_MODEL_NUMBER.search(device_name):
        return GENERIC_TWS
    if _SPEAKER_HINT.search(device_name):
        return GENERIC_SPEAKER
    return GENERIC_HEADPHONES


def profile_for_device(device: dict) -> DeviceProfile:
    """Profile of a discovered device; other brands get one without any control protocol."""
    name = device.get("name", "")
    if not device.get("other_brand"):
        return match_device_profile(name)
    return DeviceProfile(
        model_id="other_headset",
        display_name=name or "Bluetooth Headset",
        name_patterns=[],
        category=DeviceCategory.TWS if _TWS_HINT.search(name) else DeviceCategory.OVER_EAR,
        protocol_family=ProtocolFamily.OS_ONLY,
        has_anc=False,
        has_ambient_aware=False,
        has_talkthru=False,
        has_power_off_command=False,
        has_auto_off_timer=False,
    )


def list_supported_models() -> list[DeviceProfile]:
    """Return list of all explicitly cataloged JBL models."""
    return list(SUPPORTED_MODELS)
