"""
TuneDeck GUI Design System and Dynamic Theme Builder.

Supports both TuneDeck's signature Electric Orange Onyx palette and live
system themes (Caelestia Material You, pywal, Windows Accent, KDE/GNOME) via
`build_app_stylesheet(palette)`.
"""

from __future__ import annotations

import functools

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .caelestia_theme import SidebarPalette

# Signature Brand Palette Defaults
COLOR_BG_DARK = "#111217"
COLOR_BG_CARD = "#181A22"
COLOR_BG_CARD_ALT = "#20232E"
COLOR_BG_HOVER = "#282C3A"
COLOR_BORDER = "#2C3140"
COLOR_BORDER_FOCUS = "#FF6600"

COLOR_JBL_ORANGE = "#FF6600"
COLOR_JBL_ORANGE_HOVER = "#FF7A1A"
COLOR_JBL_ORANGE_ACTIVE = "#E05A00"
COLOR_JBL_ORANGE_DIM = "#4A2200"

COLOR_TEXT_PRIMARY = "#F4F5F8"
COLOR_TEXT_SECONDARY = "#9CA3B8"
COLOR_TEXT_MUTED = "#656D84"

COLOR_ACCENT_CYAN = "#00E5FF"
COLOR_ACCENT_GREEN = "#00E676"
COLOR_ACCENT_YELLOW = "#FFD600"
COLOR_ACCENT_RED = "#FF3D57"


