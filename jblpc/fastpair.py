"""
Google Fast Pair message stream: read-only status for devices that expose it.

Many current JBL models push battery (left/right/case), firmware version and
sometimes the noise mode over this stream as soon as it is opened. It is a
public specification:
https://developers.google.com/nearby/fast-pair/specifications/extensions/messagestream

Read-only on purpose: the specification requires "Set ANC state" to be signed
with an account key that only the phone paired through Fast Pair holds, so
noise control still has to go through the headset's own protocol.

Message: group (1B), code (1B), data length (2B, big endian), data.
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import Optional

from .protocol import NoiseMode

FAST_PAIR_UUID = "df21fe2c-2515-4fdb-8886-f12c4d67927c"

_GROUP_DEVICE_INFO = 0x03
_GROUP_HEARABLE = 0x08
_INFO_MODEL_ID = 0x01
_INFO_BLE_ADDRESS = 0x02
_INFO_BATTERY = 0x03
_INFO_FIRMWARE = 0x09
_INFO_SESSION_NONCE = 0x0A
_INFO_FINDER_ID = 0x0B
_ANC_GET = 0x11
_ANC_NOTIFY = 0x13

_MAX_DATA = 1024

# "Current state" flag of the ANC control data -> TuneDeck's modes.
_ANC_STATES = {
    0x80: NoiseMode.AMBIENT_AWARE,  # transparent
    0x40: NoiseMode.ANC,            # adaptive
    0x20: NoiseMode.OFF,
    0x08: NoiseMode.ANC,
}

Message = tuple[int, int, bytes]


def build_message(group: int, code: int, data: bytes = b"") -> bytes:
    return struct.pack(">BBH", group, code, len(data)) + data


def parse_messages(buf: bytes) -> tuple[list[Message], bytes]:
    """Split a buffer into complete messages and the unparsed remainder.

    The stream has no sync marker, so an impossible length means the data is
    not Fast Pair (or framing was lost): the rest is dropped.
    """
    messages: list[Message] = []
    while len(buf) >= 4:
        group, code, length = struct.unpack_from(">BBH", buf)
        if length > _MAX_DATA:
            return messages, b""
        if len(buf) < 4 + length:
            break
        messages.append((group, code, buf[4:4 + length]))
        buf = buf[4 + length:]
    return messages, buf


def is_fast_pair_greeting(data: bytes) -> bool:
    """True if `data` opens like a message stream (model ID or battery announcement)."""
    messages, _ = parse_messages(data)
    return any(
        group == _GROUP_DEVICE_INFO and code in (_INFO_MODEL_ID, _INFO_BATTERY) and len(body) == 3
        for group, code, body in messages
    )


def redact_greeting(data: bytes) -> bytes:
    """Zero the fields that identify one physical device, for shareable reports."""
    messages, rest = parse_messages(data)
    private = {_INFO_BLE_ADDRESS, _INFO_SESSION_NONCE, _INFO_FINDER_ID}
    return b"".join(
        build_message(g, c, bytes(len(body)) if g == _GROUP_DEVICE_INFO and c in private else body)
        for g, c, body in messages
    ) + bytes(len(rest))


@dataclass
class FastPairStatus:
    """Latest values announced by the device; -1 / None mean not reported."""
    battery_left: int = -1
    battery_right: int = -1
    battery_case: int = -1
    firmware: str = ""
    noise_mode: Optional[NoiseMode] = None

    @property
    def battery_level(self) -> int:
        """Lowest known bud level."""
        known = [b for b in (self.battery_left, self.battery_right) if b >= 0]
        return min(known) if known else -1

    def apply(self, message: Message) -> bool:
        """Update from one message; returns True if a known field was read."""
        group, code, data = message
        if group == _GROUP_DEVICE_INFO and code == _INFO_BATTERY and len(data) == 3:
            self.battery_left, self.battery_right, self.battery_case = (_battery(b) for b in data)
            return True
        if group == _GROUP_DEVICE_INFO and code == _INFO_FIRMWARE and data:
            self.firmware = data.decode("utf-8", errors="replace").strip("\x00 ")
            return True
        if group == _GROUP_HEARABLE and code == _ANC_NOTIFY and len(data) >= 4:
            self.noise_mode = _ANC_STATES.get(data[3])
            return self.noise_mode is not None
        return False


def _battery(value: int) -> int:
    level = value & 0x7F  # the top bit is the charging flag; 0x7F means unknown
    return level if level <= 100 else -1


class FastPairLink:
    """An open message stream."""

    def __init__(self, address: str, channel: int):
        self.address = address
        self.channel = channel
        self.status = FastPairStatus()
        self.last_error: Optional[str] = None
        self._sock: Optional[socket.socket] = None
        self._buffer = b""
        self._lock = threading.RLock()

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, timeout: float = 5.0) -> bool:
        """Open the stream; succeeds only if the device announces something we understand."""
        with self._lock:
            if self._sock is not None:
                return True
            sock = None
            try:
                sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                sock.settimeout(timeout)
                sock.connect((self.address, self.channel))
                sock.sendall(build_message(_GROUP_HEARABLE, _ANC_GET))
            except OSError as e:
                self.last_error = str(e)
                if sock is not None:
                    sock.close()
                return False
            self._sock, self._buffer = sock, b""
            if not self.poll(timeout=1.5):
                self.last_error = self.last_error or "the device sent no status"
                self.disconnect()
                return False
            return self.connected

    def disconnect(self) -> None:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
            self._sock = None
            self._buffer = b""

    def poll(self, timeout: float = 0.05) -> bool:
        """Read pending announcements for up to `timeout`; True if any value was read."""
        with self._lock:
            updated = False
            deadline = time.monotonic() + timeout
            while self._sock is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._sock.settimeout(remaining)
                try:
                    chunk = self._sock.recv(4096)
                except (socket.timeout, TimeoutError):
                    break
                except OSError as e:
                    self.last_error = str(e)
                    self.disconnect()
                    break
                if not chunk:
                    self.last_error = "The device closed the connection."
                    self.disconnect()
                    break
                messages, self._buffer = parse_messages(self._buffer + chunk)
                for message in messages:
                    updated = self.status.apply(message) or updated
            return updated
