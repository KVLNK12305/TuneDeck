"""
Bluetooth service discovery (SDP): ask a device which RFCOMM channel each
of its services is on, instead of guessing channels.

Works without external tools or root:
- Linux: an SDP request over a plain L2CAP socket (PSM 1), so it does not
  depend on the distro, the desktop, or the deprecated `sdptool`.
- Windows: the Winsock Bluetooth namespace (WSALookupService*), which returns
  the same raw SDP records.

Record layout is from the Bluetooth Core Specification, Vol 3 Part B.
"""

from __future__ import annotations

import socket
import struct
import sys
import uuid
from typing import Any, Optional

SDP_PSM = 0x0001
_PDU_SEARCH_ATTR_REQ = 0x06
_PDU_SEARCH_ATTR_RSP = 0x07
_MAX_CONTINUATIONS = 64

_ATTR_SERVICE_CLASSES = 0x0001
_ATTR_PROTOCOLS = 0x0004
_ATTR_NAME = 0x0100  # Service name in the primary language

_BASE_UUID_TAIL = "-0000-1000-8000-00805f9b34fb"
RFCOMM_UUID = "00000003" + _BASE_UUID_TAIL

# Telephony services: never useful to probe, and the OS usually holds them open.
_TELEPHONY_UUIDS = {f"0000{short}{_BASE_UUID_TAIL}" for short in ("1108", "1112", "111e", "111f", "1131")}


# ─── Data elements ───────────────────────────────────────────────────────────

def _parse_element(buf: bytes, pos: int) -> tuple[Any, int]:
    """Decode one SDP data element. Raises ValueError on malformed input."""
    if pos >= len(buf):
        raise ValueError("truncated SDP element")
    kind, size_idx = buf[pos] >> 3, buf[pos] & 0x07
    pos += 1
    if kind == 0:
        return None, pos
    if size_idx <= 4:
        size = 1 << size_idx
    else:
        width = 1 << (size_idx - 5)
        if pos + width > len(buf):
            raise ValueError("truncated SDP length")
        size = int.from_bytes(buf[pos:pos + width], "big")
        pos += width
    end = pos + size
    if end > len(buf):
        raise ValueError("truncated SDP value")
    raw = buf[pos:end]

    if kind == 1:
        return int.from_bytes(raw, "big"), end
    if kind == 2:
        return int.from_bytes(raw, "big", signed=True), end
    if kind == 3:
        if size in (2, 4):
            return f"{int.from_bytes(raw, 'big'):08x}{_BASE_UUID_TAIL}", end
        if size == 16:
            return str(uuid.UUID(bytes=raw)), end
        raise ValueError("bad SDP UUID size")
    if kind == 5:
        return bool(raw[0]), end
    if kind in (6, 7):
        items = []
        while pos < end:
            item, pos = _parse_element(buf[:end], pos)
            items.append(item)
        return items, end
    return raw, end  # text, URL and anything newer stay as bytes


def _record_to_service(attrs: list) -> Optional[dict]:
    """Turn a decoded [id, value, id, value, ...] record into a service dict."""
    table = {attrs[i]: attrs[i + 1] for i in range(0, len(attrs) - 1, 2) if isinstance(attrs[i], int)}

    channel = None
    protocols = table.get(_ATTR_PROTOCOLS)
    for proto in protocols if isinstance(protocols, list) else []:
        if isinstance(proto, list) and len(proto) >= 2 and proto[0] == RFCOMM_UUID and isinstance(proto[1], int):
            channel = proto[1]
    if channel is None or not 1 <= channel <= 30:
        return None

    classes = table.get(_ATTR_SERVICE_CLASSES)
    name = table.get(_ATTR_NAME)
    return {
        "name": name.decode("utf-8", errors="replace").rstrip("\x00") if isinstance(name, bytes) else "",
        "uuids": [u for u in classes if isinstance(u, str)] if isinstance(classes, list) else [],
        "channel": channel,
    }


def parse_record(blob: bytes) -> Optional[dict]:
    """Parse one SDP record into {name, uuids, channel}; None if it is not an RFCOMM service."""
    try:
        attrs, _ = _parse_element(blob, 0)
    except (ValueError, RecursionError):
        return None
    return _record_to_service(attrs) if isinstance(attrs, list) else None


def parse_record_list(blob: bytes) -> list[dict]:
    """Parse the attribute-list sequence of a ServiceSearchAttribute response."""
    try:
        records, _ = _parse_element(blob, 0)
    except (ValueError, RecursionError):
        return []
    if not isinstance(records, list):
        return []
    services = [_record_to_service(r) for r in records if isinstance(r, list)]
    return [s for s in services if s]


# ─── Linux: SDP over L2CAP ───────────────────────────────────────────────────

def _build_request(tid: int, continuation: bytes) -> bytes:
    pattern = bytes.fromhex("3503190003")        # sequence { UUID16 RFCOMM }
    attributes = bytes.fromhex("35050a0000ffff")  # sequence { all attributes }
    params = pattern + struct.pack(">H", 0xFFFF) + attributes + bytes([len(continuation)]) + continuation
    return struct.pack(">BHH", _PDU_SEARCH_ATTR_REQ, tid, len(params)) + params


def _query(sock) -> bytes:
    """Run a ServiceSearchAttribute transaction, following continuation states."""
    body, continuation = b"", b""
    for tid in range(1, _MAX_CONTINUATIONS + 1):
        sock.sendall(_build_request(tid, continuation))
        pdu = sock.recv(65535)
        if len(pdu) < 7:
            raise ValueError("short SDP response")
        kind, rx_tid, _plen = struct.unpack_from(">BHH", pdu)
        if kind != _PDU_SEARCH_ATTR_RSP or rx_tid != tid:
            raise ValueError("unexpected SDP response")
        count = struct.unpack_from(">H", pdu, 5)[0]
        end = 7 + count
        if len(pdu) <= end:
            raise ValueError("truncated SDP response")
        body += pdu[7:end]
        continuation = pdu[end + 1:end + 1 + pdu[end]]
        if not continuation:
            return body
    raise ValueError("SDP response never finished")


