"""
Driver for JBL headsets (and the Go 4 and Clip 5 speakers) controlled over Bluetooth LE (most models since 2021).

Harman's own protocol, on a vendor GATT service. Two generations share that
service and differ in framing (H = host to headset):

- AA:          AA | command | length | payload                e.g. H aa 91 01 11
- Protocol 4:  00 DD | command u16 | count | index | length u16 | payload
               payload = [status u16 in replies] + (tag u16 | length u16 | value)*

connect() asks in both framings, the catalog's guess first, and keeps the one
that answers. Commands come from Bluetooth captures: Tune 255NC (issue #2),
Live 770NC and Tune 780NC, and a Go 4 for the speaker commands. See docs/research/jbl_protocol_families.md.
"""

import asyncio
import atexit
import re
import struct
import threading
from collections import deque
from typing import Optional

from .base import BaseDeviceDriver, DriverCapability, DriverEvent
from ..models import SUPPORTED_MODELS, DeviceCategory, ProtocolFamily, match_device_profile
from ..protocol import EQ_UNAVAILABLE, MODE_NAMES, EQPreset, NoiseMode, find_jbl_devices, normalize_mac

SERVICE_UUID = "65786365-6c70-6f69-6e74-2e636f6d0000"
NOTIFY_UUID = "65786365-6c70-6f69-6e74-2e636f6d0001"
WRITE_UUID = "65786365-6c70-6f69-6e74-2e636f6d0002"

AA = ProtocolFamily.HARMAN_BLE
V4 = ProtocolFamily.HARMAN_BLE_V4

# Mode -> key in the AA payload (1..3) and, offset by 0x17, the Protocol 4 tag.
_MODE_KEYS = {NoiseMode.ANC: 1, NoiseMode.AMBIENT_AWARE: 2, NoiseMode.TALKTHRU: 3}
_V4_MODE_TAG = 0x17
_V4_BATTERY_TAGS = (0x0D, 0x0E)  # left (or the only one), right
_V4_HOST_TYPE_TAG = 0x2F

# Speakers answer this with one AA 12 frame per setting: 00 | token | value.
_SPEAKER_INFO = bytes.fromhex("aa1100")
_SPEAKER_BATTERY_TOKEN = 0x44
_SPEAKER_FIRMWARE_TOKEN = 0x4D
_HARMAN_COMPANY_ID = 0x0057
# Product IDs that open Harman's advertisement; some speakers broadcast no name.
_SPEAKER_PIDS = {"go_4": b"\xe4\x20", "clip_5": b"\xf5\x20"}

# The speaker's own equalizer: five levels of +/-6 dB, or a preset sent as
# category + five filters (b0 b1 b2 -a1 -a2, Q29). Blocks captured from a Go 4 by
# an owner (JBLControl pull request 19, MIT). "Signature" is exactly flat.
_EQ_QUERY = bytes.fromhex("aa980000")
_EQ_CUSTOM = 0xC1
_EQ_CATEGORIES = {EQPreset.FLAT: 0x06, EQPreset.CHILL: 0x22, EQPreset.VOCAL: 0x03, EQPreset.ENERGETIC: 0x08}
_GO_4_EQ = {
    EQPreset.FLAT: bytes.fromhex(
        "0000002062ed6bc09f77951f9f12943f62886ae0"
        "0000002092576fc4ef3c141c6fa8903b12c3ebe3"
        "00000020b89b43c907b2aa184964bc36fa4d55e7"
        "00000020e9cc1ae419b4d20d1833e51be84b2df2"
        "000000203887d4f4f626280bc9782b0b0bd9d7f4"
    ),
    EQPreset.CHILL: bytes.fromhex(
        "50f4eb1ffba4fcc089c8181f0a12033f2cfafae0"
        "0000002092576fc4ef3c141c6fa8903b12c3ebe3"
        "85b9471f825118c8e156b8197faee7379befffe6"
        "3254ea18ff045ceb21594604d547eb1edb0588f8"
        "5b555509b6aaaa125b555509e6ffffffb0aaaafa"
    ),
    EQPreset.VOCAL: bytes.fromhex(
        "759ce31ff0dde2c06a683a1fcfc91c3fe0a2e1e0"
        "889a862192576fc467a28d1a6fa8903b12c3ebe3"
        "0d22fb24fed4a8d32211380e032b572cd2ccccec"
        "016f031d3d4c9ff2c9bef105c4b3600d37d20afd"
        "5b555509b6aaaa125b555509e6ffffffb0aaaafa"
    ),
    EQPreset.ENERGETIC: bytes.fromhex(
        "a975f41f967091c0b4fd7a1f66606e3f9f5d90e0"
        "09271f20001a70c0e852761f01e68f3f10866ae0"
        "b43a8321b89b43c9537727174964bc36fa4d55e7"
        "6bb1f528e56d93d9135d720d7b4ade18243926f7"
        "000000203887d4f4f626280bc9782b0b0bd9d7f4"
    ),
}

