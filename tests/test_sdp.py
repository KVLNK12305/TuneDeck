"""Service discovery: SDP record parsing and the L2CAP query."""

import struct
import uuid
from unittest.mock import patch

import pytest

from jblpc import sdp
from jblpc.protocol import AIROHA_RACE_UUID

ADDR = "AA:BB:CC:00:25:5C"
HFP_UUID = "0000111e-0000-1000-8000-00805f9b34fb"
FAST_PAIR_UUID = "df21fe2c-2515-4fdb-8886-f12c4d67927c"


# ─── SDP codec ───────────────────────────────────────────────────────────────

def _seq(*items: bytes) -> bytes:
    body = b"".join(items)
    return bytes([0x35, len(body)]) + body if len(body) < 256 else b"\x36" + struct.pack(">H", len(body)) + body


def _u16(v):
    return b"\x09" + struct.pack(">H", v)


def _uuid128(u):
    return b"\x1c" + uuid.UUID(u).bytes


def record(service_uuid: str, channel: int, name: str = "") -> bytes:
    protocols = _seq(_seq(b"\x19\x01\x00"), _seq(b"\x19\x00\x03", b"\x08" + bytes([channel])))
    attrs = [_u16(1), _seq(_uuid128(service_uuid)), _u16(4), protocols]
    if name:
        attrs += [_u16(0x100), bytes([0x25, len(name)]) + name.encode()]
    return _seq(*attrs)


def test_record_parsing_yields_uuid_name_and_channel():
    assert sdp.parse_record(record(AIROHA_RACE_UUID, 13, "SPP")) == {
        "name": "SPP", "uuids": [AIROHA_RACE_UUID], "channel": 13,
    }


@pytest.mark.parametrize("blob", [b"", b"\x35", b"\x35\xff\x00", b"\x36\x00", b"\x08\x01", b"\x35\x02\x1d\x00", b"\x35\x00" * 9])
def test_malformed_records_are_ignored(blob):
    assert sdp.parse_record(blob) is None
    assert sdp.parse_record_list(blob) == []


def test_every_truncation_of_a_valid_record_is_safe():
    blob = record(AIROHA_RACE_UUID, 13, "SPP")
    for i in range(len(blob)):
        assert sdp.parse_record(blob[:i]) is None


class _SdpServer:
    """Answers ServiceSearchAttribute requests, splitting the reply into chunks."""

    def __init__(self, body, chunk):
        self.chunks = [body[i:i + chunk] for i in range(0, len(body), chunk)]
        self.index = 0

    def sendall(self, pdu):
        kind, self.tid, plen = struct.unpack_from(">BHH", pdu)
        assert kind == 6 and plen == len(pdu) - 5
        assert pdu.endswith(b"\x01" + bytes([self.index]) if self.index else b"\x00")

    def recv(self, _n):
        part = self.chunks[self.index]
        self.index += 1
        cont = b"\x01" + bytes([self.index]) if self.index < len(self.chunks) else b"\x00"
        params = struct.pack(">H", len(part)) + part + cont
        return struct.pack(">BHH", 7, self.tid, len(params)) + params


@pytest.mark.parametrize("chunk", [20, 10_000])
def test_query_reassembles_continued_responses(chunk):
    body = _seq(record(HFP_UUID, 2), record(FAST_PAIR_UUID, 6), record(AIROHA_RACE_UUID, 13))
    services = sdp.parse_record_list(sdp._query(_SdpServer(body, chunk)))
    assert [s["channel"] for s in services] == [2, 6, 13]
    assert sdp.channel_for_uuid(services, FAST_PAIR_UUID) == 6
    assert sdp.vendor_channels(services, exclude=(FAST_PAIR_UUID,)) == [13]


def test_browse_reports_unknown_instead_of_raising():
    with patch.object(sdp, "_browse_l2cap", side_effect=OSError("host is down")), patch.object(sdp.sys, "platform", "linux"):
        assert sdp.browse_rfcomm_services(ADDR) == []
    assert sdp.browse_rfcomm_services("not-a-mac") == []