def _browse_l2cap(address: str, timeout: float) -> list[dict]:
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP) as sock:
        sock.settimeout(timeout)
        sock.connect((address, SDP_PSM))
        return parse_record_list(_query(sock))


# ─── Windows: Winsock Bluetooth namespace ────────────────────────────────────

def _browse_winsock(address: str) -> list[dict]:
    import ctypes
    from ctypes import wintypes

    NS_BTH = 16
    LUP_FLUSHCACHE, LUP_RETURN_BLOB = 0x1000, 0x0200

    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]

    class BLOB(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("pBlobData", ctypes.POINTER(ctypes.c_ubyte))]

    class WSAQUERYSETW(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("lpszServiceInstanceName", wintypes.LPWSTR),
            ("lpServiceClassId", ctypes.POINTER(GUID)),
            ("lpVersion", ctypes.c_void_p),
            ("lpszComment", wintypes.LPWSTR),
            ("dwNameSpace", wintypes.DWORD),
            ("lpNSProviderId", ctypes.c_void_p),
            ("lpszContext", wintypes.LPWSTR),
            ("dwNumberOfProtocols", wintypes.DWORD),
            ("lpafpProtocols", ctypes.c_void_p),
            ("lpszQueryString", wintypes.LPWSTR),
            ("dwNumberOfCsAddrs", wintypes.DWORD),
            ("lpcsaBuffer", ctypes.c_void_p),
            ("dwOutputFlags", wintypes.DWORD),
            ("lpBlob", ctypes.POINTER(BLOB)),
        ]

    # Importing `socket` has already run WSAStartup for this process.
    ws2 = ctypes.WinDLL("ws2_32.dll", use_last_error=True)
    ws2.WSALookupServiceBeginW.argtypes = [ctypes.POINTER(WSAQUERYSETW), wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    ws2.WSALookupServiceBeginW.restype = ctypes.c_int
    ws2.WSALookupServiceNextW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    ws2.WSALookupServiceNextW.restype = ctypes.c_int
    ws2.WSALookupServiceEnd.argtypes = [wintypes.HANDLE]
    ws2.WSALookupServiceEnd.restype = ctypes.c_int

    rfcomm = uuid.UUID(RFCOMM_UUID)
    guid = GUID(rfcomm.time_low, rfcomm.time_mid, rfcomm.time_hi_version, (ctypes.c_ubyte * 8)(*rfcomm.bytes[8:]))
    query = WSAQUERYSETW()
    query.dwSize = ctypes.sizeof(WSAQUERYSETW)
    query.lpServiceClassId = ctypes.pointer(guid)
    query.dwNameSpace = NS_BTH
    query.lpszContext = f"({address})"

    handle = wintypes.HANDLE()
    if ws2.WSALookupServiceBeginW(ctypes.byref(query), LUP_FLUSHCACHE, ctypes.byref(handle)) != 0:
        raise OSError(ctypes.get_last_error(), "Bluetooth service lookup failed")

    services = []
    buf = ctypes.create_string_buffer(16384)
    try:
        for _ in range(64):
            size = wintypes.DWORD(ctypes.sizeof(buf))
            if ws2.WSALookupServiceNextW(handle, LUP_RETURN_BLOB, ctypes.byref(size), buf) != 0:
                break  # WSA_E_NO_MORE, or nothing more we can read
            result = ctypes.cast(buf, ctypes.POINTER(WSAQUERYSETW)).contents
            if result.lpBlob:
                blob = result.lpBlob.contents
                service = parse_record(ctypes.string_at(blob.pBlobData, blob.cbSize))
                if service:
                    services.append(service)
    finally:
        ws2.WSALookupServiceEnd(handle)
    return services


# ─── Public API ──────────────────────────────────────────────────────────────

def browse_rfcomm_services(address: str, timeout: float = 5.0) -> list[dict]:
    """List the device's RFCOMM services as [{name, uuids, channel}].

    Returns [] when the directory cannot be read (device away, unsupported
    platform); callers treat that as "unknown", not "no services".
    """
    # This module is imported by protocol, so import the validator lazily.
    from .protocol import is_valid_mac, normalize_mac

    if not is_valid_mac(address):
        return []
    address = normalize_mac(address)
    try:
        if sys.platform == "win32":
            return _browse_winsock(address)
        if sys.platform.startswith("linux") and hasattr(socket, "BTPROTO_L2CAP"):
            return _browse_l2cap(address, timeout)
    except (OSError, ValueError, AttributeError):
        pass
    return []


def channel_for_uuid(services: list[dict], service_uuid: str) -> Optional[int]:
    """RFCOMM channel advertising `service_uuid`, if any."""
    for svc in services:
        if service_uuid in (u.lower() for u in svc.get("uuids") or []):
            return svc.get("channel")
    return None


def vendor_channels(services: list[dict], exclude: tuple[str, ...] = ()) -> list[int]:
    """Advertised channels worth probing: everything except telephony and `exclude` UUIDs."""
    skip = _TELEPHONY_UUIDS | set(exclude)
    channels = []
    for svc in services:
        uuids = {u.lower() for u in svc.get("uuids") or []}
        if svc.get("channel") and not (uuids & skip) and svc["channel"] not in channels:
            channels.append(svc["channel"])
    return channels
