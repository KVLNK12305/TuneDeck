"""
Airoha RACE protocol implementation for JBL headphones, earbuds, and speakers.

Handles RFCOMM communication, packet framing, and command encoding/decoding.
Based on community reverse-engineering of the Airoha RACE protocol.

Only the frame layout and the noise-control commands below have been
exercised on real hardware. Opcodes marked UNVERIFIED are guesses that no
response from a real device has confirmed.

Protocol frame format (no checksum byte):
┌──────────┬──────────┬──────────┬──────────┬──────────┐
│  0x05    │  Type    │  Length  │  Opcode  │ Payload  │
│  (magic) │  (1B)    │  (2B LE) │  (2B LE) │ (var)    │
└──────────┴──────────┴──────────┴──────────┴──────────┘
"""

import socket
import struct
import threading
import time
import datetime
import subprocess
import copy
import re
import os
import sys
import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional, Callable

from .exceptions import (
    ConfigError,
    BluetoothAdapterError,
    DeviceNotPairedError,
    ConnectionError as JBLConnectionError,
    ProtocolError,
)

from .sdp import browse_rfcomm_services

# ─── Constants ───────────────────────────────────────────────────────────────

RFCOMM_CHANNEL = 21
MAGIC_BYTE = 0x05
FRAME_TYPE_REQUEST = 0x5A
FRAME_TYPE_RESPONSE = 0x5B
FRAME_TYPE_NOTIFICATION = 0x5C

MAX_FRAME_LENGTH = 4096

# Put first in a PowerShell command whose output may hold names or paths: Windows
# PowerShell otherwise writes pipes in the old OEM code page, and "é" arrives garbled.
PS_UTF8 = "[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false; "

MAC_REGEX = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")


def is_valid_mac(address: str) -> bool:
    """Validate Bluetooth MAC address format (XX:XX:XX:XX:XX:XX or XX-XX-...).

    Every function that passes an address to an external tool (bluetoothctl,
    PowerShell) must check this first: the PowerShell helpers embed
    the address in a script string, so an unchecked value is code injection.
    """
    if not address or not isinstance(address, str):
        return False
    return bool(MAC_REGEX.match(address.strip()))


def normalize_mac(address: str) -> str:
    """Canonical upper-case, colon-separated form used as a cache/config key."""
    return (address or "").strip().upper().replace("-", ":")


