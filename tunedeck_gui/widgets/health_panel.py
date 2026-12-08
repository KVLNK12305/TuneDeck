"""
Battery Health, Retention Analytics, and Live Telemetry Timeline Panel.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from jblpc.health import DeviceHealthReport
from ..caelestia_theme import SidebarPalette
from .motion_ui import NumberFlowLabel, SpotlightCardFrame
from ..theme import (
    COLOR_ACCENT_GREEN,
    COLOR_ACCENT_RED,
    COLOR_ACCENT_YELLOW,
    COLOR_BG_CARD_ALT,
    COLOR_BG_DARK,
    COLOR_BORDER,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)


class BatteryHistoryChart(QWidget):
    """Smooth custom-painted battery charge/discharge history sparkline chart."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(148)
        self._points: list[tuple[float, int]] = []
        self._pal = SidebarPalette()

    def set_readings(self, readings: list[dict], pal: Optional[SidebarPalette] = None) -> None:
        if pal is not None:
            self._pal = pal
        self._points = [
            (float(r["timestamp"]), max(0, min(100, int(r["percent"]))))
            for r in readings
            if "percent" in r and "timestamp" in r
        ]
        self.update()

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = float(self.width()), float(self.height())
        bg = QPainterPath()
        bg.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 12.0, 12.0)
        p.fillPath(bg, QColor(self._pal.background))
        p.setPen(QPen(QColor(self._pal.border), 1.0))
        p.drawPath(bg)

        pad_l, pad_r, pad_t, pad_b = 34.0, 14.0, 14.0, 18.0
        usable_w = max(20.0, w - pad_l - pad_r)
        usable_h = max(20.0, h - pad_t - pad_b)

        font = QFont()
        font.setPixelSize(9)
        p.setFont(font)

        for pct in (100, 50, 0):
            y = pad_t + (1.0 - pct / 100.0) * usable_h
            gcol = QColor(self._pal.text_muted)
            gcol.setAlpha(45)
            p.setPen(QPen(gcol, 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(pad_l, y), QPointF(w - pad_r, y))
            tcol = QColor(self._pal.text_muted)
            tcol.setAlpha(180)
            p.setPen(tcol)
            p.drawText(QRectF(4.0, y - 7.0, 26.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct}%")

        if len(self._points) < 2:
            p.setPen(QColor(self._pal.text_muted))
            msg_font = QFont()
            msg_font.setPixelSize(11)
            p.setFont(msg_font)
            p.drawText(
                QRectF(pad_l, pad_t, usable_w, usable_h),
                Qt.AlignmentFlag.AlignCenter,
                "Collecting battery telemetry — or inject a synthetic scenario below",
            )
            p.end()
            return

        t0 = self._points[0][0]
        t1 = self._points[-1][0]
        tspan = max(1.0, t1 - t0)

        coords: list[QPointF] = []
        for ts, pct in self._points:
            x = pad_l + ((ts - t0) / tspan) * usable_w
            y = pad_t + (1.0 - pct / 100.0) * usable_h
            coords.append(QPointF(x, y))

        path = QPainterPath()
        path.moveTo(coords[0])
        for pt in coords[1:]:
            path.lineTo(pt)

        accent_q = QColor(self._pal.accent)
        fill = QPainterPath(path)
        fill.lineTo(coords[-1].x(), pad_t + usable_h)
        fill.lineTo(coords[0].x(), pad_t + usable_h)
        fill.closeSubpath()

        grad = QLinearGradient(0, pad_t, 0, pad_t + usable_h)
        grad.setColorAt(0.0, QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 95))
        grad.setColorAt(1.0, QColor(accent_q.red(), accent_q.green(), accent_q.blue(), 0))
        p.fillPath(fill, QBrush(grad))
        p.strokePath(path, QPen(accent_q, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))

        # Highlight latest reading dot
        last_pt = coords[-1]
        p.setBrush(QBrush(QColor("#FFFFFF")))
        p.setPen(QPen(accent_q, 2.2))
        p.drawEllipse(last_pt, 4.0, 4.0)
        p.end()


class MetricCard(SpotlightCardFrame):
    """Stat card with subtle cursor spotlight & NumberFlow numeric transitions."""

    def __init__(self, title: str, parent=None):
        super().__init__(radius=14, parent=parent)
        self.setObjectName("metricCard")
        self._pal = SidebarPalette()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        self.title_lbl = QLabel(title.upper())
        layout.addWidget(self.title_lbl)

        self.val_lbl = NumberFlowLabel("──")
        layout.addWidget(self.val_lbl)

        self.sub_lbl = QLabel("Calculating...")
        layout.addWidget(self.sub_lbl)
        self._last_color: Optional[str] = None
        self.apply_palette(self._pal)

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.apply_spotlight_palette(pal)
        self.title_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {pal.text_muted}; letter-spacing: 0.6px; background: transparent;"
        )
        col = self._last_color or pal.text_primary
        self.val_lbl.setStyleSheet(f"font-size: 20px; font-weight: 800; color: {col}; background: transparent;")
        self.sub_lbl.setStyleSheet(f"font-size: 10px; color: {pal.text_secondary}; background: transparent;")

    def set_value(
        self,
        val: str,
        sub: str = "",
        color: Optional[str] = None,
        numeric: Optional[float] = None,
        fmt: str = "{:.1f}",
    ):
        self._last_color = color
        if numeric is not None:
            self.val_lbl.set_number(numeric, fmt=fmt)
        else:
            self.val_lbl.set_number(None, fallback=val)
        col = color or self._pal.text_primary
        self.val_lbl.setStyleSheet(f"font-size: 20px; font-weight: 800; color: {col}; background: transparent;")
        if sub:
            self.sub_lbl.setText(sub)