def build_app_stylesheet(pal: "SidebarPalette") -> str:
    """Build a polished Audio Studio QSS stylesheet from a resolved SidebarPalette."""
    return f"""
QWidget {{
    font-family: "Rubik", "Inter", "Segoe UI Variable", "Segoe UI", "Roboto", sans-serif;
    color: {pal.text_primary};
    background-color: transparent;
}}

QMainWindow {{
    background-color: {pal.background};
    color: {pal.text_primary};
}}

QScrollArea {{
    border: none;
    background: transparent;
}}

/* Cards & Containers (shadcn / Radix hairline surfaces) */
#cardFrame {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: 18px;
}}

QFrame#cardFrameHover:hover {{
    background-color: {pal.surface_alt};
    border-color: {pal.accent};
}}

/* Sleek Pill Switcher Tab Bar (zero native base hairline) */
QTabWidget::pane {{
    border: none;
    background: transparent;
}}

QTabWidget::tab-bar {{
    alignment: left;
    left: 20px;
}}

QTabBar {{
    background: transparent;
    border: none;
}}

QTabBar::tab {{
    background: {pal.surface};
    color: {pal.text_secondary};
    padding: 7px 18px;
    margin: 12px 6px 2px 0px;
    border-radius: 12px;
    border: 1px solid {pal.border};
    font-size: 12px;
    font-weight: 700;
}}

QTabBar::tab:selected {{
    background: {pal.accent};
    border-color: {pal.accent};
    color: {pal.accent_text};
}}

QTabBar::tab:hover:!selected {{
    color: {pal.text_primary};
    background: {pal.hover};
    border-color: {pal.accent};
}}

/* Pill & Capsule Buttons */
QPushButton {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 10px;
    padding: 7px 14px;
    color: {pal.text_primary};
    font-size: 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: {pal.hover};
    border-color: {pal.accent};
}}

QPushButton:pressed {{
    background-color: {pal.surface};
}}

QPushButton#primaryButton {{
    background-color: {pal.accent};
    border: 1px solid {pal.accent};
    color: {pal.accent_text};
    font-weight: 700;
}}

QPushButton#primaryButton:hover {{
    background-color: {pal.accent};
    border-color: {pal.text_primary};
}}

QPushButton#dangerButton {{
    background-color: rgba(255, 61, 87, 0.14);
    border: 1px solid {pal.error};
    color: {pal.error};
}}

QPushButton#dangerButton:hover {{
    background-color: {pal.error};
    color: #FFFFFF;
}}

QPushButton#subtlePill {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 12px;
    padding: 6px 12px;
    color: {pal.text_secondary};
    font-size: 11px;
    font-weight: 600;
}}

QPushButton#subtlePill:hover {{
    background-color: {pal.hover};
    border-color: {pal.accent};
    color: {pal.text_primary};
}}

QPushButton#subtlePill:checked {{
    background-color: {pal.accent};
    border-color: {pal.accent};
    color: {pal.accent_text};
}}

/* Segmented Buttons */
QPushButton#segmentedItem {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 11px;
    padding: 7px 14px;
    color: {pal.text_secondary};
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#segmentedItem:hover {{
    color: {pal.text_primary};
    background-color: {pal.hover};
    border-color: {pal.accent};
}}

QPushButton#segmentedItemSelected {{
    background-color: {pal.accent};
    border: 1px solid {pal.accent};
    border-radius: 11px;
    padding: 7px 14px;
    color: {pal.accent_text};
    font-size: 12px;
    font-weight: 700;
}}

QPushButton#segmentedItemDisabled {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: 12px;
    padding: 7px 14px;
    color: {pal.text_muted};
}}

/* Noise Control Icon Chips */
#modeChip {{
    background-color: {pal.surface_alt};
    border: none;
    border-radius: 14px;
}}

#modeChip:hover {{
    background-color: {pal.hover};
}}

#modeChipActive {{
    background-color: {pal.accent};
    border: none;
    border-radius: 14px;
}}

#modeChipDisabled {{
    background-color: {pal.surface};
    border: 1px solid {pal.border};
    border-radius: 14px;
}}

/* Check Box */
QCheckBox {{
    spacing: 8px;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {pal.text_muted};
    border-radius: 5px;
    background-color: {pal.surface_alt};
}}

QCheckBox::indicator:hover {{
    border-color: {pal.accent};
}}

QCheckBox::indicator:checked {{
    background-color: {pal.accent};
    border-color: {pal.accent};
}}

/* Combo Box */
QComboBox {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 10px;
    padding: 6px 12px;
    color: {pal.text_primary};
    font-size: 12px;
    font-weight: 600;
    min-height: 22px;
}}

QComboBox:hover {{
    border-color: {pal.accent};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox QAbstractItemView {{
    background-color: {pal.surface_alt};
    border: 1px solid {pal.border};
    border-radius: 8px;
    selection-background-color: {pal.accent};
    selection-color: {pal.accent_text};
    color: {pal.text_primary};
    outline: none;
}}

/* Vertical EQ Sliders */
QSlider::groove:vertical {{
    background: {pal.background};
    width: 7px;
    border-radius: 3px;
}}

QSlider::sub-page:vertical {{
    background: {pal.background};
    border-radius: 3px;
}}

QSlider::add-page:vertical {{
    background: {pal.accent};
    border-radius: 3px;
}}

QSlider::handle:vertical {{
    background: #FFFFFF;
    border: 2px solid {pal.accent};
    height: 16px;
    width: 16px;
    margin: 0 -5px;
    border-radius: 8px;
}}

QSlider::handle:vertical:hover {{
    background: {pal.accent};
    border-color: #FFFFFF;
}}

/* Scrollbars */
QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {pal.border};
    min-height: 28px;
    border-radius: 3px;
}}

QScrollBar::handle:vertical:hover {{
    background: {pal.accent};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

/* Status Bar & Tooltips */
QStatusBar {{
    background-color: {pal.surface};
    border-top: 1px solid {pal.border};
    color: {pal.text_secondary};
    font-size: 11px;
    padding: 2px 12px;
}}

QToolTip {{
    background-color: {pal.surface_alt};
    color: {pal.text_primary};
    border: 1px solid {pal.border};
    padding: 6px 10px;
    border-radius: 8px;
    font-size: 11px;
}}
"""


@functools.cache
def default_stylesheet() -> str:
    """App stylesheet for the default palette, built on first use.

    Lazy because caelestia_theme imports this module's colour constants;
    building it at import time made `import tunedeck_gui.caelestia_theme`
    (as the QML entry points do) fail with a circular import.
    """
    from .caelestia_theme import SidebarPalette

    return build_app_stylesheet(SidebarPalette())
