"""
High-level headset and speaker controller.

Provides a clean API over the raw Bluetooth protocol, with simulation mode
for development/testing without the actual headset.
"""

import os
from contextlib import nullcontext
import random
import time
from dataclasses import dataclass, field
from typing import Optional, Callable
from enum import Enum

from .protocol import (
    BluetoothConnection,
    NoiseMode,
    EQPreset,
    MODE_NAMES,
    EQ_PRESET_NAMES,
    NOISE_SETTERS,
    OP_NOISE_SET,
    OP_NOISE_GET,
    OP_NOISE_GET_PAYLOAD,
    OP_BATTERY_PERCENTAGE,
    OP_BATTERY_GET,
    OP_POWER_OFF,
    OP_EQ_SET,
    load_config,
    save_config,
    find_jbl_devices,
    get_active_jbl_device,
    check_device_connected,
    check_device_paired,
    check_bluetooth_adapter_powered,
    get_system_battery_level,
    browse_rfcomm_services,
    race_channel_from_services,
    find_race_rfcomm_channel,
    get_cached_race_channel,
    save_cached_race_channel,
    summarize_race_scan,
    is_valid_mac,
    rfcomm_unsupported_reason,
)
from .fastpair import FAST_PAIR_UUID, FastPairLink
from .sdp import channel_for_uuid, vendor_channels
from .models import (
    DeviceProfile,
    DeviceCategory,
    BatteryScheme,
    ProtocolFamily,
    match_device_profile,
    resolve_profile,
    SUPPORTED_MODELS,
)
from .exceptions import (
    ConfigError,
    BluetoothAdapterError,
    DeviceNotPairedError,
    ConnectionError as JBLConnectionError,
    UnsupportedCommandError,
)
from .health import BatteryHealthTracker
from .drivers import get_driver_for_profile, BaseDeviceDriver
from .dsp import calculate_preamp_headroom


def experimental_commands_enabled() -> bool:
    """Whether commands with unverified opcodes (EQ, power-off) may be sent to hardware."""
    return os.environ.get("TUNEDECK_EXPERIMENTAL", "").strip() == "1"


EXPERIMENTAL_HINT = (
    "this command uses an unverified protocol opcode; "
    "set TUNEDECK_EXPERIMENTAL=1 to send it anyway"
)

EQ_GAIN_LIMIT_DB = 12

