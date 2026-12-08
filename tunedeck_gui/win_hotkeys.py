"""
Native Windows Global Hotkey Manager for TuneDeck Quick Control Deck.

Uses Win32 RegisterHotKey + Qt's QAbstractNativeEventFilter (zero external
dependencies) so hotkeys like Ctrl+Alt+J toggle the Quick Deck from any app.
"""

from __future__ import annotations

import ctypes
import sys
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, Signal
from PySide6.QtGui import QGuiApplication

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

_MOD_ALIASES = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
}

_SPECIAL_VKS = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "plus": 0xBB,
    "equal": 0xBB,
    "=": 0xBB,
    "minus": 0xBD,
    "-": 0xBD,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    ";": 0xBA,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    "`": 0xC0,
}


def parse_hotkey(spec: str) -> Optional[tuple[int, int]]:
    """Parse a shortcut like 'Ctrl+Alt+J' into (win32_modifiers, vk_code)."""
    if not spec or not isinstance(spec, str):
        return None
    cleaned = spec.strip()
    if not cleaned or cleaned.lower() in ("none", "off", "disabled", "false"):
        return None

    parts = [p.strip() for p in cleaned.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_tok = ""
    for part in parts:
        low = part.lower()
        if low in _MOD_ALIASES:
            mods |= _MOD_ALIASES[low]
        else:
            key_tok = low

    if not key_tok or mods == 0:
        return None

    vk: Optional[int] = None
    if len(key_tok) == 1 and ("a" <= key_tok <= "z" or "0" <= key_tok <= "9"):
        vk = ord(key_tok.upper())
    elif key_tok.startswith("f") and key_tok[1:].isdigit():
        fn = int(key_tok[1:])
        if 1 <= fn <= 24:
            vk = 0x70 + (fn - 1)
    elif key_tok in _SPECIAL_VKS:
        vk = _SPECIAL_VKS[key_tok]

    if vk is None:
        return None
    return mods, vk


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id):
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", "windows_generic_MSG") and message is not None:
            try:
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._on_hotkey_id(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class WindowsHotkeyManager(QObject):
    """Registers global Windows hotkeys and emits mapped command names."""

    hotkey_triggered = Signal(str)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._id_to_action: dict[int, str] = {}
        self._id_to_spec: dict[int, str] = {}
        self._next_id = 0x4100
        self._filter: Optional[_WinHotkeyFilter] = None
        if sys.platform.startswith("win"):
            app = QCoreApplication.instance()
            if app is not None:
                self._filter = _WinHotkeyFilter(self._dispatch_id)
                app.installNativeEventFilter(self._filter)

    def _dispatch_id(self, hk_id: int) -> None:
        action = self._id_to_action.get(hk_id)
        if action:
            self.hotkey_triggered.emit(action)

    def register_bindings(self, bindings: dict[str, str]) -> tuple[list[str], list[str]]:
        """Replace active global hotkey bindings. Returns (registered_specs, failed_specs)."""
        self.unregister_all()
        if not sys.platform.startswith("win") or QGuiApplication.platformName() == "offscreen":
            return [], []

        registered: list[str] = []
        failed: list[str] = []
        user32 = ctypes.windll.user32

        for spec, action in bindings.items():
            parsed = parse_hotkey(spec)
            if not parsed or not action:
                continue
            mods, vk = parsed
            hk_id = self._next_id
            self._next_id += 1
            if user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk):
                self._id_to_action[hk_id] = action
                self._id_to_spec[hk_id] = spec
                registered.append(spec)
            else:
                failed.append(spec)
        return registered, failed

    def unregister_all(self) -> None:
        if sys.platform.startswith("win") and self._id_to_action:
            user32 = ctypes.windll.user32
            for hk_id in list(self._id_to_action):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
        self._id_to_action.clear()
        self._id_to_spec.clear()

    def shutdown(self) -> None:
        self.unregister_all()
        if self._filter is not None:
            app = QCoreApplication.instance()
            if app is not None:
                try:
                    app.removeNativeEventFilter(self._filter)
                except Exception:
                    pass
            self._filter = None
