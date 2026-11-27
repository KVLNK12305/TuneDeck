"""
Fancy Custom-Painted Interactive Controls for TuneDeck Sidebar.

Includes:
- BatteryRingWidget: radial circular battery arc gauge with live charge tinting
- InteractiveLevelBar: tactile drag + click + scroll-wheel pill slider with vector icon & glow fill
- PresetCurvePill: clickable EQ preset card painting its own live spline response curve
- DraggableActionTile / DraggableActionSlider: reorderable quick controls with Customize mode drag handles
- IconCustomizerSheet: inline visual icon-grid & label editor that persists customizations cleanly
"""

from __future__ import annotations

import json
from typing import Optional

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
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

MIME_ACTION_REORDER = "application/x-tunedeck-action-id"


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

        # Ring color by charge / connection state
        if not self._connected:
            arc_col = QColor(self._pal.text_muted)
        elif 0 <= self._battery <= 20:
            arc_col = QColor(self._pal.error)
        elif 0 <= self._battery <= 50:
            arc_col = QColor(self._pal.warning)
        else:
            arc_col = QColor(self._pal.success if self._battery >= 80 else self._pal.accent)

        # Subtle backing track
        track_col = QColor(self._pal.border)
        track_col.setAlpha(170)
        p.setPen(QPen(track_col, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, 0, 360 * 16)

        pct = 100 if (self._connected and self._battery < 0) else max(0, min(100, self._battery))
        if self._connected and pct > 0:
            p.setPen(QPen(arc_col, 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(rect, 90 * 16, int(-(pct / 100.0) * 360 * 16))

        # Center percentage text
        txt = f"{self._battery}" if (self._connected and self._battery >= 0) else ("OK" if self._connected else "--")
        font = QFont()
        font.setPixelSize(11 if len(txt) <= 2 else 10)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(self._pal.text_primary if self._connected else self._pal.text_muted))
        p.drawText(QRectF(0, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignCenter, txt)
        p.end()


class InteractiveLevelBar(QFrame):
    """
    Custom-painted Material You capsule slider.

    Supports horizontal drag, click-to-jump, mouse-wheel step, optional left-icon click
    (e.g., Mute/Unmute), and optional drag-reorder handle in Customize mode.
    """

    value_changed = Signal(int)      # emitted live on drag/wheel
    value_committed = Signal(int)    # emitted on mouse release or wheel
    icon_clicked = Signal()          # emitted when clicking the left icon zone
    customize_clicked = Signal()     # emitted when clicking gear/icon in Customize mode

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
        self._unit = unit
        self._muted = False
        self._dragging = False
        self._customize_mode = False
        self._pal = SidebarPalette()

        self.setFixedHeight(40)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def set_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.update()

    def set_value(self, val: int, emit: bool = False) -> None:
        clamped = max(self._min, min(self._max, int(val)))
        if clamped == self._value:
            return
        self._value = clamped
        self.update()
        if emit:
            self.value_changed.emit(self._value)

    def value(self) -> int:
        return self._value

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self.update()

    def set_customize_mode(self, enabled: bool) -> None:
        self._customize_mode = enabled
        self.setCursor(Qt.CursorShape.OpenHandCursor if enabled else Qt.CursorShape.PointingHandCursor)
        self.update()

    def set_meta(self, icon: str, label: str) -> None:
        self._icon_key = resolve_icon_key(icon, self.action_id, label)
        self._label = label
        self.update()

    def _x_to_val(self, x: float) -> int:
        # Leave small horizontal margins for clean edges
        pad = 6.0
        usable = max(1.0, self.width() - pad * 2)
        ratio = max(0.0, min(1.0, (x - pad) / usable))
        return int(round(self._min + ratio * (self._max - self._min)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._customize_mode and self.action_id:
                # Leftmost 28px starts reorder drag; clicking rest edits icon/label
                if pos.x() <= 28:
                    self._start_drag()
                else:
                    self.customize_clicked.emit()
                return

            # Leftmost 34px toggles icon action (e.g. Mute on volume bar)
            if pos.x() <= 34:
                self.icon_clicked.emit()
                return

            self._dragging = True
            new_val = self._x_to_val(pos.x())
            self.set_value(new_val, emit=True)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            new_val = self._x_to_val(event.position().x())
            self.set_value(new_val, emit=True)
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
        new_val = self._value + (step if delta > 0 else -step)
        self.set_value(new_val, emit=True)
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

        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        radius = 11.0

        # Capsule track background
        p.setPen(QPen(QColor(self._pal.accent if self._customize_mode else self._pal.border), 1.2 if self._customize_mode else 1.0))
        p.setBrush(QBrush(QColor(self._pal.surface_alt)))
        p.drawRoundedRect(rect, radius, radius)

        # Clip inner fill bar to rounded capsule
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), radius - 1, radius - 1)
        p.save()
        p.setClipPath(clip_path)

        ratio = (self._value - self._min) / float(self._max - self._min)
        fill_w = max(0.0, min(w, ratio * w))
        accent_q = QColor(self._pal.text_muted if self._muted else self._pal.accent)
        grad = QLinearGradient(0, 0, max(1.0, fill_w), 0)
        c_left = QColor(accent_q)
        c_left.setAlpha(155)
        c_right = QColor(accent_q)
        c_right.setAlpha(225)
        grad.setColorAt(0.0, c_left)
        grad.setColorAt(1.0, c_right)
        p.fillRect(QRectF(0, 0, fill_w, h), QBrush(grad))

        # Bright active edge highlight on fill tip
        if 4 < fill_w < w - 3:
            edge = QColor(self._pal.accent_text)
            edge.setAlpha(120)
            p.fillRect(QRectF(fill_w - 2.0, 6.0, 2.0, h - 12.0), edge)
        p.restore()

        # Left icon (or drag grip in customize mode)
        icon_x = 10.0
        if self._customize_mode and self.action_id:
            grip_pm = render_icon_pixmap("drag", size=16, color_hex=self._pal.accent)
            p.drawPixmap(QPointF(6.0, (h - 16) / 2.0), grip_pm)
            icon_x = 26.0

        use_icon = "mute" if self._muted else self._icon_key
        icon_col = self._pal.accent_text if ratio > 0.16 and not self._muted else self._pal.text_primary
        icon_pm = render_icon_pixmap(use_icon, size=18, color_hex=icon_col)
        p.drawPixmap(QPointF(icon_x, (h - 18) / 2.0), icon_pm)

        # Label text
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)

        text_x = icon_x + 24.0
        lbl_col = QColor(self._pal.accent_text if ratio > 0.45 and not self._muted else self._pal.text_primary)
        p.setPen(lbl_col)
        p.drawText(
            QRectF(text_x, 0, w - text_x - 48.0, h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._label,
        )

        # Right value / mute readout
        val_txt = "Muted" if self._muted else f"{self._value}{self._unit}"
        val_col = QColor(self._pal.accent_text if ratio > 0.88 and not self._muted else self._pal.text_primary)
        p.setPen(val_col)
        p.drawText(
            QRectF(w - 52.0, 0, 42.0, h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            val_txt,
        )
        p.end()


class PresetCurvePill(QFrame):
    """Clickable EQ Preset chip showing a live mini painted frequency response curve."""

    clicked = Signal(object)

    def __init__(self, preset, parent=None):
        super().__init__(parent)
        self.preset = preset
        self._active = False
        self._pal = SidebarPalette()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("presetPill")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setToolTip(f"{preset.name} • Headroom guard: {preset.headroom_db:.1f} dB")
        self.setMinimumHeight(46)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(2)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._curve_lbl = QLabel()
        self._curve_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._curve_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._curve_lbl)

        self._name_lbl = QLabel(preset.name)
        self._name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._name_lbl)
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
        pm = render_mini_eq_pixmap(self.preset.bands, width=62, height=18, accent_hex=col)
        self._curve_lbl.setPixmap(pm)
        txt_col = self._pal.accent_text if self._active else self._pal.text_primary
        self._name_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: {'700' if self._active else '600'}; "
            f"color: {txt_col}; background: transparent; border: none;"
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.preset)
        super().mousePressEvent(event)


class DraggableActionTile(QFrame):
    """
    Icon-first button/toggle tile for Lua Quick Actions.

    Supports normal click/toggle AND drag-to-reorder / click-to-customize icon when
    Customize Mode is active.
    """

    triggered = Signal(str, object)     # (action_id, value_or_None)
    customize_requested = Signal(str)   # action_id

    def __init__(self, action, pal: SidebarPalette, checked: bool = False, parent=None):
        super().__init__(parent)
        self.action = action
        self.action_id = action.id
        self._pal = pal
        self._checked = bool(checked) if action.kind == "toggle" else False
        self._customize_mode = False
        self._drag_start_pos: Optional[QPointF] = None

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(action.description or action.label)
        self.setMinimumSize(82, 66)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 7, 6, 6)
        lay.setSpacing(4)

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        self._grip_lbl = QLabel()
        self._grip_lbl.setStyleSheet("background: transparent; border: none;")
        self._grip_lbl.setVisible(False)
        top_bar.addWidget(self._grip_lbl)
        top_bar.addStretch()

        self._edit_badge = QLabel()
        self._edit_badge.setStyleSheet("background: transparent; border: none;")
        self._edit_badge.setVisible(False)
        top_bar.addWidget(self._edit_badge)
        lay.addLayout(top_bar)

        self._icon_lbl = QLabel()
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(self._icon_lbl)

        self._text_lbl = QLabel(action.label)
        self._text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text_lbl.setWordWrap(False)
        lay.addWidget(self._text_lbl)

        self._refresh_visuals()

    def set_customize_mode(self, enabled: bool) -> None:
        self._customize_mode = enabled
        self._grip_lbl.setVisible(enabled)
        self._edit_badge.setVisible(enabled)
        self.setCursor(Qt.CursorShape.OpenHandCursor if enabled else Qt.CursorShape.PointingHandCursor)
        self._refresh_visuals()

    def set_checked(self, checked: bool) -> None:
        self._checked = bool(checked)
        self._refresh_visuals()

    def update_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self._refresh_visuals()

    def _refresh_visuals(self) -> None:
        if self._customize_mode:
            self.setObjectName("actionTileCustomize")
            self._grip_lbl.setPixmap(render_icon_pixmap("drag", size=12, color_hex=self._pal.accent))
            self._edit_badge.setPixmap(render_icon_pixmap("customize", size=12, color_hex=self._pal.accent))
        elif self._checked:
            self.setObjectName("actionTileActive")
        else:
            self.setObjectName("actionTile")
        self.style().unpolish(self)
        self.style().polish(self)

        icon_key = resolve_icon_key(self.action.icon, self.action.id, self.action.label)
        active = self._checked and not self._customize_mode
        fg = self._pal.accent_text if active else self._pal.text_primary
        lbl_fg = self._pal.accent_text if active else self._pal.text_secondary
        self._icon_lbl.setPixmap(render_icon_pixmap(icon_key, size=22, color_hex=fg))
        self._text_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: {'700' if active else '600'}; "
            f"color: {lbl_fg}; background: transparent; border: none;"
        )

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
            self._drag_start_pos = None
            if self._customize_mode:
                self.customize_requested.emit(self.action_id)
            else:
                if self.action.kind == "toggle":
                    self._checked = not self._checked
                    self._refresh_visuals()
                    self.triggered.emit(self.action_id, self._checked)
                else:
                    self.triggered.emit(self.action_id, None)
        super().mouseReleaseEvent(event)


