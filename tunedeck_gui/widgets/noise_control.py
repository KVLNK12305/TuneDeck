"""
Noise Control Mode Selector — crisp vector icon-chip bar with plain-English state hints.

Renders QPainter vector icons tinted dynamically to the active palette, supports both
the full MainWindow and compact SidebarWindow, and preserves `.buttons` alias for compatibility.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from jblpc.protocol import NoiseMode
from ..icons import render_icon_pixmap
from ..theme import (
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)

# (icon_key, short_label, plain_english_hint, tooltip)
_MODE_META: dict[NoiseMode, tuple[str, str, str, str]] = {
    NoiseMode.ANC: (
        "anc",
        "ANC",
        "Blocks ambient noise",
        "Active Noise Cancellation — blocks background noise",
    ),
    NoiseMode.AMBIENT_AWARE: (
        "ambient",
        "Ambient",
        "Lets surroundings in",
        "Ambient Aware — pass-through outside awareness",
    ),
    NoiseMode.TALKTHRU: (
        "talkthru",
        "TalkThru",
        "Boosts speech near you",
        "TalkThru — lowers music & amplifies conversation",
    ),
    NoiseMode.OFF: (
        "off",
        "Off",
        "Natural isolation only",
        "Off — neutral pass-through (DSP off)",
    ),
}

_MODE_ORDER = [NoiseMode.ANC, NoiseMode.AMBIENT_AWARE, NoiseMode.TALKTHRU, NoiseMode.OFF]


class _ModeChip(QFrame):
    """Single tactile icon-chip selector for a NoiseMode."""

    clicked = Signal(object)  # NoiseMode

    def __init__(self, mode: NoiseMode, parent=None):
        super().__init__(parent)
        self.mode = mode
        icon_key, label_txt, _hint, tip = _MODE_META[mode]
        self._icon_key = icon_key
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("modeChip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumSize(64, 58)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 7, 6, 5)
        lay.setSpacing(3)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._icon_lbl = QLabel()
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._icon_lbl)

        self._text_lbl = QLabel(label_txt)
        self._text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._text_lbl)

        self._active = False
        self._accent = COLOR_JBL_ORANGE
        self._accent_text = "#FFFFFF"
        self._text_primary = COLOR_TEXT_PRIMARY
        self._text_secondary = COLOR_TEXT_SECONDARY
        self._refresh_visuals()

    def set_palette(
        self,
        active: bool,
        accent: str,
        accent_text: str,
        text_primary: str,
        text_secondary: str,
    ) -> None:
        self._active = active
        self._accent = accent
        self._accent_text = accent_text
        self._text_primary = text_primary
        self._text_secondary = text_secondary
        self._refresh_visuals()

    def _refresh_visuals(self) -> None:
        icon_col = self._accent_text if self._active else self._text_primary
        pm = render_icon_pixmap(self._icon_key, size=22, color_hex=icon_col)
        self._icon_lbl.setPixmap(pm)

        if self._active:
            self._text_lbl.setStyleSheet(
                f"font-size: 10px; font-weight: 700; color: {self._accent_text}; "
                "background: transparent; border: none;"
            )
        else:
            self._text_lbl.setStyleSheet(
                f"font-size: 10px; font-weight: 600; color: {self._text_secondary}; "
                "background: transparent; border: none;"
            )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.clicked.emit(self.mode)
        super().mousePressEvent(event)


class NoiseControlWidget(QWidget):
    """Segmented icon-chip noise control bar with capability gating per JBL profile."""

    mode_changed = Signal(object)  # NoiseMode

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._accent = COLOR_JBL_ORANGE
        self._accent_text = "#FFFFFF"
        self._text_primary = COLOR_TEXT_PRIMARY
        self._text_secondary = COLOR_TEXT_SECONDARY
        self._text_muted = COLOR_TEXT_MUTED

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.title_lbl = QLabel("NOISE CONTROL")
        self.title_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px;"
        )
        hdr.addWidget(self.title_lbl)

        self._hint_lbl = QLabel("· Natural isolation only")
        self._hint_lbl.setStyleSheet(f"font-size: 10px; color: {COLOR_TEXT_SECONDARY};")
        hdr.addWidget(self._hint_lbl, stretch=1)

        self.active_mode_lbl = QLabel("Off")
        self.active_mode_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_JBL_ORANGE};"
        )
        hdr.addWidget(self.active_mode_lbl)
        root.addLayout(hdr)

        chip_row = QHBoxLayout()
        chip_row.setSpacing(6)
        self._chips: dict[NoiseMode, _ModeChip] = {}

        for mode in _MODE_ORDER:
            chip = _ModeChip(mode, self)
            chip.clicked.connect(self._on_chip_clicked)
            self._chips[mode] = chip
            chip_row.addWidget(chip, stretch=1)

        # Compatibility alias for tests / external inspection
        self.buttons = self._chips

        root.addLayout(chip_row)
        self._current_mode = NoiseMode.OFF
        self._select_chip(NoiseMode.OFF)

    def _on_chip_clicked(self, mode: NoiseMode):
        self.mode_changed.emit(mode)

    def _select_chip(self, mode: NoiseMode):
        hint = _MODE_META.get(mode, ("", "", "", ""))[2]
        self._hint_lbl.setText(f"· {hint}" if hint else "")
        for m, chip in self._chips.items():
            is_sel = m == mode
            chip.set_palette(
                is_sel,
                self._accent,
                self._accent_text,
                self._text_primary,
                self._text_secondary,
            )
            if not chip.isEnabled():
                chip.setObjectName("modeChipDisabled")
            else:
                chip.setObjectName("modeChipActive" if is_sel else "modeChip")
            chip.style().unpolish(chip)
            chip.style().polish(chip)

    def update_from_state(self, state) -> None:
        """Update active mode, plain-English interpretation, and hardware capability gating."""
        profile = state.profile
        self._current_mode = state.noise_mode
        self.active_mode_lbl.setText(state.noise_mode_name)

        cap = {
            NoiseMode.ANC: profile.has_anc,
            NoiseMode.AMBIENT_AWARE: profile.has_ambient_aware,
            NoiseMode.TALKTHRU: profile.has_talkthru,
            NoiseMode.OFF: True,
        }

        has_any_anc = any(cap[m] for m in (NoiseMode.ANC, NoiseMode.AMBIENT_AWARE, NoiseMode.TALKTHRU))

        for mode, chip in self._chips.items():
            supported = bool(cap.get(mode, False)) and has_any_anc
            chip.setVisible(supported)
            chip.setEnabled(supported)
            if not supported:
                chip.setObjectName("modeChipDisabled")
                chip.setToolTip(f"{mode.name} is not supported by {profile.display_name}")
            else:
                chip.setToolTip(_MODE_META[mode][3])
            chip.style().unpolish(chip)
            chip.style().polish(chip)

        if not has_any_anc:
            self.hide()
            return
        self.show()
        self._select_chip(state.noise_mode)

    def apply_palette(
        self,
        accent: str,
        text_muted: str,
        accent_text: str = "#FFFFFF",
        text_primary: str = COLOR_TEXT_PRIMARY,
        text_secondary: str = COLOR_TEXT_SECONDARY,
    ) -> None:
        """Sync colors to dynamic system / Caelestia scheme."""
        self._accent = accent
        self._accent_text = accent_text
        self._text_primary = text_primary
        self._text_secondary = text_secondary
        self._text_muted = text_muted

        self.title_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {text_muted}; letter-spacing: 1px;"
        )
        self._hint_lbl.setStyleSheet(f"font-size: 10px; color: {text_secondary};")
        self.active_mode_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {accent};"
        )
        self._select_chip(self._current_mode)