def get_config_dir() -> Path:
    """Return configuration directory for TuneDeck / JBLPc across platforms."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        base = Path(xdg)
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path.home() / ".config"
    tunedeck_dir = base / "tunedeck"
    jblpc_dir = base / "jblpc"
    if tunedeck_dir.exists() and (tunedeck_dir / "config.json").exists():
        return tunedeck_dir
    return jblpc_dir


def get_config_file() -> Path:
    """Return configuration file path."""
    return get_config_dir() / "config.json"


CONFIG_DIR = get_config_dir()
CONFIG_FILE = get_config_file()


class NoiseMode(IntEnum):
    """Noise control modes supported by JBL headsets."""
    OFF = 0x00
    ANC = 0x01
    TALKTHRU = 0x09
    AMBIENT_AWARE = 0x0A


class EQPreset(IntEnum):
    """EQ presets."""
    FLAT = 0x00
    JAZZ = 0x01
    VOCAL = 0x02
    BASS = 0x03
    CLUB = 0x04
    CHILL = 0x05  # these two: speakers only
    ENERGETIC = 0x06
    CUSTOM = 0xFF


MODE_NAMES = {
    NoiseMode.OFF: "Off",
    NoiseMode.ANC: "ANC",
    NoiseMode.TALKTHRU: "TalkThru",
    NoiseMode.AMBIENT_AWARE: "Ambient Aware",
}

EQ_PRESET_NAMES = {
    EQPreset.FLAT: "Flat",
    EQPreset.JAZZ: "Jazz",
    EQPreset.VOCAL: "Vocal",
    EQPreset.BASS: "Bass Boost",
    EQPreset.CLUB: "Club",
    EQPreset.CHILL: "Chill",
    EQPreset.ENERGETIC: "Energetic",
    EQPreset.CUSTOM: "Custom",
}

# Noise control setter payloads (verified from community RE)
NOISE_SETTERS = {
    NoiseMode.ANC: bytes.fromhex("000A01"),
    NoiseMode.OFF: bytes.fromhex("000B"),
    NoiseMode.AMBIENT_AWARE: bytes.fromhex("000A0A"),
    NoiseMode.TALKTHRU: bytes.fromhex("000A09"),
}

# Opcodes
OP_NOISE_SET = 0x0E06          # Set noise control mode (confirmed on a physical headset)
OP_NOISE_GET = 0x0901          # Get/response noise control mode (confirmed on a physical headset)
OP_NOISE_GET_PAYLOAD = bytes.fromhex("0500")  # Query payload for noise status
# Never send 0x0402/0x0403 or 0x0A01. They were once taken for battery and EQ
# commands, but 0x04xx is flash storage access and 0x0A01 writes a persistent
# settings key, so a guessed payload can corrupt the headset's saved settings.
OP_BATTERY_PERCENTAGE = 0x0403
OP_BATTERY_GET = 0x0402
OP_POWER_OFF = 0x0104          # Power off the device (UNVERIFIED)
EQ_UNAVAILABLE = "No safe EQ command is known for this headset."


# ─── Frame Building & Parsing ────────────────────────────────────────────────

def build_request(opcode: int, payload: bytes = b"") -> bytes:
    """Build an Airoha RACE request frame."""
    length = 2 + len(payload)
    header = struct.pack("<BBH", MAGIC_BYTE, FRAME_TYPE_REQUEST, length)
    op = struct.pack("<H", opcode)
    return header + op + payload


@dataclass
class Frame:
    """A parsed protocol frame."""
    frame_type: int
    opcode: int
    payload: bytes
    timestamp: str = ""

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]

    @property
    def type_name(self) -> str:
        names = {
            FRAME_TYPE_REQUEST: "REQ",
            FRAME_TYPE_RESPONSE: "RSP",
            FRAME_TYPE_NOTIFICATION: "NTF",
        }
        return names.get(self.frame_type, f"0x{self.frame_type:02X}")

    @property
    def noise_mode(self) -> Optional[NoiseMode]:
        """Extract noise mode from a noise status response or notification."""
        if self.opcode == OP_NOISE_GET and len(self.payload) >= 4:
            try:
                return NoiseMode(self.payload[3])
            except ValueError:
                return None
        if self.opcode == OP_NOISE_SET and len(self.payload) >= 2:
            if self.payload.startswith(b"\x00\x0b"):
                return NoiseMode.OFF
            elif self.payload.startswith(b"\x00\x0a\x01"):
                return NoiseMode.ANC
            elif self.payload.startswith(b"\x00\x0a\x0a"):
                return NoiseMode.AMBIENT_AWARE
            elif self.payload.startswith(b"\x00\x0a\x09"):
                return NoiseMode.TALKTHRU
        return None

    @property
    def battery_level(self) -> Optional[int]:
        """Extract battery percentage from a battery response."""
        if self.opcode == OP_BATTERY_PERCENTAGE and len(self.payload) >= 1:
            val = self.payload[-1]
            if 0 <= val <= 100:
                return val
        if self.opcode == OP_BATTERY_GET and len(self.payload) >= 1:
            val = self.payload[0]
            if 0 <= val <= 100:
                return val
        return None

    def __repr__(self):
        return (
            f"Frame({self.type_name}, op=0x{self.opcode:04X}, "
            f"body={self.payload.hex(' ')}, t={self.timestamp})"
        )


def parse_frames(buf: bytes) -> tuple[list[Frame], bytes]:
    """
    Parse complete frames from a byte buffer.
    Discards garbage bytes before the magic byte and oversized frames.
    Returns (list_of_frames, remaining_bytes).
    """
    frames = []
    while len(buf) >= 4:
        # 1. Skip garbage bytes until MAGIC_BYTE
        if buf[0] != MAGIC_BYTE:
            next_magic = buf.find(bytes([MAGIC_BYTE]), 1)
            if next_magic == -1:
                # No magic byte in the buffer, discard all
                buf = b""
                break
            buf = buf[next_magic:]
            if len(buf) < 4:
                break

        frame_type = buf[1]
        length = struct.unpack_from("<H", buf, 2)[0]

        # 2. Check for oversized / corrupted frame length
        # Length covers opcode (2) + payload, so anything below 2 is corrupt
        if length < 2 or length > MAX_FRAME_LENGTH:
            # Corrupted frame length: drop magic byte and seek next
            buf = buf[1:]
            continue

        total = 4 + length  # header(4) + payload length
        if len(buf) < total:
            # Incomplete frame, wait for more chunks
            break

        opcode = struct.unpack_from("<H", buf, 4)[0]
        payload = buf[6:total]

        frames.append(Frame(frame_type, opcode, payload))
        buf = buf[total:]

    return frames, buf


# ─── Configuration ───────────────────────────────────────────────────────────

def _env_bluetooth_address() -> str:
    """Per-session address override from TUNEDECK_BD (or legacy JBL_BD)."""
    return (os.environ.get("TUNEDECK_BD") or os.environ.get("JBL_BD") or "").strip()


def _read_file_config(config_file: Path) -> dict:
    """Parse config.json; {} when absent. Raises ConfigError when unusable."""
    if not config_file.exists():
        return {}
    try:
        content = config_file.read_text(encoding="utf-8")
        if not content.strip():
            raise ConfigError(f"Configuration file {config_file} is empty.")
        file_config = json.loads(content)
        if not isinstance(file_config, dict):
            raise ConfigError(f"Configuration in {config_file} must be a JSON object.")
        return file_config
    except json.JSONDecodeError as e:
        raise ConfigError(f"Corrupt configuration file {config_file}: {e}") from e
    except OSError as e:
        raise ConfigError(f"Cannot read configuration file {config_file}: {e}") from e


def load_config() -> dict:
    """
    Load configuration from file, with the environment address override applied.
    Raises ConfigError if config.json is corrupt, empty, or unreadable.
    """
    config = {
        "bluetooth_address": "",
        "rfcomm_channel": RFCOMM_CHANNEL,
        "auto_connect": True,
        "eq_bands": [0] * 10,
    }
    config.update(_read_file_config(get_config_file()))

    env_addr = _env_bluetooth_address()
    if env_addr:
        config["bluetooth_address"] = env_addr
    return config


# shortcut: guards the threads of one process only; two TuneDeck processes saving
# in the same instant can still lose one change. Use a file lock if that shows up.
_CONFIG_LOCK = threading.RLock()


@contextmanager
def edit_config():
    """Change settings without losing another thread's: `with edit_config() as cfg: ...`.

    Nothing is written when the block raises or changes nothing.
    """
    with _CONFIG_LOCK:
        config = load_config()
        before = copy.deepcopy(config)
        yield config
        if config != before:
            save_config(config)


def save_config(config: dict):
    """Save configuration to file atomically.

    The dict comes from load_config() (use edit_config() to change settings), so it
    carries the TUNEDECK_BD/JBL_BD override; that is a per-session
    setting and must not be persisted over the user's saved address.
    The file is written to a temp file and renamed into place so a crash
    mid-write cannot leave a truncated config that breaks every later load.
    """
    config_dir = get_config_dir()
    config_file = get_config_file()
    to_write = dict(config)
    env_addr = _env_bluetooth_address()
    if env_addr and to_write.get("bluetooth_address") == env_addr:
        try:
            on_disk = _read_file_config(config_file)
        except ConfigError:
            on_disk = {}
        to_write["bluetooth_address"] = on_disk.get("bluetooth_address", "")

    tmp_file = config_file.with_name(f".{config_file.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        config_dir.mkdir(parents=True, exist_ok=True)
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(to_write, f, indent=2)
        os.replace(tmp_file, config_file)
    except OSError as e:
        try:
            tmp_file.unlink(missing_ok=True)
        except OSError:
            pass
        raise ConfigError(f"Cannot write configuration file {config_file}: {e}") from e


# ─── Bluetooth Connection ────────────────────────────────────────────────────

def rfcomm_unsupported_reason() -> Optional[str]:
    """Why this Python can't open RFCOMM sockets (e.g. macOS), or None if it can."""
    if hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM"):
        return None
    if sys.platform == "darwin":
        return (
            "Hardware control isn't available on macOS: Python has no Bluetooth RFCOMM sockets there. "
            "Use simulation mode (tunedeck --sim / tunedeck-gui --sim)."
        )
    return "Hardware control isn't available here: this Python has no Bluetooth RFCOMM socket support."