class ActionDockContainer(QFrame):
    """Drop-aware card container that supports drag-reordering child Lua controls."""

    reordered = Signal(str, str)  # (dragged_action_id, target_action_id)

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
        while target is not None and not hasattr(target, "action_id"):
            target = target.parentWidget()
        target_id = getattr(target, "action_id", "") if target is not None else ""
        if dragged_id and target_id and dragged_id != target_id:
            self.reordered.emit(dragged_id, target_id)
        event.acceptProposedAction()


class IconCustomizerSheet(QFrame):
    """Inline visual drawer inside Sidebar to customize an action's icon, label, or visibility."""

    saved = Signal(str, str, str, bool)   # (action_id, new_icon, new_label, hidden)
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._action_id = ""
        self._selected_icon = "sparkles"
        self._hidden = False
        self._pal = SidebarPalette()
        self._icon_btns: dict[str, QPushButton] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        self._title = QLabel("CUSTOMIZE CONTROL")
        self._title.setStyleSheet("font-size: 9px; font-weight: 700; letter-spacing: 1px;")
        hdr.addWidget(self._title)
        hdr.addStretch()

        self._btn_hide = QPushButton("Visible")
        self._btn_hide.setCheckable(True)
        self._btn_hide.toggled.connect(self._on_hide_toggled)
        self._btn_hide.setFixedHeight(22)
        hdr.addWidget(self._btn_hide)
        lay.addLayout(hdr)

        self._label_edit = QLineEdit()
        self._label_edit.setPlaceholderText("Action label…")
        lay.addWidget(self._label_edit)

        grid = QGridLayout()
        grid.setSpacing(4)
        for idx, (icon_key, tip) in enumerate(ICON_CATALOG):
            b = QPushButton()
            b.setFixedSize(32, 28)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=icon_key: self._pick_icon(k))
            self._icon_btns[icon_key] = b
            grid.addWidget(b, idx // 8, idx % 8)
        lay.addLayout(grid)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.clicked.connect(self.cancelled.emit)
        btns.addWidget(btn_cancel)
        btn_save = QPushButton("Save")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._on_save)
        btns.addWidget(btn_save)
        lay.addLayout(btns)
        self.setVisible(False)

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
        self._btn_hide.blockSignals(True)
        self._btn_hide.setChecked(self._hidden)
        self._btn_hide.setText("Hidden" if self._hidden else "Visible")
        self._btn_hide.blockSignals(False)

        for key, btn in self._icon_btns.items():
            btn.setIcon(
                render_icon_pixmap(key, size=16, color_hex=pal.text_primary)
            )
            btn.setChecked(key == self._selected_icon)

        self._title.setStyleSheet(
            f"font-size: 9px; font-weight: 700; letter-spacing: 1px; color: {pal.accent};"
        )
        self.setVisible(True)

    def _on_save(self) -> None:
        self.setVisible(False)
        self.saved.emit(
            self._action_id,
            self._selected_icon,
            self._label_edit.text().strip() or self._action_id,
            self._hidden,
        )