# Preset curves per band layout (dB per band, low to high). Keyed by band
# count rather than EQType so a profile with custom labels still gets curves.
PRESET_CURVES: dict[int, dict[EQPreset, list[int]]] = {
    10: {
        EQPreset.FLAT:  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        EQPreset.JAZZ:  [4, 2, 0, 2, -2, -2, 0, 2, 3, 4],
        EQPreset.VOCAL: [-2, 0, 2, 4, 4, 3, 2, 0, -1, -2],
        EQPreset.BASS:  [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
        EQPreset.CLUB:  [4, 3, 2, 0, -2, -2, 0, 2, 3, 4],
    },
    5: {
        EQPreset.FLAT:  [0, 0, 0, 0, 0],
        EQPreset.JAZZ:  [3, 1, -1, 1, 3],
        EQPreset.VOCAL: [-1, 2, 4, 2, -1],
        EQPreset.BASS:  [5, 3, 0, 0, 0],
        EQPreset.CLUB:  [3, 1, -1, 2, 3],
    },
    3: {
        EQPreset.FLAT:  [0, 0, 0],
        EQPreset.JAZZ:  [2, -1, 2],
        EQPreset.VOCAL: [-2, 3, 0],
        EQPreset.BASS:  [5, 1, -1],
        EQPreset.CLUB:  [3, 0, 2],
    },
}

# Order used by cycle_eq_preset (CUSTOM is reachable only by editing bands).
PRESET_CYCLE = [EQPreset.FLAT, EQPreset.JAZZ, EQPreset.VOCAL, EQPreset.BASS, EQPreset.CLUB]


def clamp_gain(value) -> int:
    """Coerce one EQ band gain to an int within +/-EQ_GAIN_LIMIT_DB."""
    return max(-EQ_GAIN_LIMIT_DB, min(EQ_GAIN_LIMIT_DB, int(value)))


def supported_noise_modes(profile: DeviceProfile) -> list[NoiseMode]:
    """Noise modes the profile can enter, in cycle order (OFF first).

    Empty when the model has no noise control at all, in which case OFF is
    not a meaningful command either.
    """
    modes = [
        mode for mode, flag in (
            (NoiseMode.ANC, profile.has_anc),
            (NoiseMode.AMBIENT_AWARE, profile.has_ambient_aware),
            (NoiseMode.TALKTHRU, profile.has_talkthru),
        ) if flag
    ]
    return [NoiseMode.OFF, *modes] if modes else []


@dataclass
class HeadsetState:
    """Current state of the headset or speaker."""
    connected: bool = False
    battery_level: int = -1
    battery_left: int = -1
    battery_right: int = -1
    battery_case: int = -1
    noise_mode: NoiseMode = NoiseMode.OFF
    eq_preset: EQPreset = EQPreset.FLAT
    eq_bands: list[int] = field(default_factory=lambda: [0] * 10)
    device_name: str = "JBL Tune 770NC"
    firmware_version: str = "Unknown"
    bt_address: str = ""
    profile: DeviceProfile = field(default_factory=lambda: SUPPORTED_MODELS[0])
    partyboost_active: bool = False
    protocol_verified: bool = False
    protocol_warning: str = ""

    @property
    def battery_icon(self) -> str:
        """Low-battery glyph at 10% or below, the regular one otherwise (or unknown)."""
        return "🪫" if 0 <= self.battery_level <= 10 else "🔋"

    @property
    def shows_tws_trio(self) -> bool:
        """Show Left/Right/Case levels unless only an overall level is known.

        On hardware only a single battery level is read (per-bud levels are not
        decoded yet), so TWS devices fall back to the single-level display.
        """
        if self.profile.battery_scheme != BatteryScheme.TWS_TRIO:
            return False
        has_buds = self.battery_left >= 0 or self.battery_right >= 0
        return has_buds or self.battery_level < 0

    @property
    def noise_mode_name(self) -> str:
        return MODE_NAMES.get(self.noise_mode, "Unknown")

    @property
    def eq_preset_name(self) -> str:
        return EQ_PRESET_NAMES.get(self.eq_preset, "Unknown")

    @property
    def battery_bar(self) -> str:
        """Generate a visual battery bar."""
        if self.battery_level < 0:
            return "─── ??? ───"
        filled = int(self.battery_level / 10)
        empty = 10 - filled
        return f"{'█' * filled}{'░' * empty} {self.battery_level}%"


class HeadsetController:
    """
    Controls JBL headphones, earbuds, or speakers.
    Supports real Bluetooth and multi-device simulation modes.
    """

    def __init__(
        self,
        bt_address: Optional[str] = None,
        simulate: bool = False,
        model: Optional[str] = None,
        model_id: Optional[str] = None,
        connection: Optional[BluetoothConnection] = None,
    ):
        model_name = model or model_id
        explicit_empty = (bt_address == "")

        # Only auto-discover when bt_address is None; an explicit MAC (even invalid) must be honored.
        active_dev = None
        self._discovery_error: Optional[str] = None
        if not simulate and bt_address is None:
            try:
                active_dev = get_active_jbl_device()
                # Prioritize currently connected JBL device over static/cached address
                if active_dev and active_dev.get("connected"):
                    bt_address = active_dev["address"]
                    if not model_name and active_dev.get("name"):
                        model_name = active_dev["name"]
                elif not bt_address and active_dev and active_dev.get("address"):
                    bt_address = active_dev["address"]
                    if not model_name and active_dev.get("name"):
                        model_name = active_dev["name"]
            except Exception as e:
                self._discovery_error = str(e)

        if bt_address is None:
            bt_address = ""

        # 2. If address given but no model name, check paired list to resolve model
        if not model_name and bt_address and not simulate:
            try:
                for dev in find_jbl_devices():
                    if dev.get("address", "").upper() == bt_address.upper():
                        model_name = dev.get("name", "")
                        break
            except Exception:
                pass

        profile = None
        if model_name:
            profile = resolve_profile(model_name)
        elif active_dev and active_dev.get("name"):
            profile = match_device_profile(active_dev["name"])
        else:
            profile = SUPPORTED_MODELS[0]

        initial_log = []
        initial_bands = [0] * len(profile.eq_band_frequencies)
        try:
            cfg = load_config()
            saved_bands = cfg.get("eq_bands")
            if saved_bands and len(saved_bands) == len(profile.eq_band_frequencies):
                initial_bands = [clamp_gain(b) for b in saved_bands]
        except (ConfigError, ValueError, TypeError, KeyError) as e:
            initial_log.append(f"Using default EQ bands: {e}")

        self.state = HeadsetState(
            bt_address=bt_address,
            device_name=profile.display_name,
            profile=profile,
            eq_bands=initial_bands,
        )
        self._simulate = simulate
        # Only auto-scan for the RACE channel on connections we own; an injected
        # connection (tests, scripts) is used exactly as given.
        self._auto_probe = connection is None
        self._connection: Optional[BluetoothConnection] = connection
        # Read-only status link, used when the headset has no channel we can control it on.
        self._status_link: Optional[FastPairLink] = None
        self._driver: Optional[BaseDeviceDriver] = None
        self._listeners: list[Callable[[HeadsetState], None]] = []
        self._log: list[str] = initial_log
        self.last_error: Optional[str] = None

        if not simulate and bt_address and self._connection is None:
            self._connection = BluetoothConnection(bt_address, channel=profile.rfcomm_channel)

        if not simulate and (bt_address or self._connection is not None):
            self._driver = get_driver_for_profile(bt_address, profile=profile, connection=self._connection)

    @property
    def driver(self) -> Optional[BaseDeviceDriver]:
        """Active hardware device driver."""
        return self._driver

    @property
    def simulating(self) -> bool:
        return self._simulate

    @property
    def connected(self) -> bool:
        if self._simulate:
            return self.state.connected
        link = self._status_link or self._connection
        if self.state.connected and link is not None and not link.connected:
            self.state.connected = False
        return self.state.connected

    @property
    def is_connected(self) -> bool:
        return self.connected

    def set_profile(self, profile: DeviceProfile):
        """Update active profile and reconfigure state."""
        self.state.profile = profile
        self.state.device_name = profile.display_name
        self.state.eq_bands = [0] * len(profile.eq_band_frequencies)
        if not self._simulate and (self.state.bt_address or self._connection is not None):
            self._driver = get_driver_for_profile(self.state.bt_address, profile=profile, connection=self._connection)
        self._notify()

    def add_listener(self, callback: Callable[[HeadsetState], None]):
        """Register a callback for state changes."""
        self._listeners.append(callback)

    def _notify(self):
        """Notify all listeners of state change."""
        for cb in self._listeners:
            try:
                cb(self.state)
            except Exception as e:
                # Do not silently pass without logging
                self._add_log(f"⚠ Listener error: {e}")

    def _add_log(self, message: str):
        """Add an entry to the activity log."""
        ts = time.strftime("%H:%M:%S")
        entry = f"[{ts}] {message}"
        self._log.append(entry)
        if len(self._log) > 100:
            self._log = self._log[-100:]

    def get_log(self) -> list[str]:
        """Get the activity log."""
        return list(self._log)

    # ─── Connection ──────────────────────────────────────────────────────

    def connect(self) -> bool:
        """Connect to the device."""
        self.last_error = None

        if self._simulate:
            p = self.state.profile
            self.state.connected = True
            if p.battery_scheme == BatteryScheme.TWS_TRIO:
                self.state.battery_left = random.randint(75, 95)
                self.state.battery_right = random.randint(75, 95)
                self.state.battery_case = random.randint(50, 90)
                self.state.battery_level = min(self.state.battery_left, self.state.battery_right)
            else:
                self.state.battery_level = random.randint(50, 95)

            if p.has_anc:
                self.state.noise_mode = NoiseMode.ANC
            else:
                self.state.noise_mode = NoiseMode.OFF

            self.state.eq_preset = EQPreset.FLAT
            self.state.eq_bands = [0] * len(p.eq_band_frequencies)
            # Firmware is not read on hardware either; don't invent a version.
            self.state.firmware_version = "Unknown (simulation)"
            self.state.protocol_verified = True
            self.state.protocol_warning = ""
            self._add_log(f"✓ Connected to {p.display_name} (simulation)")
            self._notify()
            return True

        # Fail fast where RFCOMM can't work at all (macOS), before slow system probes
        unsupported = rfcomm_unsupported_reason()
        if unsupported:
            self.last_error = unsupported
            self._add_log(f"✗ {self.last_error}")
            return False

        if not self.state.bt_address:
            self.last_error = self._discovery_error or (
                "No JBL device found. Pair it in your system Bluetooth settings, "
                "or set JBL_BD to its address (see 'tunedeck cli scan')."
            )
            self._add_log(f"✗ {self.last_error}")
            return False

        if not is_valid_mac(self.state.bt_address):
            self.last_error = f"Invalid Bluetooth MAC address: '{self.state.bt_address}'."
            self._add_log(f"✗ {self.last_error}")
            return False

        # System check: Adapter powered
        try:
            check_bluetooth_adapter_powered()
        except BluetoothAdapterError as e:
            self.last_error = str(e)
            self._add_log(f"✗ {self.last_error}")
            return False

        # System check: Device paired
        if not check_device_paired(self.state.bt_address):
            self.last_error = f"Device {self.state.bt_address} is not paired via Bluetooth."
            self._add_log(f"✗ {self.last_error}")
            return False

        # System check: Connected at OS level
        if not check_device_connected(self.state.bt_address):
            self.last_error = f"Device {self.state.bt_address} is paired but not currently connected at the OS level."
            self._add_log(f"✗ {self.last_error}")
            return False

        if self.state.profile.protocol_family != ProtocolFamily.AIROHA_RACE:
            self.last_error = (
                f"Hardware control for {self.state.profile.display_name} "
                f"({self.state.profile.protocol_family.value}) is not implemented; "
                f"only Airoha RACE headphones and earbuds are supported. Use --sim to explore the UI."
            )
            self._add_log(f"✗ {self.last_error}")
            return False

        if not self._connection:
            self._connection = BluetoothConnection(
                self.state.bt_address,
                channel=self.state.profile.rfcomm_channel,
            )

        addr = self.state.bt_address
        if self._status_link is not None:
            self._status_link.disconnect()
            self._status_link = None

        services: list[dict] = []
        cached = None
        if not self._connection.connected and self._auto_probe:
            cached = get_cached_race_channel(addr)
            if cached is not None:
                if cached != self._connection.channel:
                    self._connection.channel = cached
                    self._add_log(f"↺ Using remembered Airoha RACE channel {cached}")
            else:
                services = browse_rfcomm_services(addr)
                race_ch = race_channel_from_services(services)
                if race_ch is not None:
                    self._connection.channel = race_ch
                    self._add_log(f"🔎 Device advertises Airoha RACE on RFCOMM ch {race_ch}")

        # Dialing a channel the device does not advertise can drop the link, so
        # skip the default one when its service directory rules it out.
        first_channel = self._connection.channel
        dial = not services or first_channel in vendor_channels(services, exclude=(FAST_PAIR_UUID,))
        success = dial and self._connection.connect()
        if success:
            self._add_log(f"✓ RFCOMM connection established (ch {first_channel})")
            self._refresh_profile_from_broadcast()
            self._prime_race_session()
        first_error = self._connection.last_error if dial and not success else None
        verified = success and getattr(self._connection, "rx_frame_count", 0) > 0

        scan_summary = ""
        if (
            not verified
            and self._auto_probe
            and not (first_error or "").startswith("Permission denied")
        ):
            if cached is not None:
                services = browse_rfcomm_services(addr)
            found, scan_summary, status_ch = self._scan_for_race_channel(first_channel, dial, services)
            if found:
                success = verified = True
            elif self._open_status_link(status_ch, scan_summary):
                return True
            elif success:
                # Nothing better found: go back to the channel that did open.
                self._connection.channel = first_channel
                success = self._connection.connect()
                if success:
                    self._prime_race_session()

        if success:
            self.state.connected = True
            if getattr(self._connection, "rx_frame_count", 0) > 0:
                self.state.protocol_verified = True
                self.state.protocol_warning = ""
                if self._auto_probe:
                    save_cached_race_channel(addr, self._connection.channel)
            else:
                self.state.protocol_verified = False
                ch = self._connection.channel
                unparsed = getattr(self._connection, "unparsed_bytes_sample", b"")
                if scan_summary:
                    warn = (
                        f"Connected on RFCOMM ch {ch}, but {self.state.profile.display_name} never replied "
                        f"in the Airoha RACE protocol ({scan_summary}). Noise/EQ controls may not respond."
                    )
                elif unparsed:
                    hex_preview = unparsed[:16].hex(" ")
                    warn = (
                        f"Connected on RFCOMM ch {ch}, but device sent non-RACE bytes ({hex_preview}) — "
                        f"this model likely uses a different protocol. Run: tunedeck cli diagnose --probe"
                    )
                else:
                    warn = (
                        f"Connected on RFCOMM ch {ch}, but device sent 0 Airoha RACE frames — "
                        f"noise/EQ controls may not respond. Run: tunedeck cli diagnose --probe"
                    )
                self.state.protocol_warning = warn
                self._add_log(f"⚠ {warn}")
        else:
            if scan_summary:
                self.last_error = (
                    f"Couldn't reach {self.state.profile.display_name} over the Airoha RACE protocol: "
                    f"{scan_summary}. Noise/EQ control isn't available for this model yet."
                )
                if first_error:
                    self._add_log(f"✗ ch {first_channel}: {first_error}")
            else:
                self.last_error = first_error or self._connection.last_error or (
                    f"Failed to connect to {addr} via RFCOMM."
                )
            self._add_log(f"✗ {self.last_error}")

        self._notify()
        return success

    def _refresh_profile_from_broadcast(self) -> None:
        """Re-match the profile from the device's broadcast name, if it is visible."""
        try:
            for dev in find_jbl_devices():
                if dev.get("address", "").upper() == self.state.bt_address.upper():
                    matched = match_device_profile(dev.get("name", ""))
                    if matched and matched.model_id != self.state.profile.model_id:
                        self.set_profile(matched)
                    break
        except Exception:
            pass

    def _prime_race_session(self) -> None:
        """Drain the greeting frames and read initial state on a fresh RFCOMM session."""
        try:
            for f in self._connection.receive(timeout=0.8):
                if f.noise_mode is not None:
                    self.state.noise_mode = f.noise_mode
                    self._add_log(f"🔇 Headset mode: {MODE_NAMES[f.noise_mode]}")
        except Exception:
            pass
        self._query_battery()
        self._query_noise_mode()

    def _scan_for_race_channel(
        self, first_channel: int, dialed: bool, services: list[dict]
    ) -> tuple[bool, str, Optional[int]]:
        """Find the RFCOMM channel that answers Airoha RACE and reconnect on it.

        Probes only the channels in `services` when the device's directory is
        known. Returns (found, summary-of-failed-scan, Fast Pair channel). On
        success the channel is remembered so later connects skip the scan.
        """
        addr = self.state.bt_address
        self._connection.disconnect()
        status_ch = channel_for_uuid(services, FAST_PAIR_UUID)
        channels = vendor_channels(services, exclude=(FAST_PAIR_UUID,)) if services else None
        if dialed:
            self._add_log(f"🔎 RFCOMM ch {first_channel} did not answer Airoha RACE")
        self._add_log(
            f"🔎 Trying {'the advertised channels' if services else 'channels 1-30'}…"
        )
        try:
            ch, results = find_race_rfcomm_channel(
                addr, skip=(first_channel,) if dialed else (), channels=channels
            )
        except Exception as e:
            return False, f"channel scan failed: {e}", status_ch

        if status_ch is None:
            status_ch = next((r["channel"] for r in results if r.get("fast_pair")), None)
        if ch is not None:
            self._connection.channel = ch
            if self._connection.connect():
                self._refresh_profile_from_broadcast()
                self._prime_race_session()
                if getattr(self._connection, "rx_frame_count", 0) > 0:
                    self._add_log(f"✓ Airoha RACE found on RFCOMM ch {ch} (remembered for next time)")
                    return True, "", status_ch
                self._connection.disconnect()
            return False, f"RFCOMM ch {ch} answered the scan but not the session", status_ch

        save_cached_race_channel(addr, None)
        return False, summarize_race_scan(results), status_ch

    # ─── Status-only link (Google Fast Pair) ─────────────────────────────

    def _open_status_link(self, channel: Optional[int], reason: str) -> bool:
        """Fall back to read-only battery/status when the headset can't be controlled."""
        if channel is None:
            return False
        link = FastPairLink(self.state.bt_address, channel)
        if not link.connect():
            self._add_log(f"✗ Status link on ch {channel}: {link.last_error}")
            return False
        self._status_link = link
        self._refresh_profile_from_broadcast()
        self.state.connected = True
        self.state.protocol_verified = False
        self.state.protocol_warning = (
            f"Battery and status only: {self.state.profile.display_name} did not answer the "
            f"Airoha RACE control protocol ({reason}), so noise control and EQ are unavailable."
        )
        self._add_log(f"✓ Reading status over Google Fast Pair (ch {channel})")
        self._add_log(f"⚠ {self.state.protocol_warning}")
        self._query_battery()
        self._apply_status_link()
        self._notify()
        return True

    def _apply_status_link(self) -> bool:
        """Copy the link's latest values into the state; True if anything changed."""
        if self._status_link is None:
            return False
        status, state = self._status_link.status, self.state
        new = {
            "battery_left": status.battery_left,
            "battery_right": status.battery_right,
            "battery_case": status.battery_case,
        }
        if state.battery_level < 0 and status.battery_level >= 0:
            new["battery_level"] = status.battery_level
        if status.firmware:
            new["firmware_version"] = status.firmware
        if status.noise_mode is not None:
            new["noise_mode"] = status.noise_mode
        changed = any(getattr(state, k) != v for k, v in new.items())
        for key, value in new.items():
            setattr(state, key, value)
        return changed

    def _refuse_on_status_link(self) -> bool:
        """Reject control commands on a read-only link rather than pretend they worked."""
        if self._status_link is None:
            return False
        self.last_error = self.state.protocol_warning
        self._add_log(f"✗ {self.last_error}")
        self._notify()
        return True

    def disconnect(self):
        """Disconnect from the headset."""
        if self._simulate:
            self.state.connected = False
            self._add_log("✓ Disconnected (simulation)")
            self._notify()
            return

        if self._status_link is not None:
            self._status_link.disconnect()
            self._status_link = None
        if self._connection:
            self._connection.disconnect()
        self.state.connected = False
        self._add_log("✓ Disconnected")
        self._notify()

    # ─── Noise Control ───────────────────────────────────────────────────

    def set_noise_mode(self, mode: NoiseMode) -> bool:
        """Set the noise control mode (ANC, Ambient, TalkThru, Off)."""
        self.last_error = None
        p = self.state.profile

        if mode not in supported_noise_modes(p):
            # Name the requested mode; OFF only fails when there is no noise control at all.
            what = "Noise control" if mode == NoiseMode.OFF else MODE_NAMES.get(mode, str(mode))
            self.last_error = f"{what} is not supported on {p.display_name}."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        if self._simulate:
            self.state.noise_mode = mode
            self._add_log(f"🔇 Noise mode → {MODE_NAMES[mode]}")
            self._notify()
            return True

        if not self.state.connected or not self._connection:
            self.last_error = "Device is not connected."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        if self._refuse_on_status_link():
            return False

        payload = NOISE_SETTERS.get(mode)
        if payload is None:
            self.last_error = f"Unknown noise mode: {mode}"
            self._add_log(f"✗ {self.last_error}")
            return False

        io_lock = getattr(self._connection, "_io_lock", None)
        with (io_lock if io_lock is not None else nullcontext()):
            success = self._connection.send_command(OP_NOISE_SET, payload)
            if success:
                self.state.noise_mode = mode
                self._add_log(f"🔇 Noise mode → {MODE_NAMES[mode]}")

                frames = self._connection.receive(timeout=1.5)
                if frames:
                    self.state.protocol_verified = True
                    self.state.protocol_warning = ""
                for frame in frames:
                    if frame.noise_mode is not None:
                        self.state.noise_mode = frame.noise_mode
                        self._add_log(f"  ← Confirmed: {MODE_NAMES[frame.noise_mode]}")
                if not frames and not self.state.protocol_verified:
                    ch = getattr(self._connection, "channel", self.state.profile.rfcomm_channel)
                    warn = (
                        f"No RACE confirmation received on ch {ch} — {p.display_name} may use a "
                        f"different channel/protocol. Run: tunedeck cli diagnose --probe"
                    )
                    self.state.protocol_warning = warn
                    self._add_log(f"⚠ {warn}")
            else:
                self.last_error = self._connection.last_error or "Failed to send noise command."
                self._add_log(f"✗ {self.last_error}")

        self._notify()
        return success

    def cycle_noise_mode(self) -> Optional[NoiseMode]:
        """Cycle through supported noise modes."""
        p = self.state.profile
        cycle = supported_noise_modes(p)
        if not cycle:
            self.last_error = f"Noise control is not supported on {p.display_name}."
            self._add_log(f"✗ {self.last_error}")
            return None

        current_idx = cycle.index(self.state.noise_mode) if self.state.noise_mode in cycle else -1
        next_idx = (current_idx + 1) % len(cycle)
        next_mode = cycle[next_idx]
        if self.set_noise_mode(next_mode):
            return next_mode
        return None

    # ─── Polling & Real-time Notifications ───────────────────────────────

    def poll(self):
        """Poll for unsolicited incoming notifications (e.g. physical ANC button press on headset)."""
        if self._simulate or not self.state.connected or not self._connection:
            return

        if self._status_link is not None:
            if self._status_link.poll() and self._apply_status_link():
                self._notify()
            return

        try:
            frames = self._connection.receive(timeout=0.05)
            changed = False
            for f in frames:
                if f.noise_mode is not None and f.noise_mode != self.state.noise_mode:
                    self.state.noise_mode = f.noise_mode
                    self._add_log(f"🔇 Headset mode: {MODE_NAMES[f.noise_mode]}")
                    changed = True
                if f.battery_level is not None and f.battery_level != self.state.battery_level:
                    self.state.battery_level = f.battery_level
                    self._add_log(f"🔋 Battery: {self.state.battery_level}%")
                    changed = True
            if changed:
                self._notify()
        except Exception:
            pass

    # ─── Battery ─────────────────────────────────────────────────────────

    def get_battery(self) -> int:
        """Get current battery level."""
        if self._simulate:
            if self.state.battery_level > 5:
                self.state.battery_level = max(5, self.state.battery_level - random.randint(0, 1))
            self._add_log(f"🔋 Battery: {self.state.battery_level}%")
            self._notify()
            return self.state.battery_level

        self._query_battery()
        return self.state.battery_level

    def poll_battery(self) -> int:
        """Poll incoming frames and return current battery level."""
        self.poll()
        return self.get_battery()

    def _query_battery(self):
        """Query battery level from system Bluetooth stack and headset."""
        if self._simulate:
            return

        # 1. Query OS Bluetooth subsystem (BlueZ, macOS, Windows)
        if self.state.bt_address:
            sys_batt = get_system_battery_level(self.state.bt_address)
            if sys_batt is not None and 0 <= sys_batt <= 100:
                self.state.battery_level = sys_batt
                self._add_log(f"🔋 Battery: {self.state.battery_level}%")
                return

        # 2. Fallback to RFCOMM battery telemetry only when experimental opcodes are enabled
        # (0x0403 / 0x0402 hit unverified PMU registers that can trigger firmware resets).
        if not experimental_commands_enabled():
            return
        if not self._connection or not self._connection.connected:
            return

        frames = self._connection.send_and_receive(OP_BATTERY_PERCENTAGE, timeout=1.0)
        for frame in frames:
            if frame.battery_level is not None:
                self.state.battery_level = frame.battery_level
                self._add_log(f"🔋 Battery: {self.state.battery_level}%")
                return

        frames = self._connection.send_and_receive(OP_BATTERY_GET, timeout=1.0)
        for frame in frames:
            if frame.battery_level is not None and frame.battery_level > 10:
                self.state.battery_level = frame.battery_level
                self._add_log(f"🔋 Battery: {self.state.battery_level}%")
                break

    # ─── Noise Query ─────────────────────────────────────────────────────

    def _query_noise_mode(self):
        """Query current noise mode from headset.

        Gated on the socket rather than state.connected: connect() calls this
        while priming a fresh session, before it marks the device connected,
        and the reply is what proves the channel speaks RACE.
        """
        if not self._connection or not self._connection.connected:
            return

        frames = self._connection.send_and_receive(
            OP_NOISE_GET, payload=OP_NOISE_GET_PAYLOAD, timeout=2.0
        )
        for frame in frames:
            if frame.noise_mode is not None:
                self.state.noise_mode = frame.noise_mode
                self._add_log(f"🔇 Current mode: {MODE_NAMES[frame.noise_mode]}")
                break

    # ─── EQ ──────────────────────────────────────────────────────────────

    @staticmethod
    def _preset_bands_for_profile(profile: DeviceProfile, preset: EQPreset) -> list[int]:
        """Return default band gains matching a preset for the profile's band count."""
        num_bands = len(profile.eq_band_frequencies)
        curve = PRESET_CURVES.get(num_bands, {}).get(preset)
        return list(curve) if curve else [0] * num_bands

    def set_eq_preset(self, preset: EQPreset) -> bool:
        """Set an EQ preset."""
        self.last_error = None
        p = self.state.profile

        if not p.supports_eq:
            self.last_error = f"Equalizer is not supported on {p.display_name}."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        preset_bands = self._preset_bands_for_profile(p, preset)

        if self._simulate:
            self.state.eq_preset = preset
            self.state.eq_bands = preset_bands
            self._add_log(f"🎚️ EQ preset → {EQ_PRESET_NAMES.get(preset, 'Custom')}")
            self._notify()
            return True

        if not self.state.connected or not self._connection:
            self.last_error = "Device is not connected."
            self._add_log(f"✗ {self.last_error}")
            return False

        if self._refuse_on_status_link():
            return False

        if not experimental_commands_enabled():
            self.last_error = f"EQ on hardware is experimental: {EXPERIMENTAL_HINT}."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        payload = bytes([int(preset.value)])
        success = self._connection.send_command(OP_EQ_SET, payload)
        if success:
            # Sent, but the device does not acknowledge OP_EQ_SET, so it is unconfirmed.
            self.state.eq_preset = preset
            self.state.eq_bands = preset_bands
            self._add_log(f"🎚️ EQ preset → {EQ_PRESET_NAMES.get(preset, 'Custom')} (sent, unconfirmed)")
            self._notify()
            return True
        else:
            self.last_error = self._connection.last_error or "Failed to send EQ command."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

    def cycle_eq_preset(self) -> Optional[EQPreset]:
        """Cycle through standard EQ presets (Flat -> Jazz -> Vocal -> Bass -> Club)."""
        p = self.state.profile
        if not p.supports_eq:
            self.last_error = f"Equalizer is not supported on {p.display_name}."
            self._add_log(f"✗ {self.last_error}")
            return None

        cycle = PRESET_CYCLE
        current_idx = cycle.index(self.state.eq_preset) if self.state.eq_preset in cycle else -1
        next_preset = cycle[(current_idx + 1) % len(cycle)]
        if self.set_eq_preset(next_preset):
            return next_preset
        return None

    def set_eq_bands(self, bands: list[int]) -> bool:
        """Set custom EQ band values."""
        self.last_error = None
        p = self.state.profile

        if not p.supports_eq:
            self.last_error = f"Equalizer is not supported on {p.display_name}."
            self._add_log(f"✗ {self.last_error}")
            return False

        expected = len(p.eq_band_frequencies)
        if len(bands) != expected:
            self.last_error = f"EQ requires exactly {expected} bands for {p.display_name} (got {len(bands)})."
            self._add_log(f"✗ {self.last_error}")
            return False

        try:
            bands = [clamp_gain(b) for b in bands]
        except (TypeError, ValueError):
            self.last_error = f"EQ band gains must be numbers (got {bands!r})."
            self._add_log(f"✗ {self.last_error}")
            return False

        if self._simulate:
            self.state.eq_bands = bands
            self.state.eq_preset = EQPreset.CUSTOM
            self._add_log(f"🎚️ Custom EQ: {bands}")
            self._notify()
            return True

        if not self.state.connected or not self._connection:
            self.last_error = "Device is not connected."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        if self._refuse_on_status_link():
            return False

        if not experimental_commands_enabled():
            self.last_error = f"EQ on hardware is experimental: {EXPERIMENTAL_HINT}."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        # UNVERIFIED layout: [band count, gain0, gain1, ...], gains as int8 two's complement.
        payload = bytes([len(bands)] + [b & 0xFF for b in bands])
        success = self._connection.send_command(OP_EQ_SET, payload)
        if success:
            self.state.eq_bands = bands
            self.state.eq_preset = EQPreset.CUSTOM
            self._add_log(f"🎚️ Custom EQ: {bands} (sent, unconfirmed)")
            self._notify()
            return True
        else:
            self.last_error = self._connection.last_error or "Failed to send custom EQ command."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

    def save_eq_to_config(self) -> bool:
        """Persist active EQ preset and band levels to the user's config.json."""
        self.last_error = None
        try:
            cfg = load_config()
            cfg["eq_bands"] = list(self.state.eq_bands)
            cfg["eq_preset"] = self.state.eq_preset_name
            save_config(cfg)
            self._add_log("💾 Equalizer curve saved to config.json")
            return True
        except Exception as e:
            self.last_error = f"Failed to save EQ configuration: {e}"
            self._add_log(f"✗ {self.last_error}")
            return False

    # ─── Power ───────────────────────────────────────────────────────────

    def power_off(self) -> bool:
        """Power off the headset remotely."""
        self.last_error = None
        p = self.state.profile

        if not p.has_power_off_command:
            self.last_error = (
                f"Remote power-off is not supported on {p.display_name} "
                f"(earbuds power off automatically when placed in charging case)."
            )
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        if self._simulate:
            self.state.connected = False
            self.state.battery_level = -1
            self._add_log("⚡ Headset powered off (simulation)")
            self._notify()
            return True

        if not self.state.connected or not self._connection:
            self.last_error = "Device is not connected."
            self._add_log(f"✗ {self.last_error}")
            return False

        if self._refuse_on_status_link():
            return False

        if not experimental_commands_enabled():
            self.last_error = f"Remote power-off is experimental: {EXPERIMENTAL_HINT}."
            self._add_log(f"✗ {self.last_error}")
            self._notify()
            return False

        success = self._connection.send_command(OP_POWER_OFF)
        if success:
            self._add_log("⚡ Power off command sent (unconfirmed)")
            self.state.connected = False
            self._connection.disconnect()
        else:
            self.last_error = self._connection.last_error or "Failed to send power off command."
            self._add_log(f"✗ {self.last_error}")

        self._notify()
        return success

    # ─── Battery Health Tracking ─────────────────────────────────────────

    def log_health_reading(self, tracker: Optional[BatteryHealthTracker] = None) -> list[str]:
        """Record current battery readings to the health tracker."""
        if tracker is None:
            tracker = BatteryHealthTracker()
        return tracker.log_state(self.state)

    # ─── Device Info ─────────────────────────────────────────────────────

    def get_status_dict(self) -> dict:
        """Get a dictionary of the current headset or speaker state."""
        return {
            "connected": self.state.connected,
            "simulating": self._simulate,
            "device": self.state.device_name,
            "category": self.state.profile.category.value,
            "battery_scheme": self.state.profile.battery_scheme.value,
            "shows_tws_trio": self.state.shows_tws_trio,
            "battery": self.state.battery_level,
            "battery_left": self.state.battery_left,
            "battery_right": self.state.battery_right,
            "battery_case": self.state.battery_case,
            "noise_mode": self.state.noise_mode_name,
            "has_anc": self.state.profile.has_anc,
            "eq_preset": self.state.eq_preset_name,
            "eq_bands": self.state.eq_bands,
            "eq_type": self.state.profile.eq_type.value,
            "firmware": self.state.firmware_version,
            "address": self.state.bt_address,
            "protocol_verified": self.state.protocol_verified,
            "protocol_warning": self.state.protocol_warning,
        }

    # ─── Device Discovery ────────────────────────────────────────────────

    @staticmethod
    def discover_devices() -> list[dict]:
        """Find paired JBL devices."""
        return find_jbl_devices()
