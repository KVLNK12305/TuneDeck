"""
Dynamic Multi-Desktop & Lua Theme Resolver for TuneDeck Deck.

Syncs colors from whichever active environment is present:
1. Caelestia scheme (~/.local/state/caelestia/scheme.json)
2. pywal / wallust cache (~/.cache/wal/colors.json)
3. Windows 10/11 system accent & light/dark theme (via winreg)
4. Qt desktop palette highlight (KDE Plasma, GNOME, etc.) when dark
5. User Lua overrides (~/.config/tunedeck/init.lua `theme = {...}`)
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .theme import (
    COLOR_ACCENT_GREEN,
    COLOR_ACCENT_RED,
    COLOR_ACCENT_YELLOW,
    COLOR_BG_CARD,
    COLOR_BG_CARD_ALT,
    COLOR_BG_DARK,
    COLOR_BG_HOVER,
    COLOR_BORDER,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)


def _norm_hex(val: Optional[str], fallback: str) -> str:
    if not val or not isinstance(val, str):
        return fallback
    s = val.strip()
    if not s.startswith("#"):
        s = "#" + s
    if len(s) in (4, 7, 9):
        return s
    return fallback


def _contrast_text_for(bg_hex: str) -> str:
    """Pick crisp dark or white text based on relative luminance of bg_hex."""
    try:
        r = int(bg_hex[1:3], 16) / 255.0
        g = int(bg_hex[3:5], 16) / 255.0
        b = int(bg_hex[5:7], 16) / 255.0
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return "#131317" if lum > 0.55 else "#FFFFFF"
    except Exception:
        return "#FFFFFF"


def get_caelestia_scheme_path() -> Path:
    """Return path to Caelestia's live color scheme JSON."""
    xdg_state = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state) if xdg_state else (Path.home() / ".local" / "state")
    return base / "caelestia" / "scheme.json"


def _get_wal_colors_path() -> Path:
    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg_cache) if xdg_cache else (Path.home() / ".cache")
    return base / "wal" / "colors.json"


