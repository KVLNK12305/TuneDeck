"""
Native Win32 Bluetooth PnP discovery and battery inspection via SetupAPI & CfgMgr32.

Eliminates spawning powershell.exe every few seconds for Bluetooth status,
device enumeration, and battery telemetry on Windows 10/11.
"""

from __future__ import annotations

import ctypes
import re
import sys
import uuid
from typing import Optional

_HARMAN_VID_RE = re.compile(r"VID&0001(0057|075A)", re.IGNORECASE)
_MAC_INST_RE = re.compile(r"(?:DEV_|_)([0-9A-Fa-f]{12})(?:[^0-9A-Fa-f]|$)")

_BT_CLASS_GUID_STR = "{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"
_BT_BATTERY_FMTID_STR = "{104EA319-6EE2-4701-BD47-8DDBF425BBE5}"
_BT_BATTERY_PID = 2

_DIGCF_PRESENT = 0x02
_DIGCF_ALLCLASSES = 0x04
_SPDRP_DEVICEDESC = 0
_SPDRP_FRIENDLYNAME = 12


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        return cls(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("ClassGuid", _GUID),
        ("DevInst", ctypes.c_uint32),
        ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _BT_FIND_RADIO_PARAMS(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32)]


class _BT_SEARCH_PARAMS(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("fReturnAuthenticated", ctypes.c_int32),
        ("fReturnRemembered", ctypes.c_int32),
        ("fReturnUnknown", ctypes.c_int32),
        ("fReturnConnected", ctypes.c_int32),
        ("fIssueInquiry", ctypes.c_int32),
        ("cTimeoutMultiplier", ctypes.c_ubyte),
        ("hRadio", ctypes.c_void_p),
    ]


class _BT_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("Address", ctypes.c_uint64),
        ("ulClassofDevice", ctypes.c_uint32),
        ("fConnected", ctypes.c_int32),
        ("fRemembered", ctypes.c_int32),
        ("fAuthenticated", ctypes.c_int32),
        ("stLastSeen", ctypes.c_uint16 * 8),
        ("stLastUsed", ctypes.c_uint16 * 8),
        ("szName", ctypes.c_uint16 * 248),  # UTF-16
    ]


def _load_bluetooth_apis():
    bth = ctypes.WinDLL("BluetoothAPIs.dll")
    info = ctypes.POINTER(_BT_DEVICE_INFO)
    bth.BluetoothFindFirstDevice.restype = ctypes.c_void_p
    bth.BluetoothFindFirstDevice.argtypes = [ctypes.POINTER(_BT_SEARCH_PARAMS), info]
    bth.BluetoothFindNextDevice.restype = ctypes.c_int32
    bth.BluetoothFindNextDevice.argtypes = [ctypes.c_void_p, info]
    bth.BluetoothFindDeviceClose.argtypes = [ctypes.c_void_p]
    return bth


def paired_devices_win32() -> dict[str, dict]:
    """Paired classic Bluetooth devices by address: name, connected, and whether it is a headset.

    The PnP status used elsewhere can stay "OK" for a paired device that is switched off.
    """
    out: dict[str, dict] = {}
    if not sys.platform.startswith("win"):
        return out
    try:
        bth = _load_bluetooth_apis()
        params = _BT_SEARCH_PARAMS(
            dwSize=ctypes.sizeof(_BT_SEARCH_PARAMS), fReturnAuthenticated=1, fReturnRemembered=1, fReturnConnected=1
        )
        info = _BT_DEVICE_INFO(dwSize=ctypes.sizeof(_BT_DEVICE_INFO))
        handle = bth.BluetoothFindFirstDevice(ctypes.byref(params), ctypes.byref(info))
        more = bool(handle)
        while more:
            address = ":".join(f"{b:02X}" for b in info.Address.to_bytes(8, "big")[2:])
            major, minor = info.ulClassofDevice >> 8 & 0x1F, info.ulClassofDevice >> 2 & 0x3F
            out[address] = {
                "name": bytes(info.szName).decode("utf-16-le", errors="replace").split("\0")[0].strip(),
                "connected": bool(info.fConnected),
                "headset": major == 4 and minor in (1, 2, 6),  # headset, hands-free, headphones
            }
            more = bool(bth.BluetoothFindNextDevice(handle, ctypes.byref(info)))
        if handle:
            bth.BluetoothFindDeviceClose(handle)
    except Exception:
        pass  # callers fall back to the PnP status
    return out


