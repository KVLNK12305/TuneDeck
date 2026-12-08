"""
Fancy Custom-Painted Quick Settings Deck Controls for TuneDeck.

Visual design inspired by GNOME / Caelestia Quick Settings decks:
- BatteryPillButton: compact top-left [battery icon + %] capsule button
- DeckTrackSlider: circular icon button + sleek thin filled groove + crisp white thumb knob
- DeckPillTile: 2-column pill tile with optional split right chevron arrow (expandable drawers)
- BatteryRingWidget, InteractiveLevelBar, PresetCurvePill, DraggableActionTile: preserved helpers
- ActionDockContainer & IconCustomizerSheet: drag-reorder drop target & visual icon/label/subtitle picker
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEasingCurve, QMimeData, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..caelestia_theme import SidebarPalette
from ..icons import ICON_CATALOG, render_icon_pixmap, render_mini_eq_pixmap, resolve_icon_key
from .motion_ui import NumberFlowLabel

MIME_ACTION_REORDER = "application/x-tunedeck-action-id"


def _animations_enabled() -> bool:
    return QGuiApplication.platformName() != "offscreen"


def _blend_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * t)),
        int(round(c1.green() + (c2.green() - c1.green()) * t)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * t)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * t)),
    )


class BatteryPillButton(QFrame):
    """Top-left compact capsule pill showing [battery icon + %] matching GNOME Quick Settings."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._battery = -1
        self._connected = False
        self._pal = SidebarPalette()
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("deckUtilityPill")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 13, 0)
        lay.setSpacing(6)
        self._icon_lbl = QLabel()
        self._icon_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._icon_lbl)
        self._pct_lbl = NumberFlowLabel("--%")
        self._pct_lbl.setStyleSheet("font-size: 12px; font-weight: 700; background: transparent; border: none;")
        lay.addWidget(self._pct_lbl)
        self._refresh()

    def update_state(self, battery: int, connected: bool, pal: SidebarPalette, device_name: str = "") -> None:
        self._battery = battery
        self._connected = connected
        self._pal = pal
        status = f"{battery}%" if (connected and battery >= 0) else ("On" if connected else "Offline")
        if connected and battery >= 0:
            self._pct_lbl.set_number(float(battery), fmt="{:.0f}%")
        else:
            self._pct_lbl.set_number(None, fallback=status)
        if device_name:
            self.setToolTip(f"{device_name} ({status}) — click for Battery Health")
        self._refresh()

    def _refresh(self) -> None:
        if not self._connected:
            tint = self._pal.text_muted
        elif 0 <= self._battery <= 20:
            tint = self._pal.error
        elif 0 <= self._battery <= 50:
            tint = self._pal.warning
        else:
            tint = self._pal.success
        self._icon_lbl.setPixmap(render_icon_pixmap("battery", size=16, color_hex=tint))
        txt_col = self._pal.text_primary if self._connected else self._pal.text_muted
        self._pct_lbl.setStyleSheet(
            f"font-size: 12px; font-weight: 700; color: {txt_col}; background: transparent; border: none;"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class DeckTrackSlider(QFrame):
    """
    GNOME Quick Settings style slider row:
    [ 34x34 circular icon button ]  [ filled pill groove with circular white thumb knob ]
    """

    value_changed = Signal(int)
    value_committed = Signal(int)
    icon_clicked = Signal()
    customize_clicked = Signal()

    def __init__(
        self,
        label: str = "",
        icon: str = "volume",
        min_val: int = 0,
        max_val: int = 100,
        value: int = 60,
        unit: str = "%",
        action_id: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.action_id = action_id or ""
        self._label = label
        self._icon_key = resolve_icon_key(icon, self.action_id, label)
        self._min = min_val
        self._max = max(min_val + 1, max_val)
        self._value = max(self._min, min(self._max, value))
        self._display_value = float(self._value)
        self._unit = unit
        self._muted = False
        self._dragging = False
        self._customize_mode = False
        self._pal = SidebarPalette()

        self._knob_anim = QVariantAnimation(self)
        self._knob_anim.setDuration(120)
        self._knob_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._knob_anim.valueChanged.connect(self._on_knob_anim_step)

        self.setFixedHeight(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._update_tooltip()

    def _on_knob_anim_step(self, val) -> None:
        self._display_value = float(val)
        self.update()

    def _update_tooltip(self) -> None:
        base = self._label or "Level"
        state = "Muted" if self._muted else f"{self._value}{self._unit}"
        self.setToolTip(f"{base}: {state}")

    def set_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.update()

    def set_value(self, val: int, emit: bool = False, animate: Optional[bool] = None) -> None:
        clamped = max(self._min, min(self._max, int(val)))
        if clamped == self._value:
            return
        self._value = clamped
        self._update_tooltip()
        should_anim = (not self._dragging and not emit) if animate is None else bool(animate)
        if should_anim and _animations_enabled() and self.isVisible():
            self._knob_anim.stop()
            self._knob_anim.setStartValue(self._display_value)
            self._knob_anim.setEndValue(float(clamped))
            self._knob_anim.start()
        else:
            self._knob_anim.stop()
            self._display_value = float(clamped)
            self.update()
        if emit:
            self.value_changed.emit(self._value)

    def value(self) -> int:
        return self._value

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self._update_tooltip()
        self.update()

    def set_customize_mode(self, enabled: bool) -> None:
        self._customize_mode = enabled
        self.setCursor(Qt.CursorShape.OpenHandCursor if enabled else Qt.CursorShape.PointingHandCursor)
        self.update()

    def _track_bounds(self) -> tuple[float, float]:
        left_start = 46.0 if not (self._customize_mode and self.action_id) else 62.0
        right_end = float(self.width()) - 10.0
        return left_start, max(left_start + 20.0, right_end)

    def _x_to_val(self, x: float) -> int:
        x0, x1 = self._track_bounds()
        ratio = max(0.0, min(1.0, (x - x0) / (x1 - x0)))
        return int(round(self._min + ratio * (self._max - self._min)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._customize_mode and self.action_id:
                if pos.x() <= 22:
                    self._start_drag()
                else:
                    self.customize_clicked.emit()
                return
            if pos.x() <= 38:
                self.icon_clicked.emit()
                return
            self._dragging = True
            self.set_value(self._x_to_val(pos.x()), emit=True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self.set_value(self._x_to_val(event.position().x()), emit=True)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.value_committed.emit(self._value)
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._customize_mode:
            return
        delta = event.angleDelta().y()
        step = max(1, (self._max - self._min) // 25)
        self.set_value(self._value + (step if delta > 0 else -step), emit=True)
        self.value_committed.emit(self._value)
        event.accept()

    def _start_drag(self) -> None:
        if not self.action_id:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_ACTION_REORDER, self.action_id.encode("utf-8"))
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.MoveAction)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        h = float(self.height())
        cy = h / 2.0

        btn_x = 0.0
        if self._customize_mode and self.action_id:
            grip_pm = render_icon_pixmap("drag", size=14, color_hex=self._pal.accent)
            p.drawPixmap(QPointF(1.0, (h - 14) / 2.0), grip_pm)
            btn_x = 18.0

        # Circular icon button (34x34)
        btn_r = 17.0
        btn_rect = QRectF(btn_x, cy - btn_r, btn_r * 2, btn_r * 2)
        p.setPen(QPen(QColor(self._pal.accent), 1.3) if self._customize_mode else Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(self._pal.surface_alt)))
        p.drawEllipse(btn_rect)

        use_icon = "mute" if self._muted else self._icon_key
        icon_col = self._pal.text_muted if self._muted else self._pal.text_primary
        icon_pm = render_icon_pixmap(use_icon, size=17, color_hex=icon_col)
        p.drawPixmap(QPointF(btn_x + btn_r - 8.5, cy - 8.5), icon_pm)

        # Slim rounded track groove
        x0, x1 = self._track_bounds()
        track_w = x1 - x0
        track_h = 10.0
        track_rect = QRectF(x0, cy - track_h / 2.0, track_w, track_h)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(self._pal.surface_alt)))
        p.drawRoundedRect(track_rect, track_h / 2.0, track_h / 2.0)

        ratio = (self._display_value - self._min) / float(self._max - self._min)
        knob_cx = x0 + max(0.0, min(track_w, ratio * track_w))
        fill_w = max(track_h, knob_cx - x0)

        fill_col = QColor(self._pal.text_muted if self._muted else self._pal.accent)
        p.setBrush(QBrush(fill_col))
        p.drawRoundedRect(
            QRectF(x0, cy - track_h / 2.0, min(track_w, fill_w), track_h),
            track_h / 2.0,
            track_h / 2.0,
        )

        # Crisp circular thumb knob
        knob_r = 9.0
        shadow_col = QColor(0, 0, 0, 70)
        p.setBrush(QBrush(shadow_col))
        p.drawEllipse(QPointF(knob_cx, cy + 1.0), knob_r + 0.5, knob_r + 0.5)

        p.setBrush(QBrush(QColor("#FFFFFF")))
        p.setPen(QPen(fill_col, 1.2))
        p.drawEllipse(QPointF(knob_cx, cy), knob_r, knob_r)

        # Subtle floating % label only while dragging or in customize mode
        if self._dragging or self._customize_mode:
            tag = f"{self._label} · {self._value}{self._unit}" if self._customize_mode else f"{self._value}{self._unit}"
            font = QFont()
            font.setPixelSize(9)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(self._pal.text_secondary))
            p.drawText(QRectF(x0, 0, track_w, 12), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, tag)

        p.end()


class DeckPillTile(QFrame):
    """
    2-column GNOME Quick Settings style pill tile (52px tall, full capsule rounding).

    Supports:
    - Single button/toggle pill: [ icon   Title / Subtitle ]
    - Split expandable pill:     [ icon   Title / Subtitle  | -> ]
    - Customize mode drag-reorder + click-to-customize icon/label/subtitle
    """

    primary_clicked = Signal(str, object)   # (action_id, new_checked_or_None)
    arrow_clicked = Signal(str)             # action_id
    customize_requested = Signal(str)       # action_id

    def __init__(
        self,
        action_id: str,
        label: str,
        icon: str = "sparkles",
        subtitle: str = "",
        kind: str = "button",
        checked: bool = False,
        expandable: bool = False,
        customizable: bool = True,
        pal: Optional[SidebarPalette] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.action_id = action_id
        self._label = label
        self._subtitle = subtitle
        self._icon = icon
        self._kind = kind
        self._checked = bool(checked)
        self._expandable = expandable
        self._customizable = customizable
        self._customize_mode = False
        self._pal = pal or SidebarPalette()
        self._hovered = False
        self._hover_t = 0.0
        self._active_t = 1.0 if self._checked else 0.0
        self._drag_start_pos: Optional[QPointF] = None

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(120)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_step)

        self._active_anim = QVariantAnimation(self)
        self._active_anim.setDuration(160)
        self._active_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._active_anim.valueChanged.connect(self._on_active_step)

        self.setFixedHeight(52)
        self.setMinimumWidth(152)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def _on_hover_step(self, val) -> None:
        self._hover_t = float(val)
        self.update()

    def _on_active_step(self, val) -> None:
        self._active_t = float(val)
        self.update()

    def _animate_active(self, target_active: bool) -> None:
        end = 1.0 if target_active else 0.0
        if _animations_enabled() and self.isVisible():
            self._active_anim.stop()
            self._active_anim.setStartValue(self._active_t)
            self._active_anim.setEndValue(end)
            self._active_anim.start()
        else:
            self._active_anim.stop()
            self._active_t = end

    def set_meta(
        self,
        *,
        label: Optional[str] = None,
        subtitle: Optional[str] = None,
        icon: Optional[str] = None,
        checked: Optional[bool] = None,
        pal: Optional[SidebarPalette] = None,
    ) -> None:
        if label is not None:
            self._label = label
        if subtitle is not None:
            self._subtitle = subtitle
        if icon is not None:
            self._icon = icon
        if checked is not None:
            self._checked = bool(checked)
            self._animate_active(self._checked and not self._customize_mode)
        if pal is not None:
            self._pal = pal
        self.update()

    def set_customize_mode(self, enabled: bool) -> None:
        self._customize_mode = enabled and self._customizable
        self.setCursor(Qt.CursorShape.OpenHandCursor if self._customize_mode else Qt.CursorShape.PointingHandCursor)
        self._animate_active(self._checked and not self._customize_mode)
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        if _animations_enabled() and self.isVisible():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        else:
            self._hover_t = 1.0
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        if _animations_enabled() and self.isVisible():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        else:
            self._hover_t = 0.0
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._customize_mode and self._drag_start_pos is not None:
            if (event.position() - self._drag_start_pos).manhattanLength() >= 6:
                self._drag_start_pos = None
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(MIME_ACTION_REORDER, self.action_id.encode("utf-8"))
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.MoveAction)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start_pos is not None:
            pos = event.position()
            self._drag_start_pos = None

            if self._customize_mode:
                self.customize_requested.emit(self.action_id)
                return

            if self._expandable and pos.x() >= self.width() - 36:
                self.arrow_clicked.emit(self.action_id)
                return

            if self._kind == "toggle":
                self._checked = not self._checked
                self._animate_active(self._checked)
                self.update()
                self.primary_clicked.emit(self.action_id, self._checked)
            else:
                self.primary_clicked.emit(self.action_id, None)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = h / 2.0 - 2.0  # Sleek capsule pill

        active = self._checked and not self._customize_mode
        base_bg = _blend_color(QColor(self._pal.surface_alt), QColor(self._pal.hover), self._hover_t)
        active_t = 0.0 if self._customize_mode else self._active_t
        bg_col = _blend_color(base_bg, QColor(self._pal.accent), active_t)
        fg_hex = self._pal.accent_text if active_t >= 0.5 else self._pal.text_primary
        sub_hex = self._pal.accent_text if active_t >= 0.5 else self._pal.text_secondary

        if self._customize_mode:
            pen = QPen(QColor(self._pal.accent), 1.4, Qt.PenStyle.DashLine)
        elif self._hover_t > 0.05 and active_t < 0.5:
            hover_border = QColor(self._pal.accent)
            hover_border.setAlpha(int(round(255 * self._hover_t)))
            pen = QPen(hover_border, 1.0)
        else:
            pen = Qt.PenStyle.NoPen

        p.setPen(pen)
        p.setBrush(QBrush(bg_col))
        p.drawRoundedRect(rect, radius, radius)

        # Left icon
        icon_key = resolve_icon_key(self._icon, self.action_id, self._label)
        icon_pm = render_icon_pixmap(icon_key, size=18, color_hex=fg_hex)
        p.drawPixmap(QPointF(15.0, (h - 18.0) / 2.0), icon_pm)

        # Text column bounds
        text_x = 40.0
        text_right = (w - 40.0) if (self._expandable and not self._customize_mode) else (w - 14.0)
        text_w = max(20.0, text_right - text_x)

        title_font = QFont()
        title_font.setPixelSize(12)
        title_font.setBold(True)
        p.setFont(title_font)
        p.setPen(QColor(fg_hex))

        if self._subtitle:
            p.drawText(
                QRectF(text_x, 9.0, text_w, 18.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._label,
            )
            sub_font = QFont()
            sub_font.setPixelSize(10)
            p.setFont(sub_font)
            sub_col = QColor(sub_hex)
            if active:
                sub_col.setAlpha(215)
            p.setPen(sub_col)
            p.drawText(
                QRectF(text_x, 26.0, text_w, 16.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._subtitle,
            )
        else:
            p.drawText(
                QRectF(text_x, 0.0, text_w, h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                self._label,
            )

        # Right split divider + chevron or Customize edit cue
        if self._customize_mode:
            edit_pm = render_icon_pixmap("customize", size=13, color_hex=self._pal.accent)
            p.drawPixmap(QPointF(w - 24.0, (h - 13.0) / 2.0), edit_pm)
        elif self._expandable:
            div_col = QColor(fg_hex)
            div_col.setAlpha(45)
            p.setPen(QPen(div_col, 1.0))
            div_x = w - 36.0
            p.drawLine(QPointF(div_x, 8.0), QPointF(div_x, h - 8.0))
            arr_pm = render_icon_pixmap("arrow_right", size=14, color_hex=fg_hex)
            p.drawPixmap(QPointF(div_x + 11.0, (h - 14.0) / 2.0), arr_pm)

        p.end()


# ── Preserved / Shared Helper Controls ────────────────────────────────────────

InteractiveLevelBar = DeckTrackSlider


class BatteryRingWidget(QWidget):
    """Compact circular arc gauge displaying battery percentage inside a glowing ring."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 40)
        self._battery = -1
        self._connected = False
        self._pal = SidebarPalette()

    def update_state(self, battery: int, connected: bool, pal: SidebarPalette) -> None:
        self._battery = battery
        self._connected = connected
        self._pal = pal
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(4.0, 4.0, self.width() - 8.0, self.height() - 8.0)

        if not self._connected:
            arc_col = QColor(self._pal.text_muted)
        elif 0 <= self._battery <= 20:
            arc_col = QColor(self._pal.error)
        elif 0 <= self._battery <= 50:
            arc_col = QColor(self._pal.warning)
        else:
            arc_col = QColor(self._pal.success if self._battery >= 80 else self._pal.accent)

        track_col = QColor(self._pal.border)
        track_col.setAlpha(170)
        p.setPen(QPen(track_col, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, 0, 360 * 16)

        pct = 100 if (self._connected and self._battery < 0) else max(0, min(100, self._battery))
        if self._connected and pct > 0:
            p.setPen(QPen(arc_col, 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(rect, 90 * 16, int(-(pct / 100.0) * 360 * 16))

        txt = f"{self._battery}" if (self._connected and self._battery >= 0) else ("OK" if self._connected else "--")
        font = QFont()
        font.setPixelSize(11 if len(txt) <= 2 else 10)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(self._pal.text_primary if self._connected else self._pal.text_muted))
        p.drawText(QRectF(0, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignCenter, txt)
        p.end()


class PresetCurvePill(QFrame):
    """Clickable EQ Preset pill painting a mini spline curve preview."""

    clicked = Signal(object)

    def __init__(self, preset, parent=None):
        super().__init__(parent)
        self.preset = preset
        self._active = False
        self._pal = SidebarPalette()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("presetPill")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setToolTip(f"{preset.name} · Headroom trim: {preset.headroom_db:.1f} dB")
        self.setMinimumHeight(46)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(10)

        self._curve_lbl = QLabel()
        self._curve_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._curve_lbl)

        self._name_lbl = QLabel(preset.name)
        lay.addWidget(self._name_lbl, stretch=1)

        self._trim_lbl = QLabel(f"{preset.headroom_db:.1f} dB")
        lay.addWidget(self._trim_lbl)
        self._refresh()

    def set_state(self, active: bool, pal: SidebarPalette) -> None:
        self._active = active
        self._pal = pal
        self.setObjectName("presetPillActive" if active else "presetPill")
        self.style().unpolish(self)
        self.style().polish(self)
        self._refresh()

    def _refresh(self) -> None:
        col = self._pal.accent_text if self._active else self._pal.accent
        pm = render_mini_eq_pixmap(self.preset.bands, width=66, height=20, accent_hex=col)
        self._curve_lbl.setPixmap(pm)
        txt_col = self._pal.accent_text if self._active else self._pal.text_primary
        sub_col = self._pal.accent_text if self._active else self._pal.text_muted
        self._name_lbl.setStyleSheet(
            f"font-size: 12px; font-weight: 700; color: {txt_col}; background: transparent; border: none;"
        )
        self._trim_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 600; color: {sub_col}; background: transparent; border: none;"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.preset)
        super().mousePressEvent(event)


class ActionDockContainer(QWidget):
    """Transparent drop-aware layout container for drag-reordering Quick Settings pills/sliders."""

    reordered = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._customize_mode = False

    def set_customize_mode(self, enabled: bool) -> None:
        self._customize_mode = enabled

    def dragEnterEvent(self, event):
        if self._customize_mode and event.mimeData().hasFormat(MIME_ACTION_REORDER):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._customize_mode and event.mimeData().hasFormat(MIME_ACTION_REORDER):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not (self._customize_mode and event.mimeData().hasFormat(MIME_ACTION_REORDER)):
            event.ignore()
            return
        dragged_id = bytes(event.mimeData().data(MIME_ACTION_REORDER)).decode("utf-8", errors="ignore")
        pos = event.position().toPoint()
        target = self.childAt(pos)
        while target is not None and not getattr(target, "action_id", ""):
            target = target.parentWidget()
        target_id = getattr(target, "action_id", "") if target is not None else ""
        if dragged_id and target_id and dragged_id != target_id:
            self.reordered.emit(dragged_id, target_id)
        event.acceptProposedAction()


class IconCustomizerSheet(QWidget):
    """Inline sub-page to customize a tile/slider's icon, title, subtitle, and visibility."""

    saved = Signal(str, str, str, str, bool)  # (action_id, new_icon, new_label, new_subtitle, hidden)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._action_id = ""
        self._selected_icon = "sparkles"
        self._hidden = False
        self._pal = SidebarPalette()
        self._icon_btns: dict[str, QPushButton] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        self._btn_back = QPushButton()
        self._btn_back.setFixedSize(30, 30)
        self._btn_back.setObjectName("circleIconBtn")
        self._btn_back.clicked.connect(self.cancelled.emit)
        hdr.addWidget(self._btn_back)

        self._title = QLabel("Customize Control")
        self._title.setStyleSheet("font-size: 12px; font-weight: 700;")
        hdr.addWidget(self._title, stretch=1)

        self._btn_hide = QPushButton("Visible")
        self._btn_hide.setCheckable(True)
        self._btn_hide.toggled.connect(self._on_hide_toggled)
        self._btn_hide.setFixedHeight(26)
        hdr.addWidget(self._btn_hide)
        lay.addLayout(hdr)

        self._label_edit = QLineEdit()
        self._label_edit.setPlaceholderText("Title (e.g. Focus Mode)…")
        lay.addWidget(self._label_edit)

        self._subtitle_edit = QLineEdit()
        self._subtitle_edit.setPlaceholderText("Subtitle (optional, e.g. ANC · 60%)…")
        lay.addWidget(self._subtitle_edit)

        grid = QGridLayout()
        grid.setSpacing(5)
        for idx, (icon_key, tip) in enumerate(ICON_CATALOG):
            b = QPushButton()
            b.setFixedSize(34, 30)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=icon_key: self._pick_icon(k))
            self._icon_btns[icon_key] = b
            grid.addWidget(b, idx // 8, idx % 8)
        lay.addLayout(grid)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.cancelled.emit)
        btns.addWidget(btn_cancel)
        btn_save = QPushButton("Save")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._on_save)
        btns.addWidget(btn_save)
        lay.addLayout(btns)

    def _on_hide_toggled(self, checked: bool) -> None:
        self._hidden = checked
        self._btn_hide.setText("Hidden" if checked else "Visible")

    def _pick_icon(self, key: str) -> None:
        self._selected_icon = key
        for k, btn in self._icon_btns.items():
            btn.blockSignals(True)
            btn.setChecked(k == key)
            btn.blockSignals(False)

    def open_for(self, action, pal: SidebarPalette) -> None:
        self._action_id = action.id
        self._pal = pal
        self._selected_icon = resolve_icon_key(action.icon, action.id, action.label)
        self._hidden = bool(getattr(action, "hidden", False))
        self._label_edit.setText(action.label)
        self._subtitle_edit.setText(getattr(action, "subtitle", "") or "")
        self._btn_hide.blockSignals(True)
        self._btn_hide.setChecked(self._hidden)
        self._btn_hide.setText("Hidden" if self._hidden else "Visible")
        self._btn_hide.blockSignals(False)
        self._btn_back.setIcon(render_icon_pixmap("arrow_left", size=14, color_hex=pal.text_primary))

        for key, btn in self._icon_btns.items():
            btn.setIcon(render_icon_pixmap(key, size=16, color_hex=pal.text_primary))
            btn.setChecked(key == self._selected_icon)

    def _on_save(self) -> None:
        self.saved.emit(
            self._action_id,
            self._selected_icon,
            self._label_edit.text().strip() or self._action_id,
            self._subtitle_edit.text().strip(),
            self._hidden,
        )