# NOTE: BluetoothConnection and raw opcode send/receive helpers are maintained
# here for backward compatibility with existing tests and scripts. In a future
# release, internal transport logic will fully migrate to jblpc.drivers.airoha_race.
class BluetoothConnection:
    """Manages the Bluetooth RFCOMM socket connection to the device."""

    def __init__(self, address: str, channel: int = RFCOMM_CHANNEL):
        self.address = address
        self.channel = channel
        self._sock: Optional[socket.socket] = None
        self._buffer = b""
        # Guards _sock and _buffer against concurrent poll/command threads.
        self._io_lock = threading.RLock()
        self.last_error: Optional[str] = None
        self.rx_frame_count: int = 0
        self.unparsed_bytes_sample: bytes = b""

    @property
    def connected(self) -> bool:
        with self._io_lock:
            return self._sock is not None

    def connect(self, timeout: float = 5.0) -> bool:
        """Establish RFCOMM connection to the device."""
        with self._io_lock:
            if self._sock is not None:
                return True

            self.last_error = None
            if not self.address:
                self.last_error = "No Bluetooth address specified."
                return False

            if not is_valid_mac(self.address):
                self.last_error = f"Invalid Bluetooth MAC address: '{self.address}'."
                return False

            unsupported = rfcomm_unsupported_reason()
            if unsupported:
                self.last_error = unsupported
                return False

            try:
                sock = socket.socket(
                    socket.AF_BLUETOOTH,
                    socket.SOCK_STREAM,
                    socket.BTPROTO_RFCOMM
                )
                sock.settimeout(timeout)
                sock.connect((self.address, self.channel))
                self._sock = sock
                self._buffer = b""
                self.rx_frame_count = 0
                self.unparsed_bytes_sample = b""
                return True
            except PermissionError as e:
                self._sock = None
                self.last_error = f"Permission denied accessing Bluetooth socket: {e}"
                return False
            except ConnectionRefusedError as e:
                self._sock = None
                self.last_error = f"Connection refused by {self.address} on RFCOMM channel {self.channel}: {e}"
                return False
            except (socket.timeout, TimeoutError) as e:
                self._sock = None
                self.last_error = f"Connection timeout after {timeout}s connecting to {self.address}: {e}"
                return False
            except (OSError, socket.error) as e:
                self._sock = None
                self.last_error = f"Failed to connect to {self.address}: {e}"
                return False

    def disconnect(self):
        """Close the RFCOMM connection."""
        with self._io_lock:
            if self._sock:
                try:
                    self._sock.close()
                except OSError as e:
                    self.last_error = f"Error closing socket: {e}"
                self._sock = None
                self._buffer = b""

    def send(self, data: bytes) -> bool:
        """Send raw bytes over the RFCOMM socket."""
        with self._io_lock:
            if self._sock is None:
                self.last_error = "Cannot send: not connected."
                return False
            try:
                self._sock.sendall(data)
                return True
            except (OSError, socket.error) as e:
                self.last_error = f"Send error: {e}"
                self.disconnect()
                return False

    def send_command(self, opcode: int, payload: bytes = b"") -> bool:
        """Build and send a protocol command."""
        return self.send(build_request(opcode, payload))

    def receive(self, timeout: float = 2.0) -> list[Frame]:
        """Receive and parse protocol frames non-blocking with timeout."""
        with self._io_lock:
            sock = self._sock
            if sock is None:
                return []

            frames = []
            end_time = time.monotonic() + timeout

            while True:
                remaining = end_time - time.monotonic()
                if remaining <= 0:
                    break

                sock.settimeout(min(0.2, remaining))
                try:
                    chunk = sock.recv(4096)
                    if not chunk:
                        self.last_error = "Remote device disconnected unexpectedly mid-session."
                        self.disconnect()
                        break
                    self._buffer += chunk
                except socket.timeout:
                    if not self._buffer:
                        continue
                except (OSError, socket.error) as e:
                    self.last_error = f"Receive error: {e}"
                    self.disconnect()
                    break

                prev_buf = self._buffer
                parsed, self._buffer = parse_frames(self._buffer)
                if parsed:
                    self.rx_frame_count += len(parsed)
                elif prev_buf and len(self._buffer) < len(prev_buf) and not self.unparsed_bytes_sample:
                    # Capture non-RACE bytes discarded by parse_frames for protocol diagnostics.
                    self.unparsed_bytes_sample = prev_buf[:64]
                frames.extend(parsed)

                if frames:
                    break

            return frames

    def send_and_receive(
        self,
        opcode: int,
        payload: bytes = b"",
        timeout: float = 2.0,
        expect_opcode: Optional[int] = None,
    ) -> list[Frame]:
        """Send a command and wait for response frames."""
        with self._io_lock:
            if not self.send_command(opcode, payload):
                return []
            frames = self.receive(timeout)
            if expect_opcode is not None and frames:
                if frames[0].opcode != expect_opcode:
                    raise ProtocolError(
                        f"Unexpected response opcode: expected 0x{expect_opcode:04X}, "
                        f"got 0x{frames[0].opcode:04X}"
                    )
            return frames


def is_jbl_device_name(name: str) -> bool:
    """Check if a Bluetooth broadcast name belongs to a JBL device.

    JBL devices broadcast names that start with or contain "JBL". Bare product
    words ("Live", "Charge", "Club", "770") are too common to match on, so
    renamed devices are recognised via the vendor ID instead (is_harman_jbl_info).
    """
    if not name or not isinstance(name, str):
        return False
    return "JBL" in name.upper()