def _load_win_libs():
    from ctypes import wintypes

    setupapi = ctypes.WinDLL("setupapi.dll")
    cfgmgr32 = ctypes.WinDLL("cfgmgr32.dll")

    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiGetClassDevsW.argtypes = [
        ctypes.POINTER(_GUID),
        wintypes.LPCWSTR,
        wintypes.HWND,
        wintypes.DWORD,
    ]
    setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    setupapi.SetupDiEnumDeviceInfo.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_SP_DEVINFO_DATA),
    ]
    setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SP_DEVINFO_DATA),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
    setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SP_DEVINFO_DATA),
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
    setupapi.SetupDiGetDevicePropertyW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_SP_DEVINFO_DATA),
        ctypes.POINTER(_DEVPROPKEY),
        ctypes.POINTER(wintypes.ULONG),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.DWORD,
    ]
    setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    cfgmgr32.CM_Get_DevNode_Status.restype = wintypes.ULONG
    cfgmgr32.CM_Get_DevNode_Status.argtypes = [
        ctypes.POINTER(wintypes.ULONG),
        ctypes.POINTER(wintypes.ULONG),
        wintypes.DWORD,
        wintypes.ULONG,
    ]
    return setupapi, cfgmgr32


def _iter_bt_pnp_nodes(present_only: bool = False):
    """Yield (setupapi, hdev, devinfo, name, instance_id, is_ok) for Bluetooth PnP nodes."""
    if not sys.platform.startswith("win"):
        return
    from ctypes import wintypes

    setupapi, cfgmgr32 = _load_win_libs()
    bt_cls = _GUID.from_str(_BT_CLASS_GUID_STR)
    flags = _DIGCF_PRESENT if present_only else 0
    hdev = setupapi.SetupDiGetClassDevsW(ctypes.byref(bt_cls), None, None, flags)
    invalid_handle = ctypes.c_void_p(-1).value
    if not hdev or hdev == invalid_handle:
        return

    try:
        di = _SP_DEVINFO_DATA()
        di.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
        idx = 0
        name_buf = ctypes.create_unicode_buffer(512)
        inst_buf = ctypes.create_unicode_buffer(512)
        req = wintypes.DWORD()
        status = wintypes.ULONG()
        prob = wintypes.ULONG()

        while setupapi.SetupDiEnumDeviceInfo(hdev, idx, ctypes.byref(di)):
            idx += 1
            inst_id = ""
            if setupapi.SetupDiGetDeviceInstanceIdW(hdev, ctypes.byref(di), inst_buf, 512, ctypes.byref(req)):
                inst_id = inst_buf.value

            name = ""
            if setupapi.SetupDiGetDeviceRegistryPropertyW(
                hdev, ctypes.byref(di), _SPDRP_FRIENDLYNAME, None, name_buf, ctypes.sizeof(name_buf), ctypes.byref(req)
            ):
                name = name_buf.value.strip()
            elif setupapi.SetupDiGetDeviceRegistryPropertyW(
                hdev, ctypes.byref(di), _SPDRP_DEVICEDESC, None, name_buf, ctypes.sizeof(name_buf), ctypes.byref(req)
            ):
                name = name_buf.value.strip()

            cm_rc = cfgmgr32.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(prob), di.DevInst, 0)
            is_ok = (cm_rc == 0 and prob.value == 0)
            yield setupapi, hdev, di, name, inst_id, is_ok
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)


def find_windows_jbl_devices_native() -> Optional[list[dict]]:
    """Return JBL Bluetooth devices using native Win32 SetupAPI, or None if unavailable."""
    if not sys.platform.startswith("win"):
        return None
    try:
        by_key: dict[tuple[str, str], dict] = {}
        for _setupapi, _hdev, _di, name, inst_id, is_ok in _iter_bt_pnp_nodes(present_only=False):
            is_jbl_name = "JBL" in name.upper() if name else False
            is_harman_id = bool(_HARMAN_VID_RE.search(inst_id))
            if not (is_jbl_name or is_harman_id):
                continue

            m = _MAC_INST_RE.search(inst_id)
            mac = ""
            if m:
                raw_mac = m.group(1).upper()
                mac = ":".join(raw_mac[i:i + 2] for i in range(0, 12, 2))
            if not mac:
                continue

            key = (mac, name or mac)
            prev = by_key.get(key)
            if prev is None:
                by_key[key] = {"address": mac, "name": name or "JBL Device", "connected": bool(is_ok)}
            elif is_ok:
                prev["connected"] = True

        devices = list(by_key.values())
        devices.sort(key=lambda d: (0 if d.get("connected") else 1, d.get("name", "")))
        return devices
    except Exception:
        return None


