"""
Modern Audio Studio Header Bar with Status Pill, Model Switcher, Theme Sync & Quick Deck trigger.
"""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)

from jblpc.models import SUPPORTED_MODELS
from ..caelestia_theme import SidebarPalette
from ..icons import render_icon_pixmap
from ..theme import (
    COLOR_ACCENT_GREEN,
    COLOR_ACCENT_RED,
    COLOR_BG_CARD,
    COLOR_BORDER,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_SECONDARY,
)


class DeviceBarWidget(QWidget):
    """Top studio header displaying device identity, model selector, theme sync, and quick tools."""

    model_switched = Signal(str)
    simulation_toggled = Signal(bool)
    connect_requested = Signal()
    disconnect_requested = Signal()
    power_off_requested = Signal()
    theme_sync_toggled = Signal(bool)
    deck_requested = Signal()
    command_palette_requested = Signal()
    update_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(60)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._pal = SidebarPalette()
        self._connected = True

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 0, 20, 0)
        layout.setSpacing(12)

        logo_path = Path(__file__).resolve().parent.parent / "assets" / "logo.png"
        if logo_path.is_file():
            sz = 28
            raw_pix = QPixmap(str(logo_path)).scaled(
                sz, sz, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
            )
            rounded = QPixmap(sz, sz)
            rounded.fill(Qt.GlobalColor.transparent)
            from PySide6.QtGui import QPainter, QPainterPath
            p = QPainter(rounded)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(0, 0, sz, sz, 7, 7)
            p.setClipPath(clip)
            p.drawPixmap(0, 0, raw_pix)
            p.end()
            logo_img = QLabel()
            logo_img.setPixmap(rounded)
            logo_img.setFixedSize(sz, sz)
            logo_img.setToolTip("TuneDeck")
            layout.addWidget(logo_img)

        self.brand_lbl = QLabel("TUNEDECK")
        self.brand_lbl.setStyleSheet(
            f"font-size: 15px; font-weight: 900; color: {COLOR_JBL_ORANGE}; letter-spacing: 1.5px;"
        )
        layout.addWidget(self.brand_lbl)

        # Compact scoped status pill badge (prevents background cascade onto child labels)
        self.status_pill = QWidget()
        self.status_pill.setObjectName("statusPill")
        self.status_pill.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.status_pill.setFixedHeight(26)
        sp_lay = QHBoxLayout(self.status_pill)
        sp_lay.setContentsMargins(10, 0, 11, 0)
        sp_lay.setSpacing(6)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color: {COLOR_ACCENT_GREEN}; font-size: 10px; background: transparent;")
        sp_lay.addWidget(self.status_dot)
        self.status_text = QLabel("Connected")
        self.status_text.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {COLOR_ACCENT_GREEN}; background: transparent;")
        sp_lay.addWidget(self.status_text)
        layout.addWidget(self.status_pill)

        # Model Selector Dropdown
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(190)
        for profile in SUPPORTED_MODELS:
            self.model_combo.addItem(profile.display_name, profile.display_name)
        self.model_combo.currentTextChanged.connect(self._on_model_changed)
        layout.addWidget(self.model_combo)

        self.sim_check = QCheckBox("Sim")
        self.sim_check.setToolTip("Toggle Simulation Mode without physical hardware")
        self.sim_check.setChecked(True)
        self.sim_check.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {COLOR_TEXT_SECONDARY};")
        self.sim_check.toggled.connect(self.simulation_toggled.emit)
        layout.addWidget(self.sim_check)

        layout.addStretch()

        # cmdk Command Palette trigger (Ctrl+K)
        self.cmd_btn = QPushButton("Ctrl+K")
        self.cmd_btn.setObjectName("subtlePill")
        self.cmd_btn.setToolTip("Open Command Palette (Ctrl+K)")
        self.cmd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cmd_btn.clicked.connect(self.command_palette_requested.emit)
        layout.addWidget(self.cmd_btn)

        # Check for Updates pill
        self.update_btn = QPushButton("Update")
        self.update_btn.setObjectName("subtlePill")
        self.update_btn.setToolTip("Check for and install TuneDeck updates")
        self.update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_btn.clicked.connect(self.update_requested.emit)
        layout.addWidget(self.update_btn)

        # Quick Deck trigger button
        self.deck_btn = QPushButton("Quick Deck")
        self.deck_btn.setObjectName("subtlePill")
        self.deck_btn.setToolTip("Toggle floating Quick Control Deck")
        self.deck_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.deck_btn.clicked.connect(self.deck_requested.emit)
        layout.addWidget(self.deck_btn)

        # Dynamic System Theme Sync toggle
        self.theme_btn = QPushButton("System Theme")
        self.theme_btn.setObjectName("subtlePill")
        self.theme_btn.setCheckable(True)
        self.theme_btn.setChecked(True)
        self.theme_btn.setToolTip("Sync accent colors with Caelestia / Desktop palette (or toggle to JBL Onyx)")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.toggled.connect(self._on_theme_toggled)
        layout.addWidget(self.theme_btn)

        # Connect / Disconnect pill
        self.conn_btn = QPushButton("Disconnect")
        self.conn_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.conn_btn.clicked.connect(self._on_conn_toggle)
        layout.addWidget(self.conn_btn)

        # Subtle Power Off icon button
        self.power_btn = QPushButton("Power Off")
        self.power_btn.setObjectName("dangerButton")
        self.power_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.power_btn.clicked.connect(self._on_power_off_click)
        layout.addWidget(self.power_btn)

        self.apply_palette(self._pal)

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.setStyleSheet(
            f"DeviceBarWidget {{ background-color: {pal.surface}; border-bottom: 1px solid {pal.border}; }}"
        )
        self.brand_lbl.setStyleSheet(
            f"font-size: 15px; font-weight: 900; color: {pal.accent}; letter-spacing: 1.5px;"
        )
        self.cmd_btn.setIcon(QIcon(render_icon_pixmap("sliders", size=13, color_hex=pal.text_secondary)))
        self.deck_btn.setIcon(QIcon(render_icon_pixmap("sparkles", size=14, color_hex=pal.text_secondary)))
        col_th = pal.accent_text if self.theme_btn.isChecked() else pal.text_secondary
        self.theme_btn.setIcon(QIcon(render_icon_pixmap("lua", size=14, color_hex=col_th)))
        self.power_btn.setIcon(QIcon(render_icon_pixmap("power", size=14, color_hex=pal.error)))
        self.update_connection_state(self._connected)

    def _on_theme_toggled(self, checked: bool):
        self.theme_btn.setText("System Theme" if checked else "JBL Onyx")
        col = self._pal.accent_text if checked else self._pal.text_secondary
        self.theme_btn.setIcon(QIcon(render_icon_pixmap("lua", size=14, color_hex=col)))
        self.theme_sync_toggled.emit(checked)

    def _on_model_changed(self, text: str):
        if text:
            self.model_switched.emit(text)

    def _on_conn_toggle(self):
        if self._connected:
            self.disconnect_requested.emit()
        else:
            self.connect_requested.emit()

    def _on_power_off_click(self):
        reply = QMessageBox.question(
            self,
            "Confirm Power Off",
            "Are you sure you want to send the remote power-off command to your JBL device?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.power_off_requested.emit()

    def update_connection_state(self, connected: bool, message: str = ""):
        self._connected = connected
        if connected:
            col = self._pal.success
            bg = "rgba(0, 230, 118, 0.12)"
            txt = "Connected"
            self.conn_btn.setText("Disconnect")
            self.power_btn.setEnabled(True)
        else:
            col = self._pal.error
            bg = "rgba(255, 61, 87, 0.12)"
            txt = "Not connected"
            self.conn_btn.setText("Connect")
            self.power_btn.setEnabled(False)

        self.status_pill.setStyleSheet(
            f"#statusPill {{ background-color: {bg}; border-radius: 13px; border: 1px solid {bg}; }}"
        )
        self.status_dot.setStyleSheet(f"color: {col}; font-size: 10px; background: transparent;")
        self.status_text.setText(txt)
        self.status_text.setStyleSheet(f"font-size: 11px; font-weight: 700; color: {col}; background: transparent;")
        self.status_text.setToolTip(message)

    def set_active_model(self, model_name: str):
        idx = self.model_combo.findText(model_name)
        if idx >= 0:
            self.model_combo.blockSignals(True)
            self.model_combo.setCurrentIndex(idx)
            self.model_combo.blockSignals(False)
        from jblpc.models import match_device_profile
        p = match_device_profile(model_name)
        self.power_btn.setVisible(p.has_power_off_command)