# Harman's Bluetooth SIG company IDs: 0x0057 (Harman International Industries)
# and 0x075A (HARMAN CO.,LTD.).
HARMAN_VENDOR_REGEX = re.compile(r"Modalias:\s*bluetooth:v(0057|075A)", re.IGNORECASE)
AIROHA_RACE_UUID = "5052494d-2dab-0341-6972-6f6861424c45"
AIROHA_SPP_UUID = "00000000-0000-0000-0099-aabbccddeeff"  # carries RACE too (Tune 770NC)


def is_harman_jbl_info(info_stdout: str) -> tuple[bool, str]:
    """
    Examines bluetoothctl info output.
    Returns (is_jbl, hardware_name).
    Identifies JBL devices via Harman Bluetooth SIG vendor ID (0x0057 / 0x075A),
    Airoha RACE protocol UUID, or factory hardware broadcast Name.
    """
    if not info_stdout:
        return False, ""

    m_name = re.search(r"^\s*Name:\s*(.+)$", info_stdout, re.MULTILINE)
    hw_name = m_name.group(1).strip() if m_name else ""
    m_alias = re.search(r"^\s*Alias:\s*(.+)$", info_stdout, re.MULTILINE)
    alias = m_alias.group(1).strip() if m_alias else ""

    if HARMAN_VENDOR_REGEX.search(info_stdout):
        return True, hw_name or alias
    if AIROHA_RACE_UUID in info_stdout.lower():
        return True, hw_name or alias
    if is_jbl_device_name(hw_name) or is_jbl_device_name(alias):
        return True, hw_name or alias

    return False, hw_name or alias


def _win_no_window_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_windows_jbl_devices() -> list[dict]:
    """Discover paired and connected JBL devices on Windows (native SetupAPI first, PowerShell fallback)."""
    try:
        from .platform.windows_bt import find_windows_jbl_devices_native
        native = find_windows_jbl_devices_native()
        if native is not None:
            return native
    except Exception:
        pass

    devices = []
    try:
        cmd = [
            "powershell.exe", "-NoProfile", "-Command",
            PS_UTF8 + "Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
            "Where-Object { $_.FriendlyName -match 'JBL' -or $_.InstanceId -match 'VID&0001(0057|075A)' } | "
            "Select-Object FriendlyName, InstanceId, Status | ConvertTo-Json"
        ]
        res = subprocess.run(
            cmd,
            capture_output=True,
            timeout=5,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_win_no_window_flags(),
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout)
            items = raw if isinstance(raw, list) else [raw]
            for item in items:
                name = item.get("FriendlyName", "").strip()
                inst_id = item.get("InstanceId", "")
                is_harman_id = bool(re.search(r"VID&0001(0057|075A)", inst_id, re.IGNORECASE))
                if not (is_jbl_device_name(name) or is_harman_id):
                    continue
                status = item.get("Status", "")
                match = re.search(r"DEV_([0-9A-Fa-f]{12})", inst_id)
                formatted_mac = ""
                if match:
                    raw_mac = match.group(1).upper()
                    formatted_mac = ":".join(raw_mac[i:i+2] for i in range(0, 12, 2))
                is_conn = (status == "OK")
                devices.append({"address": formatted_mac, "name": name, "connected": is_conn})
    except Exception:
        devices = []
    devices.sort(key=lambda d: (0 if d.get("connected") else 1, d.get("name", "")))
    return devices


def find_macos_jbl_devices() -> list[dict]:
    """Discover paired and connected JBL devices on macOS via system_profiler."""
    devices = []
    try:
        res = subprocess.run(
            ["system_profiler", "SPBluetoothDataType", "-json"],
            capture_output=True,
            timeout=5
        )
        if res.returncode == 0:
            data = json.loads(res.stdout.decode("utf-8", errors="replace"))
            bt_items = data.get("SPBluetoothDataType", [{}])
            if bt_items:
                bt_data = bt_items[0]
                for conn_key, is_conn in [("device_connected", True), ("device_not_connected", False)]:
                    sub = bt_data.get(conn_key, [])
                    raw_items = sub if isinstance(sub, list) else ([sub] if isinstance(sub, dict) else [])
                    for entry in raw_items:
                        if isinstance(entry, dict):
                            for dev_name, dev_info in entry.items():
                                is_mfr_harman = False
                                if isinstance(dev_info, dict):
                                    mfr = str(dev_info.get("device_manufacturer", "")).lower()
                                    if "harman" in mfr or "0x0057" in mfr or "0x075a" in mfr:
                                        is_mfr_harman = True
                                if is_jbl_device_name(dev_name) or is_mfr_harman:
                                    addr = ""
                                    if isinstance(dev_info, dict):
                                        addr = dev_info.get("device_address", "") or dev_info.get("device_mac", "")
                                    addr = addr.replace("-", ":").upper()
                                    devices.append({"address": addr, "name": dev_name, "connected": is_conn})
    except Exception:
        devices = []
    devices.sort(key=lambda d: (0 if d.get("connected") else 1, d.get("name", "")))
    return devices


# ─── Device Discovery & System Probing ──────────────────────────────────────

def _bluez_dbus_state() -> Optional[dict]:
    """BlueZ state over D-Bus, used when `bluetoothctl` is not installed.

    Several distros package bluetoothctl separately from the BlueZ daemon.
    Returns None when bluetoothctl should be used, or D-Bus is unavailable too.
    """
    if not sys.platform.startswith("linux") or shutil.which("bluetoothctl"):
        return None
    try:
        from .platform.linux_dbus import get_bluez_state_dbus
        return get_bluez_state_dbus()
    except Exception:
        return None


def _bluez_dbus_device(state: dict, address: str) -> dict:
    wanted = normalize_mac(address)
    return next((d for d in state["devices"] if d["address"].upper() == wanted), {})