def check_bluetooth_adapter_powered_win32() -> Optional[bool]:
    """Check if at least one Windows Bluetooth radio/controller is active via Win32 APIs."""
    if not sys.platform.startswith("win"):
        return None
    try:
        from ctypes import wintypes

        bth = ctypes.WinDLL("BluetoothAPIs.dll")
        params = _BT_FIND_RADIO_PARAMS(ctypes.sizeof(_BT_FIND_RADIO_PARAMS))
        h_radio = wintypes.HANDLE()
        bth.BluetoothFindFirstRadio.restype = wintypes.HANDLE
        bth.BluetoothFindFirstRadio.argtypes = [
            ctypes.POINTER(_BT_FIND_RADIO_PARAMS),
            ctypes.POINTER(wintypes.HANDLE),
        ]
        bth.BluetoothFindRadioClose.restype = wintypes.BOOL
        bth.BluetoothFindRadioClose.argtypes = [wintypes.HANDLE]
        kernel32 = ctypes.WinDLL("kernel32.dll")
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        h_find = bth.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(h_radio))
        if h_find and h_find != ctypes.c_void_p(-1).value:
            if h_radio:
                kernel32.CloseHandle(h_radio)
            bth.BluetoothFindRadioClose(h_find)
            return True
    except Exception:
        pass

    try:
        for _setupapi, _hdev, _di, _name, _inst_id, is_ok in _iter_bt_pnp_nodes(present_only=True):
            if is_ok:
                return True
        return False
    except Exception:
        return None


def check_device_connected_win32(address: str) -> Optional[bool]:
    """Return True if any Bluetooth PnP node for address is active/OK, False if paired/offline, or None on error."""
    if not sys.platform.startswith("win") or not address:
        return None
    clean_addr = address.replace(":", "").replace("-", "").upper()
    known = paired_devices_win32().get(":".join(clean_addr[i:i + 2] for i in range(0, 12, 2)))
    if known is not None:
        return known["connected"]
    try:
        found = False
        for _setupapi, _hdev, _di, _name, inst_id, is_ok in _iter_bt_pnp_nodes(present_only=False):
            if clean_addr in inst_id.upper():
                found = True
                if is_ok:
                    return True
        return False if found else False
    except Exception:
        return None


def check_device_paired_win32(address: str) -> Optional[bool]:
    """Return True if any Bluetooth PnP node matches address, False if absent, or None on error."""
    if not sys.platform.startswith("win") or not address:
        return None
    clean_addr = address.replace(":", "").replace("-", "").upper()
    try:
        for _setupapi, _hdev, _di, _name, inst_id, _is_ok in _iter_bt_pnp_nodes(present_only=False):
            if clean_addr in inst_id.upper():
                return True
        return False
    except Exception:
        return None


def get_system_battery_level_win32(address: str) -> Optional[int]:
    """Read Windows Bluetooth Hands-Free battery level via SetupDiGetDevicePropertyW."""
    if not sys.platform.startswith("win") or not address:
        return None
    clean_addr = address.replace(":", "").replace("-", "").upper()
    try:
        from ctypes import wintypes

        setupapi, _cfgmgr32 = _load_win_libs()
        # Query BTHENUM across all classes so System -> Hands-Free AG nodes are included.
        hdev = setupapi.SetupDiGetClassDevsW(
            None,
            "BTHENUM",
            None,
            _DIGCF_PRESENT | _DIGCF_ALLCLASSES,
        )
        invalid_handle = ctypes.c_void_p(-1).value
        if not hdev or hdev == invalid_handle:
            return None

        try:
            batt_key = _DEVPROPKEY(_GUID.from_str(_BT_BATTERY_FMTID_STR), _BT_BATTERY_PID)
            prop_type = wintypes.ULONG()
            req = wintypes.DWORD()
            buf = (ctypes.c_ubyte * 4)()
            inst_buf = ctypes.create_unicode_buffer(512)
            di = _SP_DEVINFO_DATA()
            di.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
            idx = 0

            while setupapi.SetupDiEnumDeviceInfo(hdev, idx, ctypes.byref(di)):
                idx += 1
                if not setupapi.SetupDiGetDeviceInstanceIdW(
                    hdev, ctypes.byref(di), inst_buf, 512, ctypes.byref(req)
                ):
                    continue
                if clean_addr not in inst_buf.value.upper():
                    continue
                ok = setupapi.SetupDiGetDevicePropertyW(
                    hdev,
                    ctypes.byref(di),
                    ctypes.byref(batt_key),
                    ctypes.byref(prop_type),
                    buf,
                    4,
                    ctypes.byref(req),
                    0,
                )
                if ok and req.value >= 1:
                    if req.value == 1:
                        val = int(buf[0])
                    else:
                        val = int.from_bytes(bytes(buf[:4]), "little", signed=False)
                    if 0 <= val <= 100:
                        return val
            return None
        finally:
            setupapi.SetupDiDestroyDeviceInfoList(hdev)
    except Exception:
        return None