_SCAN_TIMEOUT = 12.0
_REPLY_TIMEOUT = 2.0


def _v4_frame(command: int, payload: bytes) -> bytes:
    return b"\x00\xdd" + struct.pack("<HBBH", command, 1, 0, len(payload)) + payload


def _v4_set(tag: int, value: int) -> bytes:
    return _v4_frame(0x0002, struct.pack("<HHB", tag, 1, value))


def status_queries(family: ProtocolFamily) -> list[bytes]:
    """Frames that make the headset report its battery and noise mode."""
    if family is V4:
        tags = (*_V4_BATTERY_TAGS, *(_V4_MODE_TAG + k for k in _MODE_KEYS.values()))
        # The headset may ignore queries until it is told the host type.
        return [_v4_set(_V4_HOST_TYPE_TAG, 1), _v4_frame(0x0001, struct.pack(f"<{len(tags)}H", *tags))]
    return [bytes.fromhex("aa250100"), bytes.fromhex("aa910111")]


def noise_command(family: ProtocolFamily, mode: NoiseMode) -> bytes:
    key = _MODE_KEYS.get(mode)
    if family is V4:
        return _v4_set(_V4_MODE_TAG + (key or 1), 0xFF if key else 0x7F)
    if key is None:
        return bytes.fromhex("aa910113")
    return bytes.fromhex("aa910710") + bytes(b for k in (1, 2, 3) for b in (k, int(k == key)))


def eq_command(bands: list[int]) -> bytes:
    """Set a speaker's custom curve, in dB per band."""
    return bytes.fromhex("aa97000ec1c10605") + bytes(b for i, db in enumerate(bands, 1) for b in (i, db & 0xFF))


def _parse_eq(body: bytes) -> Optional[tuple[int, list[int]]]:
    """(active category, custom levels), or None when the layout is not the one we can write."""
    if len(body) < 14:
        return None
    if not any(body[1:14]):  # no custom curve was ever stored
        return body[0], [0] * 5
    if body[1:4] != b"\xc1\x06\x05" or body[4:14:2] != b"\x01\x02\x03\x04\x05":
        return None
    return body[0], list(struct.unpack("5b", body[5:14:2]))


def _level(value: int) -> Optional[int]:
    value &= 0x7F  # the top bit is the charging flag
    return value if value <= 100 else None


def parse_report(data: bytes) -> dict:
    """Read {"mode", "battery", "firmware", "eq"} (whichever are present) from one notification."""
    out: dict = {}
    levels: list[int] = []
    active: dict[int, bool] = {}

    if data[:1] == b"\xaa":
        # Several frames can share a notification. A few other commands use a
        # 2-byte length; those just end the walk, which loses nothing we read.
        while len(data) >= 3 and data[0] == 0xAA and len(data) >= 3 + data[2]:
            if data[1] == 0x99:
                eq = _parse_eq(data[4:4 + int.from_bytes(data[2:4], "big")])
                if eq:
                    out["eq"] = eq
                break
            command, body, data = data[1], data[3:3 + data[2]], data[3 + data[2]:]
            if command == 0x91 and len(body) >= 7 and body[0] == 0x12:
                active = {body[i]: bool(body[i + 1]) for i in (1, 3, 5)}
            elif command == 0x25 and len(body) >= 5 and body[0] == 0x01:
                levels = [body[3], body[4]]
            elif command == 0x12 and len(body) == 3 and body[1] == _SPEAKER_BATTERY_TOKEN:
                levels = [body[2]]
            elif command == 0x12 and len(body) == 6 and body[1] == _SPEAKER_FIRMWARE_TOKEN and body[2:].isdigit():
                out["firmware"] = ".".join(body[2:].decode("ascii"))
    elif data[1:2] == b"\xdd" and len(data) >= 10:
        command, _count, _index, size = struct.unpack_from("<HBBH", data, 2)
        body = data[8:8 + size]
        if command in (0x0001, 0x0003) and len(body) == size and body[:2] == b"\x00\x00":
            pos = 2
            while pos + 4 <= size:
                tag, length = struct.unpack_from("<HH", body, pos)
                value, pos = body[pos + 4:pos + 4 + length], pos + 4 + length
                if len(value) != 1:
                    continue
                if tag in _V4_BATTERY_TAGS:
                    levels.append(value[0])
                elif tag - _V4_MODE_TAG in _MODE_KEYS.values():
                    active[tag - _V4_MODE_TAG] = bool(value[0] & 0x80)

    on = [mode for mode, key in _MODE_KEYS.items() if active.get(key)]
    if on:
        out["mode"] = on[0]
    elif len(active) == 3:
        out["mode"] = NoiseMode.OFF
    # An empty slot (over-ear models have one battery) reads 0 or unknown.
    known = [v for v in map(_level, levels) if v]
    if known:
        out["battery"] = min(known)
    return out