def check_bluetoothctl_available():
    """Verify that bluetoothctl is installed and accessible (Linux)."""
    try:
        subprocess.run(["bluetoothctl", "--version"], capture_output=True, timeout=3)
    except FileNotFoundError:
        raise BluetoothAdapterError("bluetoothctl utility is not installed on this system.")
    except subprocess.TimeoutExpired:
        raise BluetoothAdapterError("bluetoothctl timed out checking version.")
    check_bluetooth_service_running()


def check_bluetooth_service_running():
    """Fail fast when the BlueZ daemon is stopped; bluetoothctl otherwise blocks until timeout.

    Only checked where systemd is available (not inside Flatpak sandboxes).
    """
    if not shutil.which("systemctl"):
        return
    try:
        res = subprocess.run(
            ["systemctl", "is-active", "bluetooth"], capture_output=True, encoding="utf-8", errors="replace", timeout=3
        )
    except (OSError, subprocess.SubprocessError):
        return
    state = res.stdout.strip() if isinstance(res.stdout, str) else ""
    if state in ("inactive", "failed"):
        raise BluetoothAdapterError(
            "The Bluetooth service is not running. "
            "Start it with: sudo systemctl enable --now bluetooth"
        )


def check_bluetooth_adapter_powered():
    """Verify that the local Bluetooth controller exists and is powered on."""
    if sys.platform == "win32":
        try:
            from .platform.windows_bt import check_bluetooth_adapter_powered_win32
            powered = check_bluetooth_adapter_powered_win32()
            if powered is False:
                raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.")
            if powered is True:
                return
        except BluetoothAdapterError:
            raise
        except Exception:
            pass

        try:
            cmd = ["powershell.exe", "-NoProfile", "-Command",
                   "(Get-PnpDevice -Class Bluetooth -Status OK -ErrorAction SilentlyContinue).Count"]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=4,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_win_no_window_flags(),
            )
            if res.returncode == 0:
                count = int(res.stdout.strip() or "0")
                if count == 0:
                    raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.")
                return
        except BluetoothAdapterError:
            raise
        except Exception:
            pass  # PowerShell unavailable; fall back to opening a socket

        if hasattr(socket, "AF_BLUETOOTH"):
            try:
                s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                s.close()
            except Exception as e:
                raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.") from e
        return
    elif sys.platform == "darwin":
        try:
            res = subprocess.run(["system_profiler", "SPBluetoothDataType", "-json"],
                                 capture_output=True, timeout=5)
            if res.returncode == 0:
                data = json.loads(res.stdout.decode("utf-8", errors="replace"))
                bt_items = data.get("SPBluetoothDataType", [{}])
                if bt_items:
                    props = bt_items[0].get("controller_properties", {})
                    state = props.get("controller_state", "")
                    if state and "off" in state.lower():
                        raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.")
                    return
        except BluetoothAdapterError:
            raise
        except Exception:
            pass  # Adapter state unknown; the connect attempt will report failures
        return

    # Linux (BlueZ / bluetoothctl)
    state = _bluez_dbus_state()
    if state is not None:
        if not state["powered"]:
            raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.")
        return
    check_bluetoothctl_available()
    try:
        res = subprocess.run(["bluetoothctl", "show"], capture_output=True, timeout=5)
        stdout = res.stdout.decode("utf-8", errors="replace")
        if "No default controller available" in stdout or "Powered: no" in stdout:
            raise BluetoothAdapterError("Bluetooth adapter is powered off or missing.")
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        raise BluetoothAdapterError(f"Bluetooth adapter check failed: {e}") from e


def find_jbl_devices() -> list[dict]:
    """Discover paired and connected JBL devices across platforms.

    On Linux and Windows, connected headsets of other brands follow, marked "other_brand":
    they must never be sent a JBL command.
    """
    if sys.platform == "win32":
        from .platform.windows_bt import paired_devices_win32
        found, paired = find_windows_jbl_devices(), paired_devices_win32()
        for dev in found:
            dev["connected"] = paired.get(dev["address"], dev)["connected"]
        found.sort(key=lambda d: (not d["connected"], d["name"]))
        jbl = {d["address"] for d in found}
        others = [
            {"address": address, "name": d["name"] or address, "connected": True, "other_brand": True}
            for address, d in paired.items()
            if d["headset"] and d["connected"] and address not in jbl and not is_jbl_device_name(d["name"])
        ]
        return found + sorted(others, key=lambda d: d["name"])
    elif sys.platform == "darwin":
        return find_macos_jbl_devices()

    # Linux (BlueZ / bluetoothctl)
    state = _bluez_dbus_state()
    if state is not None:
        found = [
            {"address": d["address"], "name": d["name"] or d["alias"] or d["address"], "connected": d["connected"]}
            for d in state["devices"] if d["is_jbl"]
        ]
        found.sort(key=lambda d: (not d["connected"], d["name"]))
        others = [
            {"address": d["address"], "name": d["name"] or d["alias"] or d["address"], "connected": True, "other_brand": True}
            for d in state["devices"]
            if d["connected"] and not d["is_jbl"] and d.get("icon", "").startswith("audio-head")
        ]
        return found + sorted(others, key=lambda d: d["name"])
    check_bluetoothctl_available()
    devices = []
    others = []
    seen = set()
    try:
        # 1. Query currently connected devices first
        connected_macs = set()
        try:
            conn_res = subprocess.run(
                ["bluetoothctl", "devices", "Connected"],
                capture_output=True,
                timeout=3
            )
            conn_stdout = conn_res.stdout.decode("utf-8", errors="replace")
            for cline in conn_stdout.splitlines():
                cm = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s*(.*)", cline)
                if cm:
                    c_addr = cm.group(1).upper()
                    c_name = cm.group(2).strip()
                    connected_macs.add(c_addr)
                    # For connected devices, verify JBL identity via name or hardware vendor signature
                    if is_jbl_device_name(c_name):
                        seen.add(c_addr)
                        devices.append({"address": cm.group(1), "name": c_name, "connected": True})
                    else:
                        # Check bluetoothctl info for Harman signature even if device was renamed by user
                        try:
                            info_res = subprocess.run(["bluetoothctl", "info", cm.group(1)], capture_output=True, timeout=2)
                            info = info_res.stdout.decode("utf-8", errors="replace")
                            is_jbl, true_name = is_harman_jbl_info(info)
                            if is_jbl:
                                seen.add(c_addr)
                                devices.append({"address": cm.group(1), "name": true_name or c_name, "connected": True})
                            elif re.search(r"^\s*Icon: audio-head", info, re.MULTILINE):
                                seen.add(c_addr)
                                others.append({"address": cm.group(1), "name": c_name, "connected": True, "other_brand": True})
                        except Exception:
                            pass
        except Exception:
            pass

        # 2. Query all known/paired Bluetooth devices
        result = subprocess.run(
            ["bluetoothctl", "devices"],
            capture_output=True,
            timeout=5
        )
        stdout = result.stdout.decode("utf-8", errors="replace")

        for line in stdout.splitlines():
            match = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s+(.+)", line)
            if match:
                addr, name = match.groups()
                addr_upper = addr.upper()
                if addr_upper in seen:
                    continue
                name_clean = name.strip()
                is_conn = (addr_upper in connected_macs)
                if is_jbl_device_name(name_clean):
                    seen.add(addr_upper)
                    devices.append({"address": addr, "name": name_clean, "connected": is_conn})
                elif is_conn:
                    # Check info for renamed connected device
                    try:
                        info_res = subprocess.run(["bluetoothctl", "info", addr], capture_output=True, timeout=2)
                        is_jbl, true_name = is_harman_jbl_info(info_res.stdout.decode("utf-8", errors="replace"))
                        if is_jbl:
                            seen.add(addr_upper)
                            devices.append({"address": addr, "name": true_name or name_clean, "connected": True})
                    except Exception:
                        pass
    except subprocess.TimeoutExpired:
        raise BluetoothAdapterError("bluetoothctl timed out while listing devices.")

    # Sort: currently connected devices first, then alphabetically
    devices.sort(key=lambda d: (0 if d.get("connected") else 1, d.get("name", "")))
    return devices + others


