"""
OnePlus / OPPO / realme earbuds: battery and wear state per bud, and the noise mode.

They answer the HeyMelody app's protocol on an RFCOMM service. The noise mode
is the only setting this module can change, and only on models whose mode
values are known. Layout and mode bits from public projects:
https://github.com/Vikas1712/BudsControl (MIT) and Gadgetbridge.

Frame: AA, length of the rest (LEB128), 00 00, command (2B), sequence (1B),
payload length (2B), payload; little endian. A reply is the command | 0x8000.
"""

from __future__ import annotations

import struct

from .fastpair import FastPairLink, FastPairStatus
from .protocol import NoiseMode

OPPO_UUID = "0000079a-d102-11e1-9b23-00025b00a5a5"

_GET_PRODUCT = 0x0103
_GET_BATTERY = 0x0106
_GET_WEAR = 0x0109
_GET_NOISE = 0x010C
_PUSH = 0x0204
_SET_NOISE = 0x0404
_REPLY = 0x8000
_MAX_FRAME = 4096

# The same bit means different modes on different models, so an unlisted one shows no mode.
# shortcut: one model listed; add others from BudsControl's DeviceCatalog.swift when someone has them.
_NOISE_BITS = {
    "065014": {1: NoiseMode.ANC, 2: NoiseMode.OFF, 4: NoiseMode.AMBIENT_AWARE},  # OnePlus Nord Buds 3
}

Frame = tuple[int, bytes]


def build_query(command: int, payload: bytes = b"") -> bytes:
    return struct.pack("<BBHHBH", 0xAA, 7 + len(payload), 0, command, 1, len(payload)) + payload


STATUS_QUERIES = build_query(_GET_BATTERY) + build_query(_GET_WEAR) + build_query(_GET_NOISE, b"\x01\x01")


def parse_frames(buf: bytes) -> tuple[list[Frame], bytes]:
    """Split a buffer into (command, payload) frames and the unparsed remainder."""
    frames: list[Frame] = []
    while (start := buf.find(0xAA)) >= 0:
        buf = buf[start:]
        length, pos = 0, 1
        while pos < len(buf) and pos <= 3:
            length |= (buf[pos] & 0x7F) << 7 * (pos - 1)
            pos += 1
            if not buf[pos - 1] & 0x80:
                break
        else:
            if pos <= 3:
                return frames, buf  # the length itself is still incomplete
            length = 0
        if not 7 <= length <= _MAX_FRAME:
            buf = buf[1:]  # not a frame start
            continue
        end = pos + length
        if len(buf) < end:
            return frames, buf
        command, _seq, size = struct.unpack_from("<HBH", buf, pos + 2)
        frames.append((command, buf[pos + 7:end][:size]))
        buf = buf[end:]
    return frames, b""


def _wear(value: int) -> str:
    return "case" if not value & 1 else "ear" if value & 2 else "out"


class OppoStatus(FastPairStatus):
    _product = ""
    _noise_bit = 0

    @property
    def noise_bits(self) -> dict[int, NoiseMode]:
        return _NOISE_BITS.get(self._product, {})

    def apply(self, message: Frame) -> bool:
        command, data = message
        if command == _GET_PRODUCT | _REPLY and len(data) == 4 and data[0] == 0:
            self._product = data[:0:-1].hex()
        elif command in (_GET_NOISE | _REPLY, _PUSH) and len(data) >= 4 and (
            data[:3] == (b"\x03\x01\x01" if command == _PUSH else b"\x00\x01\x01")
        ):
            self._noise_bit = int.from_bytes(data[3:5], "little")
        elif command in (_GET_BATTERY | _REPLY, _PUSH) and len(data) >= 4 and data[0] == (command == _PUSH):
            levels = dict(zip(data[2::2], data[3::2]))
            self._set_trio(*(levels.get(part) or 0xFF for part in (1, 2, 3)))  # an absent part reads 0
        elif command in (_GET_WEAR | _REPLY, _PUSH) and len(data) >= 4 and data[0] == 2 * (command == _PUSH):
            states = dict(zip(data[2::2], data[3::2]))
            self.wear_left, self.wear_right = (_wear(states[p]) if p in states else "" for p in (1, 2))
        else:
            return False
        self.noise_mode = self.noise_bits.get(self._noise_bit)
        return True


class OppoLink(FastPairLink):
    """An open HeyMelody service, asked for its status on every poll."""

    HELLO = build_query(_GET_PRODUCT)
    STATUS = OppoStatus
    parse = staticmethod(parse_frames)

    def poll(self, timeout: float = 0.05) -> bool:
        with self._lock:
            if self._sock is not None:
                try:
                    self._sock.sendall(STATUS_QUERIES)
                except OSError as e:
                    self.last_error = str(e)
                    self.disconnect()
            return super().poll(timeout)

    @property
    def noise_modes(self) -> tuple[NoiseMode, ...]:
        return tuple(self.status.noise_bits.values())

    def set_noise_mode(self, mode: NoiseMode) -> bool:
        """Select a mode; True once the buds report it."""
        bit = next((b for b, m in self.status.noise_bits.items() if m is mode), None)
        with self._lock:
            if bit is None or self._sock is None:
                self.last_error = "The earbuds' control link is not open."
                return False
            self.last_error = None
            try:
                self._sock.sendall(build_query(_SET_NOISE, bytes((1, 1, bit))))
            except OSError as e:
                self.last_error = str(e)
                self.disconnect()
                return False
            for _ in range(5):
                self.poll(timeout=0.3)
                if self.status.noise_mode is mode:
                    return True
            self.last_error = self.last_error or "The earbuds did not change mode."
            return False
