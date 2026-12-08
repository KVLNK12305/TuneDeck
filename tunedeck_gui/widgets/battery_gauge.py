"""
Glowing Radial Battery Gauge Widget with Single-Unit and TWS Trio display modes.
"""

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jblpc.models import DeviceCategory
from ..caelestia_theme import SidebarPalette
from .motion_ui import SpotlightCardFrame, animations_enabled
from ..theme import (
    COLOR_ACCENT_GREEN,
    COLOR_ACCENT_RED,
    COLOR_ACCENT_YELLOW,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)

SINGLE_DIAL_LABELS = {
    DeviceCategory.OVER_EAR: "HEADPHONES",
    DeviceCategory.TWS: "EARBUDS",
    DeviceCategory.SPEAKER: "SPEAKER",
    DeviceCategory.PARTYBOX: "SPEAKER",
}


class CircularDial(QWidget):
    """Smooth antialiased circular battery dial with soft glow halo & gradient sweep."""

    def __init__(self, label: str = "BATTERY", size: int = 136, parent=None):
        super().__init__(parent)
        self.label = label
        self.dial_size = size
        self.level: int = -1
        self._anim_level: float = 0.0
        self.charging: bool = False
        self._accent = COLOR_JBL_ORANGE
        self._track = "#222530"
        self._text_primary = COLOR_TEXT_PRIMARY
        self._text_secondary = COLOR_TEXT_SECONDARY
        self.setFixedSize(size, size + 24)

        self._arc_anim = QVariantAnimation(self)
        self._arc_anim.setDuration(260)
        self._arc_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._arc_anim.valueChanged.connect(self._on_arc_step)

    def _on_arc_step(self, val) -> None:
        self._anim_level = float(val)
        self.update()

    def set_palette(self, pal: SidebarPalette):
        self._accent = pal.accent
        self._track = pal.surface_alt
        self._text_primary = pal.text_primary
        self._text_secondary = pal.text_secondary
        self.update()

    def set_state(self, level: int, charging: bool = False):
        prev_level = self.level
        self.level = level
        self.charging = charging
        target = float(min(100, max(0, level))) if level >= 0 else 0.0
        if (
            level >= 0
            and animations_enabled()
            and self.isVisible()
            and prev_level != level
        ):
            start = float(min(100, max(0, prev_level))) if prev_level >= 0 else 0.0
            self._arc_anim.stop()
            self._arc_anim.setStartValue(start)
            self._arc_anim.setEndValue(target)
            self._arc_anim.start()
        else:
            self._arc_anim.stop()
            self._anim_level = target
            self.update()

    def _get_level_color(self, level: int) -> QColor:
        if level <= 15:
            return QColor(COLOR_ACCENT_RED)
        if level <= 35:
            return QColor(COLOR_ACCENT_YELLOW)
        if level <= 70:
            return QColor(self._accent)
        return QColor(COLOR_ACCENT_GREEN)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.dial_size
        rect = QRectF(12, 12, w - 24, w - 24)
        thickness = 9

        # Track arc (270 deg)
        track_pen = QPen(QColor(self._track), thickness)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        start_angle = 225 * 16
        span_angle = -270 * 16
        painter.drawArc(rect, start_angle, span_angle)

        # Glow + Active Arc
        if self.level >= 0:
            pct = min(100.0, max(0.0, self._anim_level))
            active_span = int(-270 * 16 * (pct / 100.0))
            level_color = self._get_level_color(int(round(pct)))

            glow_col = QColor(level_color)
            glow_col.setAlpha(45)
            glow_pen = QPen(glow_col, thickness + 6)
            glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(glow_pen)
            painter.drawArc(rect, start_angle, active_span)

            grad = QLinearGradient(0, w, w, 0)
            grad.setColorAt(0.0, QColor(self._accent))
            grad.setColorAt(1.0, level_color)
            fg_pen = QPen(grad, thickness)
            fg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(fg_pen)
            painter.drawArc(rect, start_angle, active_span)

        # Center percentage text
        painter.setPen(QColor(self._text_primary))
        font = QFont()
        font.setPixelSize(22 if w >= 120 else 15)
        font.setBold(True)
        painter.setFont(font)

        if self.level >= 0:
            shown = int(round(self._anim_level)) if self._arc_anim.state() == QVariantAnimation.State.Running else self.level
            text = f"{shown}%" + (" ⚡" if self.charging else "")
        else:
            text = "──"

        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        # Caption
        painter.setPen(QColor(self._text_secondary))
        lbl_font = QFont()
        lbl_font.setPixelSize(10)
        lbl_font.setBold(True)
        painter.setFont(lbl_font)
        lbl_rect = QRectF(0, w - 4, w, 24)
        painter.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, self.label)
        painter.end()


class BatteryGaugeWidget(SpotlightCardFrame):
    """Battery status panel switching automatically between Single and TWS Trio rings."""

    def __init__(self, parent=None):
        super().__init__(radius=18, parent=parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(18, 16, 18, 16)
        self._main_layout.setSpacing(10)

        title_box = QHBoxLayout()
        self.title_lbl = QLabel("POWER & BATTERY")
        self.title_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px;"
        )
        title_box.addWidget(self.title_lbl)
        title_box.addStretch()

        self.status_lbl = QLabel("Ready")
        self.status_lbl.setStyleSheet(f"font-size: 11px; font-weight: 600; color: {COLOR_TEXT_SECONDARY};")
        title_box.addWidget(self.status_lbl)
        self._main_layout.addLayout(title_box)

        self.dials_layout = QHBoxLayout()
        self.dials_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dials_layout.setSpacing(22)
        self._main_layout.addLayout(self.dials_layout)

        self.single_dial = CircularDial(label="HEADSET", size=136)
        self.dials_layout.addWidget(self.single_dial)

        self.dial_left = CircularDial(label="LEFT", size=96)
        self.dial_right = CircularDial(label="RIGHT", size=96)
        self.dial_case = CircularDial(label="CASE", size=96)

        self.dial_left.hide()
        self.dial_right.hide()
        self.dial_case.hide()

        self.dials_layout.addWidget(self.dial_left)
        self.dials_layout.addWidget(self.dial_right)
        self.dials_layout.addWidget(self.dial_case)
        self._main_layout.addStretch()

    def apply_palette(self, pal: SidebarPalette):
        self.apply_spotlight_palette(pal)
        self.title_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {pal.text_muted}; letter-spacing: 1px;"
        )
        self.status_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {pal.text_secondary};"
        )
        for dial in (self.single_dial, self.dial_left, self.dial_right, self.dial_case):
            dial.set_palette(pal)

    def update_from_state(self, state):
        is_tws = state.shows_tws_trio

        if is_tws:
            self.single_dial.hide()
            self.dial_left.show()
            self.dial_right.show()
            self.dial_case.show()

            self.dial_left.set_state(state.battery_left)
            self.dial_right.set_state(state.battery_right)
            self.dial_case.set_state(state.battery_case)

            if state.battery_left >= 0 or state.battery_right >= 0:
                self.status_lbl.setText("TWS Earbuds Online")
            else:
                self.status_lbl.setText("Connecting...")
        else:
            self.dial_left.hide()
            self.dial_right.hide()
            self.dial_case.hide()
            self.single_dial.show()
            self.single_dial.label = SINGLE_DIAL_LABELS.get(state.profile.category, "BATTERY")

            self.single_dial.set_state(state.battery_level)
            if state.battery_level >= 0:
                self.status_lbl.setText(f"Active ({state.battery_level}%)")
            else:
                self.status_lbl.setText("Awaiting Telemetry")