def get_active_jbl_device() -> Optional[dict]:
    """
    Find the currently active JBL device.
    Prioritizes any currently CONNECTED JBL device at runtime.
    If none is currently connected, falls back to the configured address
    or first paired JBL device.
    """
    devices = find_jbl_devices()
    if not devices:
        return None

    # 1. Any currently connected device comes first
    for dev in devices:
        if dev.get("connected"):
            return dev

    # 2. Check if a previously configured device is available among paired devices
    try:
        cfg = load_config()
        saved_mac = cfg.get("bluetooth_address", "").strip().upper()
        if saved_mac:
            for dev in devices:
                if dev.get("address", "").upper() == saved_mac:
                    return dev
    except Exception:
        pass

    # 3. Default to first paired JBL device
    return devices[0]


def check_device_connected(address: str) -> bool:
    """Check if a Bluetooth device is currently connected."""
    if not is_valid_mac(address):
        return False
    if sys.platform == "win32":
        try:
            from .platform.windows_bt import check_device_connected_win32
            native_conn = check_device_connected_win32(address)
            if native_conn is not None:
                return native_conn
        except Exception:
            pass
        try:
            clean_addr = address.replace(":", "").replace("-", "")
            cmd = ["powershell.exe", "-NoProfile", "-Command",
                   f"Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
                   f"Where-Object {{ $_.InstanceId -like '*{clean_addr}*' }} | "
                   f"Select-Object -ExpandProperty Status"]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=4,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_win_no_window_flags(),
            )
            if res.returncode == 0:
                return "OK" in res.stdout
        except Exception:
            pass
        # Status unknown; let the RFCOMM connect attempt decide.
        return True
    elif sys.platform == "darwin":
        try:
            devs = find_macos_jbl_devices()
            norm = address.upper().replace("-", ":")
            return any(d.get("address", "").upper() == norm for d in devs)
        except Exception:
            # Status unknown; let the RFCOMM connect attempt decide.
            return True

    # Linux (BlueZ / bluetoothctl)
    state = _bluez_dbus_state()
    if state is not None:
        return bool(_bluez_dbus_device(state, address).get("connected"))
    check_bluetoothctl_available()
    try:
        result = subprocess.run(
            ["bluetoothctl", "info", address],
            capture_output=True,
            timeout=5
        )
        stdout = result.stdout.decode("utf-8", errors="replace")
        if "Device " not in stdout or "not available" in stdout.lower():
            return False
        return "Connected: yes" in stdout
    except subprocess.TimeoutExpired:
        return False


def check_device_paired(address: str) -> bool:
    """Check if a Bluetooth device is paired."""
    if not is_valid_mac(address):
        return False
    if sys.platform == "win32":
        try:
            from .platform.windows_bt import check_device_paired_win32
            native_paired = check_device_paired_win32(address)
            if native_paired is not None:
                return native_paired
        except Exception:
            pass
        try:
            devs = find_windows_jbl_devices()
            norm = address.upper().replace("-", ":")
            if any(d.get("address", "").upper() == norm for d in devs if d.get("address")):
                return True
            clean_addr = address.replace(":", "").replace("-", "")
            cmd = ["powershell.exe", "-NoProfile", "-Command",
                   f"(Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
                   f"Where-Object {{ $_.InstanceId -like '*{clean_addr}*' }}).Count"]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=4,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_win_no_window_flags(),
            )
            if res.returncode == 0:
                return int(res.stdout.strip() or "0") > 0
        except Exception:
            pass
        # Status unknown; let the RFCOMM connect attempt decide.
        return True
    elif sys.platform == "darwin":
        try:
            devs = find_macos_jbl_devices()
            norm = address.upper().replace("-", ":")
            return any(d.get("address", "").upper() == norm for d in devs if d.get("address"))
        except Exception:
            # Status unknown; let the RFCOMM connect attempt decide.
            return True

    # Linux (BlueZ / bluetoothctl)
    state = _bluez_dbus_state()
    if state is not None:
        return bool(_bluez_dbus_device(state, address).get("paired"))
    check_bluetoothctl_available()
    try:
        result = subprocess.run(
            ["bluetoothctl", "info", address],
            capture_output=True,
            timeout=5
        )
        stdout = result.stdout.decode("utf-8", errors="replace")
        return "Paired: yes" in stdout
    except subprocess.TimeoutExpired:
        return False


