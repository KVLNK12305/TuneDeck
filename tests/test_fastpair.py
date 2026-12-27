"""
Fast Pair message stream decoding.

The greeting mirrors the shape of a real Tune 255NC capture from a Windows
tester (issue #2); every field that identifies the unit is made up.
"""

import socket
from unittest.mock import patch

import pytest

from jblpc.fastpair import (
    FastPairLink,
    FastPairStatus,
    build_message,
    is_fast_pair_greeting,
    parse_messages,
    redact_greeting,
)
from jblpc.protocol import OP_NOISE_GET, OP_NOISE_GET_PAYLOAD, NoiseMode, build_request

ADDR = "AA:BB:CC:00:25:5C"

GREETING = (
    build_message(3, 1, bytes.fromhex("10acec"))
    + build_message(3, 2, bytes.fromhex("c0ffee001122"))
    + build_message(3, 3, bytes([100, 99, 74]))
    + build_message(3, 9, b"0.1.4.0")
    + build_message(3, 0x0B, bytes(range(24)))
    + build_message(3, 0x0A, b"nonce-08")
    + build_message(7, 0x10, bytes.fromhex("0102e000"))
)


class StreamSocket:
    """A Fast Pair endpoint: greets, then stays quiet."""

    def __init__(self, data=GREETING):
        self.pending, self.sent = [data], []

    def settimeout(self, _t): pass
    def connect(self, _a): pass
    def close(self): pass
    def sendall(self, data): self.sent.append(data)

    def recv(self, _n):
        if self.pending:
            return self.pending.pop(0)
        raise socket.timeout


# ─── Fast Pair codec ─────────────────────────────────────────────────────────

def status_of(data: bytes) -> FastPairStatus:
    status = FastPairStatus()
    for m in parse_messages(data)[0]:
        status.apply(m)
    return status


def test_greeting_decodes_battery_and_firmware():
    s = status_of(GREETING)
    assert (s.battery_left, s.battery_right, s.battery_case) == (100, 99, 74)
    assert s.battery_level == 99
    assert s.firmware == "0.1.4.0"
    assert s.noise_mode is None


def test_battery_charging_flag_and_unknown_level():
    # Specification example: 0x57 = 87 %, 0x41 = 65 %, 0x7F = unknown.
    s = status_of(bytes.fromhex("0303000357417f"))
    assert (s.battery_left, s.battery_right, s.battery_case) == (87, 65, -1)
    assert status_of(build_message(3, 3, bytes([0x80 | 50, 0xFF, 0x7F]))).battery_level == 50


def test_over_ear_models_report_a_single_level():
    message = build_message(3, 3, bytes([60]))
    assert is_fast_pair_greeting(message)
    s = status_of(message)
    assert (s.battery_level, s.battery_left, s.battery_case) == (60, -1, -1)


@pytest.mark.parametrize("flag,mode", [(0x80, NoiseMode.AMBIENT_AWARE), (0x20, NoiseMode.OFF), (0x08, NoiseMode.ANC)])
def test_noise_state_notification(flag, mode):
    assert status_of(build_message(8, 0x13, bytes([2, 0xA8, 0xA8, flag]))).noise_mode is mode


def test_race_frames_are_not_mistaken_for_fast_pair():
    assert is_fast_pair_greeting(GREETING)
    assert not is_fast_pair_greeting(build_request(OP_NOISE_GET, OP_NOISE_GET_PAYLOAD))
    assert not is_fast_pair_greeting(b"\r\nOK\r\n")


def test_silent_stream_is_not_reported_as_connected():
    with patch("jblpc.fastpair.socket.socket", return_value=StreamSocket(b"\r\nOK\r\n")):
        link = FastPairLink(ADDR, 6)
        assert link.connect() is False
        assert link.connected is False


def test_redaction_keeps_the_layout():
    clean = redact_greeting(GREETING)
    assert len(clean) == len(GREETING)
    assert b"nonce-08" not in clean
    assert status_of(clean) == status_of(GREETING)