class HealthPanelWidget(QWidget):
    """Displays battery wear, EFC cycles, discharge chart, and synthetic test scenarios."""

    synthetic_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._pal = SidebarPalette()

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(18, 16, 18, 16)
        self._layout.setSpacing(14)

        title_box = QHBoxLayout()
        self.title_lbl = QLabel("BATTERY HEALTH & TELEMETRY")
        self.title_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px;"
        )
        title_box.addWidget(self.title_lbl)
        title_box.addStretch()

        self.confidence_badge = QLabel("CONFIDENCE: PENDING")
        self.confidence_badge.setStyleSheet(
            f"background-color: #262936; color: {COLOR_TEXT_SECONDARY}; font-size: 10px; font-weight: 700; padding: 3px 9px; border-radius: 8px;"
        )
        title_box.addWidget(self.confidence_badge)
        self._layout.addLayout(title_box)

        # Telemetry History Sparkline Chart
        self.history_chart = BatteryHistoryChart()
        self._layout.addWidget(self.history_chart)

        # Cards Grid
        grid = QGridLayout()
        grid.setSpacing(10)
        self._layout.addLayout(grid)

        self.card_efc = MetricCard("Estimated Cycles (EFC)")
        self.card_discharge = MetricCard("Active Discharge Rate")
        self.card_retention = MetricCard("Retention Degradation")
        self.card_samples = MetricCard("Telemetry History")

        grid.addWidget(self.card_efc, 0, 0)
        grid.addWidget(self.card_discharge, 0, 1)
        grid.addWidget(self.card_retention, 1, 0)
        grid.addWidget(self.card_samples, 1, 1)

        # Disclaimer strip
        self._disclaimer_box = QFrame()
        self._disclaimer_box.setObjectName("disclaimerBox")
        disc_layout = QVBoxLayout(self._disclaimer_box)
        disc_layout.setContentsMargins(10, 6, 10, 6)
        self.note_lbl = QLabel(
            "EFC is mathematically derived as sum(upward charge movements) / 100. Discharges computed during active playback."
        )
        self.note_lbl.setWordWrap(True)
        disc_layout.addWidget(self.note_lbl)
        self._layout.addWidget(self._disclaimer_box)

        # Simulation Toolbar
        sim_bar = QHBoxLayout()
        sim_bar.setSpacing(8)
        self._sim_lbl = QLabel("Synthetic Scenario:")
        self._sim_lbl.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_MUTED};")
        sim_bar.addWidget(self._sim_lbl)

        self.scenario_combo = QComboBox()
        self.scenario_combo.addItems(["healthy", "degraded", "gaps", "clock_jumps"])
        sim_bar.addWidget(self.scenario_combo)

        gen_btn = QPushButton("Inject Test Data")
        gen_btn.setObjectName("segmentedItem")
        gen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        gen_btn.clicked.connect(self._on_inject_clicked)
        sim_bar.addWidget(gen_btn)

        sim_bar.addStretch()
        self._layout.addLayout(sim_bar)
        self.apply_palette(self._pal)

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.title_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {pal.text_muted}; letter-spacing: 1px;"
        )
        self.history_chart.apply_palette(pal)
        for c in (self.card_efc, self.card_discharge, self.card_retention, self.card_samples):
            c.apply_palette(pal)
        ac = QColor(pal.accent)
        self._disclaimer_box.setStyleSheet(
            f"QFrame#disclaimerBox {{ background-color: rgba({ac.red()}, {ac.green()}, {ac.blue()}, 20); "
            f"border-left: 3px solid {pal.accent}; border-radius: 6px; }}"
        )
        self.note_lbl.setStyleSheet(f"font-size: 10px; color: {pal.text_secondary};")
        self._sim_lbl.setStyleSheet(f"font-size: 11px; color: {pal.text_muted};")

    def _on_inject_clicked(self):
        self.synthetic_requested.emit(self.scenario_combo.currentText())

    def update_from_report(self, report: Optional[DeviceHealthReport], readings: Optional[list[dict]] = None):
        """Render metrics and chart from health report + raw reading timeline."""
        if readings is not None:
            self.history_chart.set_readings(readings, self._pal)

        if not report or not report.components:
            return

        comp = report.components.get("single") or report.components.get("left") or next(iter(report.components.values()))
        self.card_efc.set_value(f"{comp.estimated_cycles:.1f}", "Full charge cycles", numeric=comp.estimated_cycles, fmt="{:.1f}")

        if comp.discharge_rate_pct_per_hr is not None:
            rate = comp.discharge_rate_pct_per_hr
            col = COLOR_ACCENT_GREEN if rate < 12 else (COLOR_ACCENT_YELLOW if rate < 20 else COLOR_ACCENT_RED)
            self.card_discharge.set_value(f"{rate:.1f} %/hr", "Active playback rate", color=col, numeric=rate, fmt="{:.1f} %/hr")
        else:
            self.card_discharge.set_value("Calculating...", "Need more playback data")

        if comp.retention_trend_pct is not None:
            ret = comp.retention_trend_pct
            col = COLOR_ACCENT_GREEN if ret > 90 else (COLOR_ACCENT_YELLOW if ret > 75 else COLOR_ACCENT_RED)
            self.card_retention.set_value(f"{ret:.1f}%", "Vs baseline retention", color=col, numeric=ret, fmt="{:.1f}%")
        else:
            self.card_retention.set_value("Baseline", "Collecting baseline data")

        self.card_samples.set_value(
            f"{comp.readings_count} pts",
            f"{comp.data_span_days:.1f} days monitored",
            numeric=float(comp.readings_count),
            fmt="{:.0f} pts",
        )

        conf = comp.confidence.upper()
        if conf == "HIGH":
            badge_color = COLOR_ACCENT_GREEN
            bg_color = "rgba(0, 230, 118, 0.15)"
        elif conf == "MEDIUM":
            badge_color = COLOR_ACCENT_YELLOW
            bg_color = "rgba(255, 214, 0, 0.15)"
        else:
            badge_color = self._pal.text_muted
            bg_color = self._pal.surface_alt

        self.confidence_badge.setText(f"CONFIDENCE: {conf}")
        self.confidence_badge.setStyleSheet(
            f"background-color: {bg_color}; color: {badge_color}; font-size: 10px; "
            "font-weight: 700; padding: 3px 9px; border-radius: 8px;"
        )

        if comp.note:
            self.note_lbl.setText(comp.note)