def get_system_battery_level(address: str) -> Optional[int]:
    """
    Get battery percentage reported by the operating system Bluetooth subsystem
    (Linux BlueZ/bluetoothctl/UPower, macOS system_profiler, Windows PowerShell/PnP).
    Returns integer 0-100 or None if unavailable.
    """
    if not address or not is_valid_mac(address):
        return None

    if sys.platform == "win32":
        try:
            from .platform.windows_bt import get_system_battery_level_win32
            native_batt = get_system_battery_level_win32(address)
            if native_batt is not None:
                return native_batt
        except Exception:
            pass
        try:
            clean_addr = address.replace(":", "").replace("-", "")
            cmd = [
                "powershell.exe", "-NoProfile", "-Command",
                f"$dev = Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Where-Object {{ $_.InstanceId -like '*{clean_addr}*' }} | Select-Object -First 1; "
                "if ($dev) { (Get-PnpDeviceProperty -InstanceId $dev.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue).Data }"
            ]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=4,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_win_no_window_flags(),
            )
            if res.returncode == 0:
                raw = res.stdout.strip()
                if raw.isdigit():
                    val = int(raw)
                    if 0 <= val <= 100:
                        return val
        except Exception:
            pass
        return None

    elif sys.platform == "darwin":
        try:
            res = subprocess.run(["system_profiler", "SPBluetoothDataType", "-json"],
                                 capture_output=True, timeout=5)
            if res.returncode == 0:
                raw_json = res.stdout.decode("utf-8", errors="replace")
                m = re.search(r'"(?:device_batteryLevelMain|batteryPercentCase|battery_percent)"\s*:\s*"?(\d+)"?', raw_json)
                if m:
                    val = int(m.group(1))
                    if 0 <= val <= 100:
                        return val
        except Exception:
            pass
        return None

    # Linux (BlueZ / bluetoothctl / UPower)
    state = _bluez_dbus_state()
    if state is not None:
        level = _bluez_dbus_device(state, address).get("battery")
        if level is not None:
            return level
    try:
        check_bluetoothctl_available()
        res = subprocess.run(
            ["bluetoothctl", "info", address],
            capture_output=True,
            timeout=5
        )
        stdout = res.stdout.decode("utf-8", errors="replace")
        m = re.search(r"Battery Percentage:\s*(?:0x[0-9a-fA-F]+\s*\()?(\d+)\)?", stdout)
        if m:
            val = int(m.group(1))
            if 0 <= val <= 100:
                return val
    except Exception:
        pass

    # Optional fallback to upower on Linux
    try:
        res = subprocess.run(["upower", "-e"], capture_output=True, timeout=3, encoding="utf-8", errors="replace")
        if res.returncode == 0:
            mac_clean = address.replace(":", "_").lower()
            for line in res.stdout.splitlines():
                if mac_clean in line.lower():
                    info = subprocess.run(["upower", "-i", line.strip()], capture_output=True, timeout=3, encoding="utf-8", errors="replace")
                    m = re.search(r"percentage:\s*(\d+)%", info.stdout)
                    if m:
                        val = int(m.group(1))
                        if 0 <= val <= 100:
                            return val
    except Exception:
        pass

    return None


_RACE_SERVICE_NAME = re.compile(r"airoha|\brace\b", re.IGNORECASE)


def race_channel_from_services(services: list[dict]) -> Optional[int]:
    """RFCOMM channel of the first SDP record that looks like Airoha RACE.

    A record qualifies by either Airoha service UUID or by a service name naming
    Airoha/RACE as a whole word ("race" as a substring also hits names like
    "Trace Logger").
    """
    for svc in services:
        uuids_blob = " ".join(svc.get("uuids") or []).lower()
        name = svc.get("name") or ""
        if (AIROHA_RACE_UUID in uuids_blob or AIROHA_SPP_UUID in uuids_blob or _RACE_SERVICE_NAME.search(name)) and svc.get("channel"):
            return int(svc["channel"])
    return None


