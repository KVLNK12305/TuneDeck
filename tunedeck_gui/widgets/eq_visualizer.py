"""
Interactive Multi-Band Graphic Equalizer with Direct-Manipulation Spline Canvas.

Users can drag frequency nodes directly on the live spline response curve, scroll
over nodes for 1 dB fine steps, double-click nodes to zero them, drag sliders,
or apply JBL / Lua custom presets with live digital headroom trim feedback.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from jblpc.dsp import calculate_preamp_headroom
from jblpc.models import EQType
from jblpc.protocol import EQPreset, EQ_PRESET_NAMES

from ..theme import (
    COLOR_ACCENT_YELLOW,
    COLOR_BG_DARK,
    COLOR_BORDER,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)

FREQ_LABELS_10 = ["32", "64", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
FREQ_LABELS_5 = ["100", "300", "1k", "3k", "8k"]
FREQ_LABELS_3 = ["Bass", "Mid", "Treble"]

PRESET_BANDS = {
    EQPreset.FLAT: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    EQPreset.BASS: [6, 5, 4, 2, 0, 0, 0, 1, 2, 2],
    EQPreset.CLUB: [4, 3, 1, 0, 0, 2, 3, 4, 3, 2],
    EQPreset.VOCAL: [-2, -1, 0, 2, 4, 5, 4, 2, 0, -1],
    EQPreset.JAZZ: [3, 2, 1, 2, -1, -1, 0, 1, 2, 3],
}


class SplineCurveVisualizer(QWidget):
    """Interactive cubic bezier audio response canvas with draggable node handles."""

    node_changed = Signal(int, int)  # (band_idx, new_gain_db)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(156)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.band_gains: list[int] = [0] * 10
        self.freq_labels: list[str] = list(FREQ_LABELS_10)
        self._bg_color = COLOR_BG_DARK
        self._accent_color = COLOR_JBL_ORANGE
        self._border_color = COLOR_BORDER
        self._muted_color = COLOR_TEXT_MUTED
        self._hover_idx: int = -1
        self._drag_idx: int = -1

    def apply_palette(
        self,
        accent: str,
        bg_dark: str,
        border: str = COLOR_BORDER,
        muted: str = COLOR_TEXT_MUTED,
    ):
        self._accent_color = accent
        self._bg_color = bg_dark
        self._border_color = border
        self._muted_color = muted
        self.update()

    def set_gains(self, gains: list[int], freq_labels: Optional[list[str]] = None):
        self.band_gains = list(gains)
        if freq_labels is not None:
            self.freq_labels = list(freq_labels)
        self.update()

    def _compute_points(self) -> list[QPointF]:
        w = float(self.width())
        h = float(self.height())
        n = len(self.band_gains)
        if n < 2:
            return []
        margin_x = 34.0
        usable_w = max(20.0, w - margin_x * 2)
        step_x = usable_w / (n - 1)
        pad_top, pad_bot = 18.0, 24.0
        usable_h = max(20.0, h - pad_top - pad_bot)

        pts: list[QPointF] = []
        for i, gain in enumerate(self.band_gains):
            x = margin_x + i * step_x
            norm = (max(-12, min(12, gain)) + 12.0) / 24.0
            y = (h - pad_bot) - norm * usable_h
            pts.append(QPointF(x, y))
        return pts

    def _y_to_gain(self, y: float) -> int:
        h = float(self.height())
        pad_top, pad_bot = 18.0, 24.0
        usable_h = max(20.0, h - pad_top - pad_bot)
        norm = ((h - pad_bot) - y) / usable_h
        gain = int(round(norm * 24.0 - 12.0))
        return max(-12, min(12, gain))

    def _nearest_index(self, pos: QPointF) -> int:
        pts = self._compute_points()
        if not pts:
            return -1
        best_i = min(range(len(pts)), key=lambda i: abs(pts[i].x() - pos.x()))
        return best_i

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._nearest_index(event.position())
            if idx >= 0:
                self._drag_idx = idx
                self._hover_idx = idx
                gain = self._y_to_gain(event.position().y())
                if gain != self.band_gains[idx]:
                    self.band_gains[idx] = gain
                    self.node_changed.emit(idx, gain)
                self.update()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._nearest_index(event.position())
            if idx >= 0:
                self.band_gains[idx] = 0
                self.node_changed.emit(idx, 0)
                self.update()
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_idx >= 0:
            gain = self._y_to_gain(pos.y())
            if gain != self.band_gains[self._drag_idx]:
                self.band_gains[self._drag_idx] = gain
                self.node_changed.emit(self._drag_idx, gain)
                self.update()
        else:
            nxt = self._nearest_index(pos)
            if nxt != self._hover_idx:
                self._hover_idx = nxt
                self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_idx >= 0:
            self._drag_idx = -1
            self.update()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self._hover_idx = -1
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        idx = self._nearest_index(event.position())
        if idx >= 0:
            step = 1 if event.angleDelta().y() > 0 else -1
            new_g = max(-12, min(12, self.band_gains[idx] + step))
            if new_g != self.band_gains[idx]:
                self.band_gains[idx] = new_g
                self.node_changed.emit(idx, new_g)
                self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = float(self.width()), float(self.height())
        pts = self._compute_points()
        if len(pts) < 2:
            painter.end()
            return

        # Rounded recessed canvas container
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 12.0, 12.0)
        painter.fillPath(bg_path, QColor(self._bg_color))
        painter.setPen(QPen(QColor(self._border_color), 1.0))
        painter.drawPath(bg_path)

        # Horizontal dB grid lines (+6, 0, -6 dB)
        pad_top, pad_bot = 18.0, 24.0
        usable_h = h - pad_top - pad_bot
        db_font = QFont()
        db_font.setPixelSize(9)
        painter.setFont(db_font)
        for db_val in (6, 0, -6):
            norm = (db_val + 12.0) / 24.0
            y = (h - pad_bot) - norm * usable_h
            pen_col = QColor(self._muted_color)
            pen_col.setAlpha(95 if db_val == 0 else 45)
            style = Qt.PenStyle.SolidLine if db_val == 0 else Qt.PenStyle.DashLine
            painter.setPen(QPen(pen_col, 1.0, style))
            painter.drawLine(QPointF(26.0, y), QPointF(w - 10.0, y))
            lbl_col = QColor(self._muted_color)
            lbl_col.setAlpha(180)
            painter.setPen(lbl_col)
            txt = f"{db_val:+d}" if db_val != 0 else "0"
            painter.drawText(QRectF(4.0, y - 7.0, 20.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, txt)

        # Subtle vertical band guides & bottom frequency labels
        for i, pt in enumerate(pts):
            vcol = QColor(self._muted_color)
            vcol.setAlpha(28)
            painter.setPen(QPen(vcol, 1.0))
            painter.drawLine(QPointF(pt.x(), pad_top), QPointF(pt.x(), h - pad_bot))

            if i < len(self.freq_labels):
                fcol = QColor(self._accent_color if i in (self._hover_idx, self._drag_idx) else self._muted_color)
                painter.setPen(fcol)
                painter.drawText(
                    QRectF(pt.x() - 18.0, h - 20.0, 36.0, 16.0),
                    Qt.AlignmentFlag.AlignCenter,
                    self.freq_labels[i].replace("Hz", ""),
                )

        # Smooth Catmull-Rom Cubic Bezier spline
        curve_path = QPainterPath()
        curve_path.moveTo(pts[0])
        for i in range(len(pts) - 1):
            p0 = pts[max(0, i - 1)]
            p1 = pts[i]
            p2 = pts[i + 1]
            p3 = pts[min(len(pts) - 1, i + 2)]
            c1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6.0, p1.y() + (p2.y() - p0.y()) / 6.0)
            c2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6.0, p2.y() - (p3.y() - p1.y()) / 6.0)
            curve_path.cubicTo(c1, c2, p2)

        # Gradient fill under curve
        accent_q = QColor(self._accent_color)
        fill_path = QPainterPath(curve_path)
        fill_path.lineTo(pts[-1].x(), h - pad_bot)
        fill_path.lineTo(pts[0].x(), h - pad_bot)
        fill_path.closeSubpath()

        gradient = QLinearGradient(0, pad_top, 0, h - pad_bot)
        gradient.setColorAt(0.0, QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 110))
        gradient.setColorAt(0.75, QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 22))
        gradient.setColorAt(1.0, QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 0))
        painter.fillPath(fill_path, QBrush(gradient))

        # Soft outer glow stroke + sharp core stroke
        glow_pen = QPen(QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 55), 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.strokePath(curve_path, glow_pen)
        line_pen = QPen(accent_q, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.strokePath(curve_path, line_pen)

        # Interactive node dots + active halo + floating dB readout
        active_idx = self._drag_idx if self._drag_idx >= 0 else self._hover_idx
        for i, pt in enumerate(pts):
            is_act = i == active_idx
            if is_act:
                halo = QColor(accent_q)
                halo.setAlpha(65)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(halo))
                painter.drawEllipse(pt, 10.5, 10.5)

            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.setPen(QPen(accent_q, 2.5 if is_act else 2.0))
            painter.drawEllipse(pt, 5.2 if is_act else 4.0, 5.2 if is_act else 4.0)

        if 0 <= active_idx < len(pts):
            pt = pts[active_idx]
            g = self.band_gains[active_idx]
            fl = self.freq_labels[active_idx] if active_idx < len(self.freq_labels) else f"B{active_idx+1}"
            tag = f"{fl}: {g:+d} dB"
            box_w = 74.0
            bx = max(6.0, min(w - box_w - 6.0, pt.x() - box_w / 2.0))
            by = max(4.0, pt.y() - 28.0) if pt.y() > 34 else pt.y() + 12.0
            pill_rect = QRectF(bx, by, box_w, 19.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(accent_q))
            painter.drawRoundedRect(pill_rect, 7.0, 7.0)
            tfont = QFont()
            tfont.setPixelSize(10)
            tfont.setBold(True)
            painter.setFont(tfont)
            painter.setPen(QColor("#131317" if accent_q.lightness() > 140 else "#FFFFFF"))
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, tag)

        painter.end()


class EqualizerWidget(QWidget):
    """Equalizer studio panel with draggable response curve, band faders, headroom trim, and presets."""

    band_adjusted = Signal(int, int)       # band_index, gain_db
    bands_batch_set = Signal(list)         # list[int]
    preset_selected = Signal(object)       # EQPreset
    save_requested = Signal()              # save to config

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._accent = COLOR_JBL_ORANGE
        self._text_secondary = COLOR_TEXT_SECONDARY
        self._text_muted = COLOR_TEXT_MUTED

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(18, 16, 18, 16)
        self._layout.setSpacing(12)

        # Header Bar: Title + Drag hint + Digital Headroom Pill + Active Preset Pill
        header_box = QHBoxLayout()
        header_box.setSpacing(8)
        self.title_lbl = QLabel("GRAPHIC EQUALIZER")
        self.title_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px;"
        )
        header_box.addWidget(self.title_lbl)

        hint_lbl = QLabel("· Drag curve nodes or sliders (double-click resets)")
        hint_lbl.setStyleSheet(f"font-size: 10px; color: {COLOR_TEXT_MUTED};")
        header_box.addWidget(hint_lbl)
        header_box.addStretch()

        self.headroom_badge = QLabel("Trim: 0.0 dB")
        self.headroom_badge.setToolTip("Automatic digital preamp headroom trim to prevent clipping")
        self.headroom_badge.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_SECONDARY}; padding: 3px 9px; "
            f"border-radius: 9px; background-color: rgba(255,255,255,0.05);"
        )
        header_box.addWidget(self.headroom_badge)

        self.preset_badge = QLabel("Flat")
        self.preset_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {COLOR_JBL_ORANGE}; padding: 3px 10px; "
            f"border-radius: 9px; background-color: rgba(255, 102, 0, 0.14);"
        )
        header_box.addWidget(self.preset_badge)
        self._layout.addLayout(header_box)

        # Draggable Spline Canvas
        self.visualizer = SplineCurveVisualizer()
        self.visualizer.node_changed.connect(self._on_canvas_node_changed)
        self._layout.addWidget(self.visualizer)

        # Sliders container
        self.sliders_frame = QFrame()
        self.sliders_layout = QHBoxLayout(self.sliders_frame)
        self.sliders_layout.setContentsMargins(6, 4, 6, 2)
        self.sliders_layout.setSpacing(6)
        self._layout.addWidget(self.sliders_frame)

        self.sliders: list[QSlider] = []
        self.gain_labels: list[QLabel] = []
        self.freq_labels: list[QLabel] = []
        self.col_widgets: list[QWidget] = []

        for i in range(10):
            col_widget = QWidget()
            col = QVBoxLayout(col_widget)
            col.setContentsMargins(0, 0, 0, 0)
            col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.setSpacing(4)

            gain_lbl = QLabel("0")
            gain_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            gain_lbl.setStyleSheet(f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_SECONDARY};")
            col.addWidget(gain_lbl)
            self.gain_labels.append(gain_lbl)

            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-12, 12)
            slider.setValue(0)
            slider.setFixedHeight(105)
            slider.setCursor(Qt.CursorShape.PointingHandCursor)
            slider.valueChanged.connect(lambda val, idx=i: self._on_slider_moved(idx, val))
            col.addWidget(slider, alignment=Qt.AlignmentFlag.AlignCenter)
            self.sliders.append(slider)

            freq_lbl = QLabel(FREQ_LABELS_10[i])
            freq_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            freq_lbl.setStyleSheet(f"font-size: 10px; font-weight: 600; color: {COLOR_TEXT_MUTED};")
            col.addWidget(freq_lbl)
            self.freq_labels.append(freq_lbl)

            self.sliders_layout.addWidget(col_widget, stretch=1)
            self.col_widgets.append(col_widget)

        # Presets + Utility Actions Row
        preset_box = QHBoxLayout()
        preset_box.setSpacing(6)
        self._layout.addLayout(preset_box)

        presets = [
            (EQPreset.FLAT, "Flat"),
            (EQPreset.BASS, "Bass Boost"),
            (EQPreset.CLUB, "Club"),
            (EQPreset.VOCAL, "Vocal"),
            (EQPreset.JAZZ, "Jazz"),
        ]

        self.preset_buttons: dict[EQPreset, QPushButton] = {}
        for preset, name in presets:
            btn = QPushButton(name)
            btn.setObjectName("segmentedItem")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, p=preset: self._on_preset_click(p))
            preset_box.addWidget(btn)
            self.preset_buttons[preset] = btn

        # Custom Lua presets slot (populated dynamically by MainWindow if present)
        self._lua_preset_box = QHBoxLayout()
        self._lua_preset_box.setSpacing(6)
        self._lua_preset_buttons: list[tuple[str, QPushButton]] = []
        preset_box.addLayout(self._lua_preset_box)
        preset_box.addStretch()

        self.reset_btn = QPushButton("Flatten")
        self.reset_btn.setObjectName("subtlePill")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setToolTip("Reset all bands to 0 dB")
        self.reset_btn.clicked.connect(lambda: self._on_preset_click(EQPreset.FLAT))
        preset_box.addWidget(self.reset_btn)

        save_keys = QKeySequence(QKeySequence.StandardKey.Save).toString(QKeySequence.SequenceFormat.NativeText)
        self.save_btn = QPushButton(f"Save Curve ({save_keys})" if save_keys else "Save Curve")
        self.save_btn.setObjectName("primaryButton")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self.save_requested.emit)
        preset_box.addWidget(self.save_btn)

        # Inline status notice
        self.eq_notice_lbl = QLabel("")
        self.eq_notice_lbl.setWordWrap(True)
        self.eq_notice_lbl.setVisible(False)
        self.eq_notice_lbl.setStyleSheet(f"font-size: 11px; color: {COLOR_ACCENT_YELLOW};")
        self._layout.addWidget(self.eq_notice_lbl)

        self._current_band_count = 10
        self._is_updating_ui = False

    @property
    def current_bands(self) -> list[int]:
        return [s.value() for s in self.sliders[:self._current_band_count]]

    def set_lua_presets(self, lua_presets: list, on_apply) -> None:
        """Render custom Lua presets cleanly right inside the preset bar."""
        while self._lua_preset_box.count():
            item = self._lua_preset_box.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self._lua_preset_buttons.clear()
        for lp in lua_presets:
            btn = QPushButton(lp.name)
            btn.setObjectName("segmentedItem")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"Lua preset · Headroom trim: {lp.headroom_db:.1f} dB")
            btn.clicked.connect(lambda _=False, p=lp: self._apply_custom_curve(p.name, p.bands, on_apply))
            self._lua_preset_box.addWidget(btn)
            self._lua_preset_buttons.append((lp.name, btn))

    def _highlight_preset_buttons(self, active_factory: Optional[EQPreset] = None, active_lua_name: Optional[str] = None) -> None:
        for preset, btn in self.preset_buttons.items():
            btn.setObjectName("segmentedItemSelected" if preset == active_factory else "segmentedItem")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        for name, btn in self._lua_preset_buttons:
            btn.setObjectName("segmentedItemSelected" if name == active_lua_name else "segmentedItem")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _apply_custom_curve(self, name: str, bands: list[int], on_apply) -> None:
        trimmed = bands[:self._current_band_count]
        if len(trimmed) < self._current_band_count:
            trimmed = trimmed + [0] * (self._current_band_count - len(trimmed))
        self._is_updating_ui = True
        for i, val in enumerate(trimmed):
            self.sliders[i].setValue(val)
            self.gain_labels[i].setText(f"{val:+d}" if val != 0 else "0")
        self._update_visualizer_and_trim(trimmed)
        self.preset_badge.setText(name)
        self._highlight_preset_buttons(active_lua_name=name)
        self._is_updating_ui = False
        on_apply(trimmed)

    def set_notice(self, message: str, is_error: bool = False) -> None:
        if not message:
            self.eq_notice_lbl.setVisible(False)
            return
        col = "#FF3D57" if is_error else COLOR_ACCENT_YELLOW
        self.eq_notice_lbl.setStyleSheet(f"font-size: 11px; color: {col};")
        self.eq_notice_lbl.setText(message)
        self.eq_notice_lbl.setVisible(True)

    def apply_palette(
        self,
        accent: str,
        bg_dark: str,
        text_secondary: str,
        text_muted: str,
        border: str = COLOR_BORDER,
    ):
        self._accent = accent
        self._text_secondary = text_secondary
        self._text_muted = text_muted
        self.visualizer.apply_palette(accent, bg_dark, border=border, muted=text_muted)
        self.title_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {text_muted}; letter-spacing: 1px;"
        )
        ac = QColor(accent)
        self.preset_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {accent}; padding: 3px 10px; "
            f"border-radius: 9px; background-color: rgba({ac.red()}, {ac.green()}, {ac.blue()}, 36);"
        )
        for lbl in self.gain_labels:
            lbl.setStyleSheet(f"font-size: 10px; font-weight: 700; color: {text_secondary};")
        for flbl in self.freq_labels:
            flbl.setStyleSheet(f"font-size: 10px; font-weight: 600; color: {text_muted};")

    def _update_visualizer_and_trim(self, gains: list[int]) -> None:
        labels = [lbl.text() for lbl in self.freq_labels[:self._current_band_count]]
        self.visualizer.set_gains(gains, labels)
        trim = calculate_preamp_headroom(gains)
        self.headroom_badge.setText(f"Trim: {trim:.1f} dB")

    def _setup_sliders(self, count: int, labels: list[str]):
        self._current_band_count = count
        for i, col_widget in enumerate(self.col_widgets):
            if i < count:
                lbl_text = labels[i] if i < len(labels) else f"B{i+1}"
                self.freq_labels[i].setText(lbl_text)
                col_widget.show()
            else:
                col_widget.hide()

    def _on_canvas_node_changed(self, idx: int, value: int):
        if 0 <= idx < len(self.sliders):
            self.sliders[idx].setValue(value)

    def _on_slider_moved(self, idx: int, value: int):
        if self._is_updating_ui:
            return
        self.gain_labels[idx].setText(f"{value:+d}" if value != 0 else "0")
        self._update_visualizer_and_trim(self.current_bands)
        self.preset_badge.setText("Custom")
        self._highlight_preset_buttons()
        self.band_adjusted.emit(idx, value)

    def _on_preset_click(self, preset: EQPreset):
        bands = PRESET_BANDS.get(preset, [0] * 10)[:self._current_band_count]
        if len(bands) < self._current_band_count:
            bands = bands + [0] * (self._current_band_count - len(bands))
        self._is_updating_ui = True
        for i, val in enumerate(bands):
            if i < len(self.sliders):
                self.sliders[i].setValue(val)
                self.gain_labels[i].setText(f"{val:+d}" if val != 0 else "0")
        self._update_visualizer_and_trim(bands)
        self.preset_badge.setText(EQ_PRESET_NAMES.get(preset, "Custom"))
        self._highlight_preset_buttons(active_factory=preset)
        self._is_updating_ui = False
        self.preset_selected.emit(preset)

    def update_from_state(self, state):
        profile = state.profile
        if profile.eq_type == EQType.NONE:
            self.hide()
            return
        self.show()

        if any(s.isSliderDown() for s in self.sliders[:self._current_band_count]):
            return

        labels = profile.eq_band_frequencies or ["Bass", "Mid", "Treble"]
        band_count = len(labels)

        if self._current_band_count != band_count:
            self._setup_sliders(band_count, labels)

        self._is_updating_ui = True
        gains = state.eq_bands[:band_count]
        if len(gains) < band_count:
            gains.extend([0] * (band_count - len(gains)))

        for i, val in enumerate(gains):
            if i < len(self.sliders):
                self.sliders[i].setValue(val)
                self.gain_labels[i].setText(f"{val:+d}" if val != 0 else "0")

        self._update_visualizer_and_trim(gains)
        self.preset_badge.setText(state.eq_preset_name)
        self._highlight_preset_buttons(active_factory=state.eq_preset)
        self._is_updating_ui = False
