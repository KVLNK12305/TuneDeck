"""
Modern Micro-Interaction & Component Primitives for TuneDeck (PySide6).

Inspired by shadcn/ui, Base UI, Radix, Sonner, Vaul, cmdk, NumberFlow, Magic UI,
and Aceternity UI — implemented natively in Qt6/QPainter with zero webviews:
- NumberFlowLabel: Smooth rolling numeric interpolation for percentages & metrics
- SpotlightCardFrame: Cursor-tracking Aceternity/Magic UI radial spotlight + 1px border
- SonnerToastStack: Stackable floating toast notifications with auto-dismiss progress
- CommandPaletteDialog: cmdk-style Ctrl+K fuzzy command & preset launcher
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..caelestia_theme import SidebarPalette
from ..icons import get_qicon


def animations_enabled() -> bool:
    return QGuiApplication.platformName() != "offscreen"


class NumberFlowLabel(QLabel):
    """NumberFlow-inspired label that smoothly interpolates numeric transitions."""

    def __init__(self, initial_text: str = "--", parent: Optional[QWidget] = None):
        super().__init__(initial_text, parent)
        self._current_num: Optional[float] = None
        self._fmt: str = "{:.0f}"
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_step)

    def _on_step(self, val) -> None:
        self._current_num = float(val)
        try:
            self.setText(self._fmt.format(self._current_num))
        except Exception:
            self.setText(str(int(round(self._current_num))))

    def set_number(
        self,
        value: Optional[float],
        fmt: str = "{:.0f}",
        fallback: str = "--",
        animate: bool = True,
    ) -> None:
        if value is None:
            self._anim.stop()
            self._current_num = None
            self.setText(fallback)
            return

        target = float(value)
        self._fmt = fmt
        if (
            animate
            and animations_enabled()
            and self.isVisible()
            and self._current_num is not None
            and abs(self._current_num - target) > 1e-4
        ):
            self._anim.stop()
            self._anim.setStartValue(self._current_num)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._anim.stop()
            self._current_num = target
            self.setText(fmt.format(target))


class SpotlightCardFrame(QFrame):
    """Aceternity/Magic UI inspired card with cursor-tracking subtle radial spotlight & hairline border."""

    def __init__(self, radius: int = 18, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._radius = float(radius)
        self._pal = SidebarPalette()
        self._cursor_pos: Optional[QPointF] = None
        self._hover_t = 0.0
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_step)

    def _on_hover_step(self, val) -> None:
        self._hover_t = float(val)
        self.update()

    def apply_spotlight_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.update()

    def enterEvent(self, event) -> None:
        if animations_enabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        else:
            self._hover_t = 1.0
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if animations_enabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        else:
            self._hover_t = 0.0
            self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self._cursor_pos = event.position()
        if self._hover_t > 0.01:
            self.update()
        super().mouseMoveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))

        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)
        p.fillPath(path, QColor(self._pal.surface))

        # Subtle Magic UI / Aceternity cursor spotlight glow
        if self._hover_t > 0.01 and self._cursor_pos is not None:
            ac = QColor(self._pal.accent)
            grad = QRadialGradient(self._cursor_pos, max(w, h) * 0.65)
            grad.setColorAt(0.0, QColor(ac.red(), ac.green(), ac.blue(), int(round(32 * self._hover_t))))
            grad.setColorAt(0.55, QColor(ac.red(), ac.green(), ac.blue(), int(round(10 * self._hover_t))))
            grad.setColorAt(1.0, QColor(ac.red(), ac.green(), ac.blue(), 0))
            p.fillPath(path, QBrush(grad))

        # Crisp shadcn-style hairline border (brightens slightly on hover)
        base_border = QColor(self._pal.border)
        ac = QColor(self._pal.accent)
        border_col = QColor(
            int(base_border.red() + (ac.red() - base_border.red()) * 0.35 * self._hover_t),
            int(base_border.green() + (ac.green() - base_border.green()) * 0.35 * self._hover_t),
            int(base_border.blue() + (ac.blue() - base_border.blue()) * 0.35 * self._hover_t),
            210,
        )
        p.setPen(QPen(border_col, 1.0))
        p.drawPath(path)
        p.end()


class _SonnerToastItem(QFrame):
    """Individual Sonner-style toast pill with status dot, text, and decay bar."""

    dismissed = Signal(object)

    def __init__(self, title: str, body: str, pal: SidebarPalette, duration_ms: int = 2600, parent=None):
        super().__init__(parent)
        self.setObjectName("sonnerToast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 7, 11, 5)
        lay.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(7)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {pal.accent}; font-size: 9px; background: transparent; border: none;")
        row.addWidget(dot)

        msg = f"{title} · {body}" if (title and body) else (title or body)
        self.label = QLabel(msg)
        self.label.setWordWrap(True)
        self.label.setStyleSheet(
            f"color: {pal.text_primary}; font-size: 11px; font-weight: 600; background: transparent; border: none;"
        )
        row.addWidget(self.label, stretch=1)

        close_lbl = QLabel("×")
        close_lbl.setStyleSheet(
            f"color: {pal.text_muted}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        row.addWidget(close_lbl)
        lay.addLayout(row)

        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(100)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(2)
        self._bar.setStyleSheet(
            f"QProgressBar {{ background: transparent; border: none; border-radius: 1px; }}"
            f"QProgressBar::chunk {{ background-color: {pal.accent}; border-radius: 1px; }}"
        )
        lay.addWidget(self._bar)

        self.setStyleSheet(
            f"QFrame#sonnerToast {{ background-color: {pal.surface_alt}; border: 1px solid {pal.border}; border-radius: 12px; }}"
        )

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self.dismissed.emit(self))
        self._timer.start(duration_ms)

        self._prog_anim = QVariantAnimation(self)
        self._prog_anim.setDuration(duration_ms)
        self._prog_anim.setStartValue(100)
        self._prog_anim.setEndValue(0)
        self._prog_anim.valueChanged.connect(lambda v: self._bar.setValue(int(v)))
        if animations_enabled():
            self._prog_anim.start()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.dismissed.emit(self)
        super().mousePressEvent(event)

    def stop_timers(self) -> None:
        self._timer.stop()
        self._prog_anim.stop()


class SonnerToastStack(QWidget):
    """Sonner-inspired stacked toast container (up to 3 active toasts)."""

    changed = Signal()

    def __init__(self, max_toasts: int = 3, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._max_toasts = max_toasts
        self._items: list[_SonnerToastItem] = []
        self._pal = SidebarPalette()

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(6)
        self.latest_label = QLabel("")
        self.setVisible(False)

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal

    def push(self, title: str, body: str = "", duration_ms: int = 2600) -> None:
        msg = f"{title} · {body}" if (title and body) else (title or body)
        if not msg:
            return
        self.latest_label.setText(msg)

        while len(self._items) >= self._max_toasts:
            oldest = self._items.pop(0)
            self._remove_item_widget(oldest)

        item = _SonnerToastItem(title, body, self._pal, duration_ms=duration_ms, parent=self)
        item.dismissed.connect(self._on_item_dismissed)
        self._items.append(item)
        self._lay.addWidget(item)
        self.setVisible(True)
        self.changed.emit()

    def clear_all(self) -> None:
        for item in list(self._items):
            self._remove_item_widget(item)
        self._items.clear()
        self.setVisible(False)
        self.changed.emit()

    def _on_item_dismissed(self, item: _SonnerToastItem) -> None:
        if item in self._items:
            self._items.remove(item)
        self._remove_item_widget(item)
        self.setVisible(bool(self._items))
        self.changed.emit()

    def _remove_item_widget(self, item: _SonnerToastItem) -> None:
        item.stop_timers()
        self._lay.removeWidget(item)
        item.hide()
        item.deleteLater()


@dataclass
class CommandItem:
    id: str
    title: str
    group: str
    subtitle: str = ""
    icon: str = "sparkles"
    shortcut: str = ""
    callback: Optional[Callable[[], None]] = None


class CommandPaletteDialog(QDialog):
    """cmdk-inspired Ctrl+K Command Palette for quick navigation, presets, modes, and actions."""

    def __init__(
        self,
        items: list[CommandItem],
        pal: SidebarPalette,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._all_items = list(items)
        self._pal = pal
        self._filtered: list[CommandItem] = []

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedSize(460, 360)

        root = QFrame(self)
        root.setObjectName("cmdkRoot")
        root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        lay = QVBoxLayout(root)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self._search = QLineEdit()
        self._search.setObjectName("cmdkInput")
        self._search.setPlaceholderText("Type a command, preset, noise mode, or model…")
        self._search.textChanged.connect(self._refresh_filter)
        search_row.addWidget(self._search, stretch=1)

        esc_hint = QLabel("ESC")
        esc_hint.setStyleSheet(
            f"font-size: 9px; font-weight: 700; color: {pal.text_muted}; "
            f"background: {pal.surface_alt}; border: 1px solid {pal.border}; border-radius: 5px; padding: 3px 6px;"
        )
        search_row.addWidget(esc_hint)
        lay.addLayout(search_row)

        self._list = QListWidget()
        self._list.setObjectName("cmdkList")
        self._list.itemActivated.connect(self._execute_selected)
        lay.addWidget(self._list, stretch=1)

        footer = QLabel("↑↓ Navigate   ·   ↵ Run   ·   Esc Close")
        footer.setStyleSheet(f"font-size: 10px; color: {pal.text_muted}; padding-left: 4px;")
        lay.addWidget(footer)

        root.setStyleSheet(
            f"""
            QFrame#cmdkRoot {{
                background-color: {pal.background};
                border: 1px solid {pal.border};
                border-radius: 16px;
            }}
            QLineEdit#cmdkInput {{
                background-color: {pal.surface};
                border: 1px solid {pal.border};
                border-radius: 10px;
                padding: 8px 12px;
                color: {pal.text_primary};
                font-size: 13px;
                font-weight: 600;
            }}
            QLineEdit#cmdkInput:focus {{
                border-color: {pal.accent};
            }}
            QListWidget#cmdkList {{
                background-color: transparent;
                border: none;
                outline: none;
                color: {pal.text_primary};
                font-size: 12px;
            }}
            QListWidget#cmdkList::item {{
                padding: 8px 10px;
                border-radius: 8px;
                margin: 1px 0px;
            }}
            QListWidget#cmdkList::item:selected {{
                background-color: {pal.accent};
                color: {pal.accent_text};
            }}
            QListWidget#cmdkList::item:hover:!selected {{
                background-color: {pal.hover};
            }}
            """
        )

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(140)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._refresh_filter("")
        self._search.installEventFilter(self)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._search.setFocus()
        if animations_enabled():
            self.setWindowOpacity(0.0)
            self._fade_anim.stop()
            self._fade_anim.setStartValue(0.0)
            self._fade_anim.setEndValue(1.0)
            self._fade_anim.start()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._search and event.type() == event.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                row = self._list.currentRow()
                if row + 1 < self._list.count():
                    self._list.setCurrentRow(row + 1)
                return True
            if key == Qt.Key.Key_Up:
                row = self._list.currentRow()
                if row > 0:
                    self._list.setCurrentRow(row - 1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._execute_selected()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def _refresh_filter(self, query: str) -> None:
        q = (query or "").strip().lower()
        self._list.clear()
        self._filtered = []
        for item in self._all_items:
            hay = f"{item.group} {item.title} {item.subtitle}".lower()
            if q and not all(tok in hay for tok in q.split()):
                continue
            self._filtered.append(item)
            text = f"[{item.group}]  {item.title}"
            if item.subtitle:
                text += f"  —  {item.subtitle}"
            li = QListWidgetItem(get_qicon(item.icon, 16, self._pal.text_primary), text)
            self._list.addItem(li)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def _execute_selected(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._filtered):
            cmd = self._filtered[row]
            self.accept()
            if cmd.callback:
                cmd.callback()