def _try_windows_theme(pal: "SidebarPalette") -> bool:
    """Read Windows 10/11 accent color and dark/light preference from winreg."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as k:
            val, _ = winreg.QueryValueEx(k, "ColorizationColor")
            # Stored as 0xAARRGGBB
            r = (val >> 16) & 0xFF
            g = (val >> 8) & 0xFF
            b = val & 0xFF
            pal.accent = f"#{r:02x}{g:02x}{b:02x}"
            pal.accent_text = _contrast_text_for(pal.accent)
        pal.source = "windows-accent"
        pal.scheme_name = "Windows"
        return True
    except Exception:
        return False


def _try_qt_palette_accent(pal: "SidebarPalette") -> bool:
    """On KDE Plasma / GNOME / macOS, inherit the desktop accent when non-generic."""
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QPalette
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return False
        hl = app.palette().color(QPalette.ColorRole.Highlight)
        if not hl.isValid():
            return False
        hex_hl = hl.name().lower()
        # Skip if Qt just has TuneDeck's own fallback JBL orange or default Motif blue
        if hex_hl in (COLOR_JBL_ORANGE.lower(), "#308cc6", "#0078d7"):
            return False
        pal.accent = hex_hl
        pal.accent_text = _contrast_text_for(hex_hl)
        pal.source = "desktop-palette"
        pal.scheme_name = "System"
        return True
    except Exception:
        return False


@dataclass
class SidebarPalette:
    source: str = "tunedeck-default"
    scheme_name: str = "JBL Onyx"
    background: str = COLOR_BG_DARK
    surface: str = COLOR_BG_CARD
    surface_alt: str = COLOR_BG_CARD_ALT
    hover: str = COLOR_BG_HOVER
    border: str = COLOR_BORDER
    accent: str = COLOR_JBL_ORANGE
    accent_text: str = "#FFFFFF"
    secondary: str = "#B8C1FF"  # Deliberate acoustic lavender paired with JBL Orange brand
    brand: str = COLOR_JBL_ORANGE
    text_primary: str = COLOR_TEXT_PRIMARY
    text_secondary: str = COLOR_TEXT_SECONDARY
    text_muted: str = COLOR_TEXT_MUTED
    success: str = COLOR_ACCENT_GREEN
    warning: str = COLOR_ACCENT_YELLOW
    error: str = COLOR_ACCENT_RED


BUILTIN_THEMES: dict[str, dict[str, str]] = {
    "onyx": {
        "label": "JBL Onyx",
        "background": "#0B0C11",
        "surface": "#13151E",
        "surface_alt": "#1A1D29",
        "hover": "#25293A",
        "border": "#2C3144",
        "accent": "#FF6600",
        "accent_text": "#FFFFFF",
        "secondary": "#B8C1FF",
        "brand": "#FF6600",
        "text_primary": "#F4F5F8",
        "text_secondary": "#A1A8BD",
        "text_muted": "#666E85",
    },
    "caelestia": {
        "label": "Caelestia Dusk",
        "background": "#101119",
        "surface": "#171925",
        "surface_alt": "#202333",
        "hover": "#2A2E42",
        "border": "#323751",
        "accent": "#BAC3FF",
        "accent_text": "#131317",
        "secondary": "#FF7A2F",
        "brand": "#FF6600",
        "text_primary": "#ECEEF8",
        "text_secondary": "#A4ABD0",
        "text_muted": "#6C7394",
    },
    "catppuccin": {
        "label": "Catppuccin Mocha",
        "background": "#11111B",
        "surface": "#181825",
        "surface_alt": "#1E1E2E",
        "hover": "#2A2A3E",
        "border": "#313244",
        "accent": "#CBA6F7",
        "accent_text": "#11111B",
        "secondary": "#FAB387",
        "brand": "#FAB387",
        "text_primary": "#CDD6F4",
        "text_secondary": "#A6ADC8",
        "text_muted": "#6C7086",
    },
    "nord": {
        "label": "Nordic Studio",
        "background": "#0E1116",
        "surface": "#161B22",
        "surface_alt": "#1F2630",
        "hover": "#293240",
        "border": "#303B4A",
        "accent": "#88C0D0",
        "accent_text": "#0E1116",
        "secondary": "#B48EAD",
        "brand": "#D08770",
        "text_primary": "#ECEFF4",
        "text_secondary": "#A3B1C2",
        "text_muted": "#6E7C8E",
    },
    "amber": {
        "label": "Cyber Amber",
        "background": "#0D0B09",
        "surface": "#17130F",
        "surface_alt": "#221C16",
        "hover": "#2D251C",
        "border": "#3B3024",
        "accent": "#FFB000",
        "accent_text": "#120E09",
        "secondary": "#B8C1FF",
        "brand": "#FF6600",
        "text_primary": "#F7F1E8",
        "text_secondary": "#B8A996",
        "text_muted": "#7A6D5E",
    },
}


def apply_builtin_theme(pal: SidebarPalette, preset_id: str) -> bool:
    """Populate *pal* with a named built-in theme preset if recognized."""
    key = (preset_id or "").strip().lower()
    spec = BUILTIN_THEMES.get(key)
    if not spec:
        return False
    pal.source = f"builtin:{key}"
    pal.scheme_name = spec["label"]
    for attr in (
        "background",
        "surface",
        "surface_alt",
        "hover",
        "border",
        "accent",
        "accent_text",
        "secondary",
        "brand",
        "text_primary",
        "text_secondary",
        "text_muted",
    ):
        if attr in spec:
            setattr(pal, attr, spec[attr])
    return True


def resolve_sidebar_palette(
    caelestia_sync: bool = True,
    lua_overrides: Optional[dict[str, str]] = None,
    scheme_path: Optional[Path] = None,
    preset_override: Optional[str] = None,
) -> SidebarPalette:
    """Resolve active palette from built-in preset, Caelestia/pywal/OS accent, and Lua overrides."""
    pal = SidebarPalette()
    lua_preset = (lua_overrides or {}).get("preset") or (lua_overrides or {}).get("theme")
    chosen_preset = preset_override or (str(lua_preset) if lua_preset else None)

    if chosen_preset and apply_builtin_theme(pal, chosen_preset):
        pass
    elif caelestia_sync:
        path = scheme_path or get_caelestia_scheme_path()
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                cols = raw.get("colours") or raw.get("colors") or {}
                if isinstance(cols, dict) and cols:
                    name = raw.get("name", "caelestia")
                    flavour = raw.get("flavour", "")
                    pal.source = "caelestia"
                    pal.scheme_name = f"{name} ({flavour})".strip(" ()")
                    pal.background = _norm_hex(cols.get("base") or cols.get("background"), pal.background)
                    pal.surface = _norm_hex(cols.get("surfaceContainer") or cols.get("surface0"), pal.surface)
                    pal.surface_alt = _norm_hex(cols.get("surfaceContainerHigh") or cols.get("surface1"), pal.surface_alt)
                    pal.hover = _norm_hex(cols.get("surfaceContainerHighest") or cols.get("surface2"), pal.hover)
                    pal.border = _norm_hex(cols.get("outlineVariant") or cols.get("surfaceVariant"), pal.border)
                    pal.accent = _norm_hex(cols.get("primary"), pal.accent)
                    pal.accent_text = _norm_hex(cols.get("onPrimary"), pal.accent_text)
                    pal.secondary = _norm_hex(cols.get("tertiary") or cols.get("secondary"), pal.secondary)
                    pal.text_primary = _norm_hex(cols.get("text") or cols.get("onSurface"), pal.text_primary)
                    pal.text_secondary = _norm_hex(cols.get("subtext1") or cols.get("onSurfaceVariant"), pal.text_secondary)
                    pal.text_muted = _norm_hex(cols.get("subtext0") or cols.get("outline"), pal.text_muted)
                    pal.success = _norm_hex(cols.get("success") or cols.get("green"), pal.success)
                    pal.error = _norm_hex(cols.get("error") or cols.get("red"), pal.error)
            except (OSError, json.JSONDecodeError):
                pass
        elif scheme_path is None:
            wal_path = _get_wal_colors_path()
            if wal_path.exists():
                try:
                    wal = json.loads(wal_path.read_text(encoding="utf-8"))
                    special = wal.get("special") or {}
                    colors = wal.get("colors") or {}
                    if isinstance(colors, dict) and colors:
                        pal.source = "pywal"
                        pal.scheme_name = "pywal"
                        pal.background = _norm_hex(special.get("background"), pal.background)
                        pal.accent = _norm_hex(colors.get("color4") or colors.get("color1"), pal.accent)
                        pal.accent_text = _contrast_text_for(pal.accent)
                        pal.text_primary = _norm_hex(special.get("foreground"), pal.text_primary)
                except (OSError, json.JSONDecodeError):
                    pass
            elif not _try_windows_theme(pal):
                _try_qt_palette_accent(pal)

    if lua_overrides:
        for attr in (
            "background",
            "surface",
            "surface_alt",
            "hover",
            "border",
            "accent",
            "accent_text",
            "secondary",
            "text_primary",
            "text_secondary",
            "text_muted",
            "success",
            "warning",
            "error",
        ):
            if attr in lua_overrides:
                setattr(pal, attr, _norm_hex(lua_overrides[attr], getattr(pal, attr)))
        pal.source = f"{pal.source}+lua" if pal.source != "tunedeck-default" else "lua"

    return pal


def build_sidebar_stylesheet(pal: SidebarPalette, opacity: float = 0.96, rounding: int = 22) -> str:
    """Build QSS stylesheet matching Caelestia / Hyprland Quick Settings deck."""
    alpha = max(140, min(255, int(opacity * 255)))
    bg_rgba = f"rgba({int(pal.background[1:3], 16)}, {int(pal.background[3:5], 16)}, {int(pal.background[5:7], 16)}, {alpha})"

    return f"""