def _run_loop(loop: asyncio.AbstractEventLoop) -> None:
    try:
        loop.run_forever()
    finally:
        loop.close()


class HarmanBleDriver(BaseDeviceDriver):
    """Noise control and battery over the Harman GATT service.

    bleak is asyncio-only while the rest of TuneDeck is threaded, so each
    session runs its own event loop in a daemon thread.
    """

    def __init__(self, address: str, profile=None):
        super().__init__(address, profile)
        self.family: Optional[ProtocolFamily] = None  # the framing that answered
        self._mode: Optional[NoiseMode] = None
        self._battery: Optional[int] = None
        self._eq: Optional[tuple[int, list[int]]] = None  # speakers only, once one answered
        self._reports = 0
        self._events: deque[DriverEvent] = deque(maxlen=64)
        self._client = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._command_lock = threading.RLock()
        self._changed = threading.Condition()
        self._cancelled = threading.Event()
        self._pending = None  # the call _run() is waiting on
        self._open_done = threading.Event()
        self._borrowed = False  # the LE link was already up when we attached

    @property
    def _is_speaker(self) -> bool:
        return self.profile is not None and self.profile.category is DeviceCategory.SPEAKER

    @property
    def capabilities(self) -> DriverCapability:
        if self._is_speaker:
            return DriverCapability.NONE if self._eq is None else DriverCapability.EQ
        return DriverCapability.NOISE_ANC | DriverCapability.NOISE_AMBIENT | DriverCapability.NOISE_TALKTHRU

    @property
    def connected(self) -> bool:
        client = self._client
        return client is not None and self.family is not None and client.is_connected

    # ─── Session ─────────────────────────────────────────────────────────

    def connect(self) -> bool:
        with self._command_lock:
            if self.connected:
                return True
            self.disconnect()
            self.last_error = None
            if self._cancelled.is_set():
                self.last_error = "cancelled"
                return False
            try:
                import bleak  # noqa: F401
            except ImportError:
                self.last_error = "Bluetooth LE support is missing (install the 'bleak' package)"
                return False

            self._loop = asyncio.new_event_loop()
            threading.Thread(target=_run_loop, args=(self._loop,), name="harman-ble", daemon=True).start()
            # BlueZ keeps an LE link open after its client exits, and the headset
            # accepts only one: a leaked link would lock out the next run.
            atexit.register(self.disconnect)
            self._borrowed = False
            self._eq = None
            self._open_done.clear()
            try:
                self._run(self._open(self._broadcast_name()), timeout=45)
                if self._detect_family():
                    if self._is_speaker:
                        self._exchange_eq([], lambda: self._eq is not None)
                        self.last_error = None  # battery works without it
                    return True
                self.last_error = "its control service did not answer; close the JBL app on your phone and retry"
            except Exception as e:  # bleak surfaces backend-specific errors (D-Bus, WinRT)
                self.last_error = "cancelled" if self._cancelled.is_set() else str(e) or type(e).__name__
            error = self.last_error
            self.disconnect()
            self.last_error = error
            return False

    def cancel(self) -> None:
        """Make a connect() running in another thread give up; this driver is then spent."""
        self._cancelled.set()
        pending = self._pending
        if pending is not None:
            pending.cancel()

    def disconnect(self) -> None:
        with self._command_lock:
            atexit.unregister(self.disconnect)
            loop, client = self._loop, self._client
            self._loop = self._client = self.family = None
            if loop is None:
                return
            # An abandoned attempt drops its half-open link on this loop: let it finish.
            self._open_done.wait(5)
            try:
                if client is not None:
                    # On BlueZ, disconnecting the address that carries the audio would stop the
                    # music, and dropping a borrowed link would cut off the app that opened it.
                    # shortcut: a link left behind by a crashed run also counts as borrowed and
                    # stays up until the headset is switched off.
                    shared = self._borrowed or normalize_mac(client.address) == normalize_mac(self.address)
                    closing = client.stop_notify(NOTIFY_UUID) if shared else client.disconnect()
                    asyncio.run_coroutine_threadsafe(closing, loop).result(timeout=5)
            except Exception:
                pass  # already gone
            loop.call_soon_threadsafe(loop.stop)

    def _run(self, coro, timeout: float):
        future = self._pending = asyncio.run_coroutine_threadsafe(coro, self._loop)
        if self._cancelled.is_set():
            future.cancel()
        try:
            return future.result(timeout)
        except BaseException:
            future.cancel()
            raise

    def _broadcast_name(self) -> str:
        try:
            for dev in find_jbl_devices():
                if normalize_mac(dev.get("address", "")) == normalize_mac(self.address) and dev.get("name"):
                    return dev["name"]
        except Exception:
            pass
        return self.profile.display_name if self.profile else ""

    async def _open(self, name: str) -> None:
        try:
            await self._open_client(name)
        finally:
            self._open_done.set()

    async def _open_client(self, name: str) -> None:
        from bleak import BleakClient

        device = await self._find(name)
        if device is None:
            raise ConnectionError(
                f"{name or 'the headset'} was not found over Bluetooth LE; "
                "close the JBL app on your phone and retry"
            )
        client = BleakClient(device, timeout=15)
        await client.connect()
        self._client = client
        if client.services.get_service(SERVICE_UUID) is None:
            raise ConnectionError("it has no Harman control service")
        await client.start_notify(NOTIFY_UUID, self._on_notify)

    async def _find(self, name: str):
        """Find the headset's LE side, which uses its own, rotating address.

        shortcut: matched by name, so two identical headsets in range are
        ambiguous; compare the address in the device info report if that matters.
        """
        from bleak import BleakAdapter, BleakScanner

        def matches(other: Optional[str]) -> bool:
            return is_same_headset(name, other or "")

        pid = _SPEAKER_PIDS.get(self.profile.model_id) if self.profile else None

        def advertised(device, adv) -> bool:
            if matches(adv.local_name or device.name):
                return True
            return pid is not None and adv.manufacturer_data.get(_HARMAN_COMPANY_ID, b"")[:2] == pid

        try:  # a device that is already connected no longer advertises
            adapter = await BleakAdapter.get()
            for device in await adapter.get_connected_devices([SERVICE_UUID]):
                if matches(device.name):
                    self._borrowed = True
                    return device
        except Exception:
            pass  # optional: the scan below reports real adapter problems
        return await BleakScanner.find_device_by_filter(advertised, timeout=_SCAN_TIMEOUT)

    def _detect_family(self) -> bool:
        hinted = self.profile.protocol_family if self.profile else AA
        # Speakers only get the read-only query seen on one, never the headset frames.
        families = (AA,) if self._is_speaker else (V4, AA) if hinted is V4 else (AA, V4)
        for family in families:
            before = self._reports
            for frame in [_SPEAKER_INFO] if self._is_speaker else status_queries(family):
                self._write(frame)
            with self._changed:
                if self._changed.wait_for(lambda: self._reports > before, _REPLY_TIMEOUT):
                    self.family = family
                    return True
        return False

    def _write(self, frame: bytes) -> None:
        self._run(self._client.write_gatt_char(WRITE_UUID, frame, response=True), timeout=5)

    def _on_notify(self, _characteristic, data: bytearray) -> None:
        report = parse_report(bytes(data))
        if not report:
            return
        with self._changed:
            self._reports += 1
            if "mode" in report:
                self._mode = report["mode"]
                self._events.append(DriverEvent("noise_mode", {"mode": self._mode}))
            if "battery" in report:
                self._battery = report["battery"]
                self._events.append(DriverEvent("battery", {"level": self._battery}))
            if "firmware" in report:
                self._events.append(DriverEvent("firmware", {"version": report["firmware"]}))
            self._eq = report.get("eq", self._eq)
            self._changed.notify_all()

    # ─── Commands ────────────────────────────────────────────────────────

    def set_noise_mode(self, mode: NoiseMode) -> bool:
        """Set the mode; True only once the headset reports being in it."""
        with self._command_lock:
            self.last_error = None
            if not self.connected:
                self.last_error = "Device is not connected."
                return False
            before = self._reports
            try:
                self._write(noise_command(self.family, mode))
            except Exception as e:
                self.last_error = f"Send error: {e or type(e).__name__}"
                return False
            with self._changed:
                if self._changed.wait_for(lambda: self._reports > before and self._mode == mode, _REPLY_TIMEOUT):
                    return True
            self.last_error = f"The headset did not confirm {MODE_NAMES.get(mode, mode)}."
            return False

    def query_noise_mode(self) -> Optional[NoiseMode]:
        """Last mode the headset reported; it announces every change itself."""
        return self._mode if self.connected else None

    def get_battery(self) -> Optional[int]:
        """Last level the headset reported (the lower bud on earbuds)."""
        if self._is_speaker:
            # Speakers only answer when asked; the reply is picked up as an event.
            with self._command_lock:
                try:
                    if self.connected:
                        self._write(_SPEAKER_INFO)
                except Exception:
                    pass  # keep the last level; a lost link shows in `connected`
        return self._battery if self.connected else None

    def poll_events(self) -> list[DriverEvent]:
        with self._changed:
            events = list(self._events)
            self._events.clear()
        return events

    def _exchange_eq(self, frames: list[bytes], done) -> bool:
        """Send `frames`, read the speaker's equalizer back and wait until `done()`."""
        try:
            for frame in [*frames, _EQ_QUERY]:
                self._write(frame)
        except Exception as e:
            self.last_error = f"Send error: {e or type(e).__name__}"
            return False
        with self._changed:
            if self._changed.wait_for(done, _REPLY_TIMEOUT):
                return True
        self.last_error = "The speaker did not confirm the equalizer change."
        return False

    def _set_eq(self, frame: Optional[bytes], done) -> bool:
        with self._command_lock:
            self.last_error = None
            if frame is None or DriverCapability.EQ not in self.capabilities:
                self.last_error = EQ_UNAVAILABLE
                return False
            if not self.connected:
                self.last_error = "Device is not connected."
                return False
            return self._exchange_eq([frame], done)

    @property
    def eq(self) -> Optional[tuple[EQPreset, list[int]]]:
        """The speaker's active preset and its custom levels."""
        if self._eq is None:
            return None
        active, levels = self._eq
        return next((p for p, c in _EQ_CATEGORIES.items() if c == active), EQPreset.CUSTOM), levels

    def set_eq_preset(self, preset: EQPreset) -> bool:
        """Select a preset built into the speaker; True only once it reports it active."""
        category = _EQ_CATEGORIES.get(preset)
        block = _GO_4_EQ.get(preset) if self.profile and self.profile.model_id == "go_4" else None
        frame = block and b"\xaa\x97\x00\x65" + bytes([category]) + block
        return self._set_eq(frame, lambda: self._eq[0] == category)

    def set_eq_bands(self, bands: list[int]) -> bool:
        """Set the custom curve; True only once the speaker reads back the same one."""
        return self._set_eq(eq_command(bands), lambda: self._eq == (_EQ_CUSTOM, list(bands)))

    def power_off(self) -> bool:
        self.last_error = "Remote power-off is not implemented for headsets controlled over Bluetooth LE."
        return False


def is_same_headset(paired: str, advertised: str) -> bool:
    """Whether an LE name belongs to the paired headset ("LE-JBL Tune 255NC" does)."""
    def key(name: str) -> str:
        name = re.sub(r"^le[-_ ]|[-_ ]le$", "", name.strip().lower())
        return re.sub(r"[^a-z0-9]", "", name)

    if not key(paired) or not key(advertised):
        return False
    profile = match_device_profile(advertised)
    return key(paired) == key(advertised) or (
        profile in SUPPORTED_MODELS and profile is match_device_profile(paired)
    )