def inspect_bluetooth_services(address: str, connected: bool = True) -> dict:
    """Collect OS Bluetooth UUIDs and SDP RFCOMM services for diagnostics.

    The device itself is only queried when `connected`; paging one that is
    switched off just waits for a timeout.
    """
    info: dict = {"uuids": [], "sdp_services": [], "race_channel": None}
    if not is_valid_mac(address):
        return info

    if connected:
        info["sdp_services"] = browse_rfcomm_services(address)
        info["race_channel"] = race_channel_from_services(info["sdp_services"])

    if sys.platform.startswith("linux"):
        try:
            res = subprocess.run(
                ["bluetoothctl", "info", address],
                capture_output=True,
                timeout=4,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    s = line.strip()
                    if s.startswith("UUID:") or s.startswith("Modalias:"):
                        info["uuids"].append(s)
        except Exception:
            pass

    elif sys.platform == "win32":
        try:
            clean_addr = address.replace(":", "").replace("-", "")
            cmd = [
                "powershell.exe", "-NoProfile", "-Command",
                PS_UTF8 + f"Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | "
                f"Where-Object {{ $_.InstanceId -like '*{clean_addr}*' }} | "
                f"Select-Object FriendlyName, Status, InstanceId | ConvertTo-Json -Compress",
            ]
            res = subprocess.run(
                cmd,
                capture_output=True,
                timeout=5,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_win_no_window_flags(),
            )
            if res.returncode == 0 and res.stdout.strip():
                info["windows_pnp"] = json.loads(res.stdout.strip())
        except Exception:
            pass

    return info


RFCOMM_MAX_CHANNEL = 30
# Every valid RFCOMM server channel (1-30), with the usual RACE channel first.
DEFAULT_PROBE_CHANNELS = [RFCOMM_CHANNEL] + [c for c in range(1, RFCOMM_MAX_CHANNEL + 1) if c != RFCOMM_CHANNEL]


def is_race_reply(frames: list["Frame"]) -> bool:
    """True if any frame is a genuine RACE response/notification (not an echo or stray 0x05 byte)."""
    return any(f.frame_type in (FRAME_TYPE_RESPONSE, FRAME_TYPE_NOTIFICATION) for f in frames)


def probe_rfcomm_channels(
    address: str,
    channels: Optional[list[int]] = None,
    timeout: float = 1.2,
    stop_on_race: bool = False,
) -> list[dict]:
    """Scan RFCOMM channels on `address`, draining greetings and testing Airoha RACE `OP_NOISE_GET`.

    The probe only sends the read-only noise-status query. With `stop_on_race`,
    scanning stops at the first channel that answers with RACE frames.
    """
    from .fastpair import is_fast_pair_greeting  # fastpair imports this module

    unsupported = rfcomm_unsupported_reason()
    if unsupported:
        return [{"channel": None, "status": "unsupported", "error": unsupported}]

    if not is_valid_mac(address):
        return [{"channel": None, "status": "error", "error": f"Invalid MAC address: {address}"}]

    scan_channels = channels or list(DEFAULT_PROBE_CHANNELS)
    results: list[dict] = []
    probe_req = build_request(OP_NOISE_GET, OP_NOISE_GET_PAYLOAD)

    for ch in scan_channels:
        entry: dict = {
            "channel": ch,
            "status": "unknown",
            "unsolicited_hex": "",
            "race_probe_hex": "",
            "parsed_frames": [],
            "race_responded": False,
        }
        sock = None
        try:
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.settimeout(timeout)
            sock.connect((address, ch))
            entry["status"] = "open"

            # 1. Drain any unsolicited greeting bytes immediately after connect
            sock.settimeout(0.35)
            unsolicited = b""
            try:
                unsolicited = sock.recv(1024)
            except (socket.timeout, OSError):
                pass
            if unsolicited:
                entry["unsolicited_hex"] = unsolicited.hex(" ")
                entry["fast_pair"] = is_fast_pair_greeting(unsolicited)

            # 2. Send Airoha RACE OP_NOISE_GET and capture raw reply, unless the
            #    channel has already identified itself as something else
            reply = b""
            if not entry.get("fast_pair"):
                sock.settimeout(timeout)
                sock.sendall(probe_req)
                try:
                    reply = sock.recv(1024)
                except (socket.timeout, OSError):
                    pass
            if reply:
                entry["race_probe_hex"] = reply.hex(" ")

            combined = unsolicited + reply
            if combined:
                frames, _ = parse_frames(combined)
                entry["parsed_frames"] = [repr(f) for f in frames]
                entry["race_responded"] = is_race_reply(frames)
        except ConnectionRefusedError as e:
            entry["status"] = "refused"
            entry["error"] = str(e)
        except (socket.timeout, TimeoutError) as e:
            entry["status"] = "timeout"
            entry["error"] = str(e)
        except (OSError, socket.error) as e:
            entry["status"] = "error"
            entry["error"] = str(e)
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        results.append(entry)
        if stop_on_race and entry["race_responded"]:
            break

    return results


def find_race_rfcomm_channel(
    address: str,
    skip: tuple[int, ...] = (),
    timeout: float = 1.2,
    channels: Optional[list[int]] = None,
) -> tuple[Optional[int], list[dict]]:
    """Probe `channels` (default: all 30) for the one that answers Airoha RACE.

    Pass the channels the device advertises whenever they are known: dialing
    unadvertised channels has been seen to drop the whole Bluetooth link.
    Returns (channel or None, probe results). Channels in `skip` (already
    tried) are not probed again.
    """
    order = [c for c in (DEFAULT_PROBE_CHANNELS if channels is None else channels) if c not in skip]
    if not order:
        return None, []
    results = probe_rfcomm_channels(address, channels=order, timeout=timeout, stop_on_race=True)
    for r in results:
        if r.get("race_responded"):
            return r["channel"], results
    return None, results


def get_cached_race_channel(address: str) -> Optional[int]:
    """RACE channel remembered for this device from an earlier successful scan."""
    if not address:
        return None
    try:
        cache = load_config().get("race_channels") or {}
        ch = cache.get(normalize_mac(address)) if isinstance(cache, dict) else None
        if isinstance(ch, int) and not isinstance(ch, bool) and 1 <= ch <= RFCOMM_MAX_CHANNEL:
            return ch
    except ConfigError:
        pass
    return None


def save_cached_race_channel(address: str, channel: Optional[int]) -> None:
    """Remember (or with None, forget) the RACE channel for this device. Never raises."""
    if not address:
        return
    try:
        with edit_config() as config:
            cache = config.get("race_channels")
            cache = dict(cache) if isinstance(cache, dict) else {}
            key = normalize_mac(address)
            if channel is None:
                if key not in cache:
                    return
                cache.pop(key)
            else:
                cache[key] = int(channel)
            config["race_channels"] = cache
    except ConfigError:
        pass


def summarize_race_scan(results: list[dict]) -> str:
    """One-line human summary of a failed RACE channel scan."""
    unsupported = next((r.get("error") for r in results if r.get("status") == "unsupported"), None)
    if unsupported:
        return unsupported
    if not results:
        return "the device advertises no channel that could carry it"
    tried = [r["channel"] for r in results if r.get("channel")]
    scope = f"scanned RFCOMM channels 1-{RFCOMM_MAX_CHANNEL}" if len(tried) > 15 else (
        f"tried RFCOMM channel(s) {', '.join(map(str, tried))}"
    )
    open_chs = [str(r["channel"]) for r in results if r.get("status") == "open" and r.get("channel")]
    if open_chs:
        return f"{scope}; channel(s) {', '.join(open_chs)} are open but none answered the Airoha RACE protocol"
    return f"{scope}; none accepted a connection"