QWidget {{
    font-family: "Rubik", "Inter", "Segoe UI Variable", "Segoe UI", "Noto Sans", sans-serif;
    color: {pal.text_primary};
    background-color: transparent;
}}

#sidebarRoot {{
    background-color: {bg_rgba};
    border: 1px solid {pal.border};
    border-radius: {rounding}px;
}}

#cardFrame {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: {max(12, rounding - 6)}px;
}}

QScrollArea {{
    border: none;
    background: transparent;
}}

QPushButton {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 8px;
    padding: 7px 12px;
    color: {pal.text_primary};
    font-size: 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: {pal.hover};
    border-color: {pal.accent};
}}

QPushButton:checked {{
    background-color: {pal.accent};
    color: {pal.accent_text};
    border-color: {pal.accent};
}}

QPushButton#accentBtn, QPushButton#primaryButton {{
    background-color: {pal.accent};
    color: {pal.accent_text};
    border-color: {pal.accent};
}}

QPushButton#segmentedItem {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    color: {pal.text_secondary};
    padding: 6px 10px;
}}

QPushButton#segmentedItem:hover {{
    background-color: {pal.hover};
    color: {pal.text_primary};
    border-color: {pal.accent};
}}

QPushButton#segmentedItemSelected {{
    background-color: {pal.accent};
    border: 1px solid {pal.accent};
    color: {pal.accent_text};
    padding: 6px 10px;
}}

QPushButton#segmentedItemDisabled {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    color: {pal.text_muted};
    padding: 6px 10px;
}}

QMenu {{
    background-color: {pal.background};
    border: 1px solid {pal.border};
    border-radius: 10px;
    padding: 5px;
    color: {pal.text_primary};
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {pal.accent};
    color: {pal.accent_text};
}}

QMenu::separator {{
    height: 1px;
    background: {pal.border};
    margin: 4px 8px;
}}

QToolTip {{
    background-color: {pal.surface_alt};
    color: {pal.text_primary};
    border: 1px solid {pal.border};
    border-radius: 6px;
    padding: 4px 8px;
}}

QSlider::groove:vertical {{
    background: {pal.surface_alt};
    width: 6px;
    border-radius: 3px;
}}

QSlider::handle:vertical {{
    background: {pal.accent};
    height: 14px;
    width: 14px;
    margin: 0 -4px;
    border-radius: 7px;
}}

QSlider::groove:horizontal {{
    background: {pal.surface_alt};
    height: 6px;
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background: {pal.accent};
    height: 14px;
    width: 14px;
    margin: -4px 0;
    border-radius: 7px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 6px;
}}

QScrollBar::handle:vertical {{
    background: {pal.border};
    border-radius: 3px;
}}
"""
