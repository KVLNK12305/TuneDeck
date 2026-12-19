"""
Main Audio Studio Application Window for TuneDeck GUI.

Features live system palette syncing (Caelestia / pywal / Windows Accent / Studio Onyx),
interactive spline EQ canvas, OS audio volume control, Lua custom presets, Quick Deck toggle,
and live battery telemetry timeline analytics.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QFileSystemWatcher, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QScrollArea,
    QStatusBar,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from jblpc.lua_engine import LuaEngine
from jblpc.models import SUPPORTED_MODELS
from jblpc.protocol import EQPreset, NoiseMode
from ..bridge import GuiControllerBridge
from ..caelestia_theme import get_caelestia_scheme_path, resolve_sidebar_palette
from ..theme import (
    COLOR_ACCENT_RED,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_PRIMARY,
    build_app_stylesheet,
)
from ..widgets import (
    BatteryGaugeWidget,
    DeviceBarWidget,
    DeviceSpotlightWidget,
    EqualizerWidget,
    HealthPanelWidget,
    NoiseControlWidget,
)
from ..widgets.motion_ui import CommandItem, CommandPaletteDialog, SonnerToastStack


def create_app_icon() -> QIcon:
    """Generate or load the official TuneDeck brand icon."""
    logo_path = Path(__file__).resolve().parent.parent / "assets" / "logo.png"
    if logo_path.is_file():
        icon = QIcon(str(logo_path))
        if not icon.isNull():
            return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    painter.setBrush(QColor(COLOR_JBL_ORANGE))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)

    painter.setPen(QPen(QColor("#FFFFFF"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(16, 14, 32, 32, 0, 180 * 16)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(14, 28, 8, 16, 4, 4)
    painter.drawRoundedRect(42, 28, 8, 16, 4, 4)
    painter.end()
    return QIcon(pix)


class MainWindow(QMainWindow):
    """Primary studio window with dynamic theming, Sound & EQ tabs, and Battery Analytics."""

    def __init__(
        self,
        bridge: GuiControllerBridge,
        parent=None,
        *,
        standalone: bool = True,
        on_deck_requested_cb: Optional[Callable[[], None]] = None,
        on_closed_cb: Optional[Callable[[], None]] = None,
        theme_preset_override: Optional[str] = None,
    ):
        super().__init__(parent)
        self.bridge = bridge
        self._standalone = standalone
        self._on_deck_requested_cb = on_deck_requested_cb
        self._on_closed_cb = on_closed_cb
        self._system_theme_sync = True
        self._theme_preset_override = theme_preset_override
        self._lua_engine = LuaEngine()
        self.palette = resolve_sidebar_palette(
            caelestia_sync=True,
            preset_override=self._theme_preset_override,
        )
        self.tray_icon = None
        self.tray_battery_action = None

        self.setWindowTitle("TuneDeck — JBL Audio Studio")
        self.resize(1040, 920)
        self.setMinimumSize(880, 640)

        icon = create_app_icon()
        self.setWindowIcon(icon)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Studio Top Header Bar
        self.device_bar = DeviceBarWidget(self)
        self.device_bar.sim_check.blockSignals(True)
        self.device_bar.sim_check.setChecked(bridge.simulate)
        self.device_bar.sim_check.blockSignals(False)
        main_layout.addWidget(self.device_bar)

        # Connection Warning Banner
        self.connection_banner = QLabel()
        self.connection_banner.setWordWrap(True)
        self.connection_banner.setStyleSheet(
            f"background-color: rgba(255, 61, 87, 0.12); color: {COLOR_TEXT_PRIMARY};"
            f"border-left: 3px solid {COLOR_ACCENT_RED}; padding: 8px 14px; font-size: 12px;"
        )
        self.connection_banner.hide()
        main_layout.addWidget(self.connection_banner)

        # 2. Pill Navigation Tabs
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        main_layout.addWidget(self.tabs)

        # Tab 1: Sound & Noise Studio
        sound_tab = QWidget()
        sound_layout = QVBoxLayout(sound_tab)
        sound_layout.setContentsMargins(20, 14, 20, 16)
        sound_layout.setSpacing(14)

        top_controls_row = QHBoxLayout()
        top_controls_row.setSpacing(14)

        self.device_spotlight = DeviceSpotlightWidget(sound_tab)
        top_controls_row.addWidget(self.device_spotlight, 0)

        right_sub_col = QVBoxLayout()
        right_sub_col.setSpacing(14)
        self.battery_gauge = BatteryGaugeWidget(sound_tab)
        self.noise_control = NoiseControlWidget(sound_tab)
        right_sub_col.addWidget(self.battery_gauge, 1)
        right_sub_col.addWidget(self.noise_control, 1)
        top_controls_row.addLayout(right_sub_col, 1)

        sound_layout.addLayout(top_controls_row)

        self.eq_widget = EqualizerWidget(sound_tab)
        sound_layout.addWidget(self.eq_widget)
        sound_layout.addStretch()
        sound_tab.setLayout(sound_layout)

        self.tabs.addTab(self._scrollable(sound_tab), "Sound && EQ Studio")

        # Tab 2: Battery Health Analytics
        health_tab = QWidget()
        health_layout = QVBoxLayout(health_tab)
        health_layout.setContentsMargins(20, 14, 20, 16)
        health_layout.setSpacing(14)

        self.health_panel = HealthPanelWidget(health_tab)
        health_layout.addWidget(self.health_panel)
        health_layout.addStretch()
        health_tab.setLayout(health_layout)

        self.tabs.addTab(self._scrollable(health_tab), "Battery Health && Analytics")

        # 3. Status Bar
        self.status_bar = QStatusBar(self)
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("TuneDeck Studio Ready")

        # 4. System Tray (skipped when hosted inside SidebarWindow so we never duplicate tray icons)
        if self._standalone:
            self._setup_system_tray(icon)

        # 5. Live Theme Watcher + Lua Presets
        self._setup_theme_watcher()
        self._apply_dynamic_theme()
        self._load_lua_presets()

        # 6. Wire Signals
        self._wire_signals()

        # 7. Shortcuts & Sonner Toast Stack
        save_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)
        save_shortcut.activated.connect(self._on_save_shortcut)

        cmd_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        cmd_shortcut.activated.connect(self.open_command_palette)

        self.toast_stack = SonnerToastStack(max_toasts=3, parent=self)
        self.toast_stack.apply_palette(self.palette)
        self.toast_stack.changed.connect(self._reposition_toasts)
        self._reposition_toasts()

    @staticmethod
    def _scrollable(content: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidget(content)
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return area

    def _setup_theme_watcher(self) -> None:
        self._theme_watcher = QFileSystemWatcher(self)
        watch = []
        scheme = get_caelestia_scheme_path()
        if scheme.exists():
            watch.append(str(scheme))
        if self._lua_engine.script_path.exists():
            watch.append(str(self._lua_engine.script_path))
        if watch:
            self._theme_watcher.addPaths(watch)
        self._theme_reload_timer = QTimer(self)
        self._theme_reload_timer.setSingleShot(True)
        self._theme_reload_timer.setInterval(200)
        self._theme_reload_timer.timeout.connect(self._reload_theme_and_presets)
        self._theme_watcher.fileChanged.connect(self._on_watched_file)

    def _on_watched_file(self, path: str) -> None:
        if os.path.exists(path) and path not in self._theme_watcher.files():
            self._theme_watcher.addPath(path)
        self._theme_reload_timer.start()

    def _reload_theme_and_presets(self) -> None:
        snap = self._lua_engine.reload()
        self._apply_dynamic_theme(snap=snap)
        self._load_lua_presets(snap=snap)

    def _apply_dynamic_theme(self, snap=None) -> None:
        snap = snap or self._lua_engine.reload()
        self.palette = resolve_sidebar_palette(
            caelestia_sync=self._system_theme_sync and snap.sidebar.caelestia_sync,
            lua_overrides=snap.theme if self._system_theme_sync else None,
            preset_override=self._theme_preset_override if self._system_theme_sync else None,
        )
        self.setStyleSheet(build_app_stylesheet(self.palette))
        self.device_bar.apply_palette(self.palette)
        self.device_spotlight.apply_palette(self.palette)
        self.battery_gauge.apply_palette(self.palette)
        self.noise_control.apply_palette(
            self.palette.accent,
            self.palette.text_muted,
            self.palette.accent_text,
            self.palette.text_primary,
            self.palette.text_secondary,
        )
        self.eq_widget.apply_palette(
            self.palette.accent,
            self.palette.background,
            self.palette.text_secondary,
            self.palette.text_muted,
            border=self.palette.border,
        )
        self.health_panel.apply_palette(self.palette)
        if hasattr(self, "toast_stack"):
            self.toast_stack.apply_palette(self.palette)

    def _load_lua_presets(self, snap=None) -> None:
        snap = snap or self._lua_engine.reload()
        if snap.ok and snap.presets:
            self.eq_widget.set_lua_presets(snap.presets, self.bridge.set_all_eq_bands)

    def apply_theme_preset(self, preset_id: Optional[str]) -> None:
        """Sync theme preset override from Quick Deck / tray menu across all Studio widgets."""
        self._theme_preset_override = preset_id or None
        self._apply_dynamic_theme()

    def _on_theme_sync_toggled(self, enabled: bool) -> None:
        self._system_theme_sync = enabled
        self._apply_dynamic_theme()

    def _on_deck_requested(self) -> None:
        if self._on_deck_requested_cb is not None:
            self._on_deck_requested_cb()
            return
        from ..sidebar_main import get_ipc_socket_path, send_ipc_command

        sock = get_ipc_socket_path()
        if send_ipc_command("toggle", sock):
            return
        args = ["-m", "tunedeck_gui.sidebar_main", "--toggle"]
        if self.bridge.simulate:
            args.append("--sim")
        subprocess.Popen([sys.executable, *args], start_new_session=True)

    def _setup_system_tray(self, icon: QIcon):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = None
            return

        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("TuneDeck — JBL Audio Studio")

        tray_menu = QMenu()
        self.tray_battery_action = QAction("Battery: --%", self)
        self.tray_battery_action.setEnabled(False)
        tray_menu.addAction(self.tray_battery_action)
        tray_menu.addSeparator()

        noise_menu = tray_menu.addMenu("Noise Control")
        for mode in [NoiseMode.ANC, NoiseMode.AMBIENT_AWARE, NoiseMode.TALKTHRU, NoiseMode.OFF]:
            act = QAction(mode.name.replace("_", " ").title(), self)
            act.triggered.connect(lambda checked=False, m=mode: self.bridge.set_noise_mode(m))
            noise_menu.addAction(act)

        tray_menu.addSeparator()
        toggle_act = QAction("Show / Hide Window", self)
        toggle_act.triggered.connect(self._toggle_window_visibility)
        tray_menu.addAction(toggle_act)

        quit_act = QAction("Quit TuneDeck", self)
        quit_act.triggered.connect(self.close)
        tray_menu.addAction(quit_act)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.show()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._toggle_window_visibility()

    def _toggle_window_visibility(self):
        if self.isVisible():
            self.hide()
        else:
            self.showNormal()
            self.activateWindow()

    def _wire_signals(self):
        self.device_bar.model_switched.connect(self.bridge.switch_model)
        self.device_bar.simulation_toggled.connect(self.bridge.set_simulation_mode)
        self.device_bar.connect_requested.connect(self.bridge.connect_device)
        self.device_bar.disconnect_requested.connect(self.bridge.disconnect_device)
        self.device_bar.power_off_requested.connect(self.bridge.power_off)
        self.device_bar.theme_sync_toggled.connect(self._on_theme_sync_toggled)
        self.device_bar.deck_requested.connect(self._on_deck_requested)
        self.device_bar.command_palette_requested.connect(self.open_command_palette)
        self.device_bar.update_requested.connect(self._check_and_install_update)

        self.noise_control.mode_changed.connect(self.bridge.set_noise_mode)
        self.eq_widget.band_adjusted.connect(self.bridge.set_eq_band)
        self.eq_widget.preset_selected.connect(self.bridge.set_eq_preset)
        self.eq_widget.save_requested.connect(self._on_save_shortcut)

        self.health_panel.synthetic_requested.connect(self.bridge.generate_synthetic_history)

        self.bridge.signals.state_updated.connect(self._on_state_updated)
        self.bridge.signals.health_updated.connect(self._on_health_updated)
        self.bridge.signals.connection_changed.connect(self._on_connection_changed)
        self.bridge.signals.error_occurred.connect(self._on_error_occurred)
        self.bridge.signals.power_off_completed.connect(self._on_power_off_completed)

    def _check_and_install_update(self) -> None:
        """Check for upstream TuneDeck updates in a worker thread and offer 1-click upgrade."""
        import threading
        from PySide6.QtWidgets import QMessageBox
        from jblpc.updater import check_for_updates, run_update

        self.toast_stack.push("Updates", "Checking for TuneDeck updates…", self.palette.accent)

        def _worker():
            status = check_for_updates(timeout=6.0)
            QTimer.singleShot(0, self, lambda s=status: _on_checked(s))

        def _on_checked(status):
            if not status.ok:
                self.toast_stack.push("Updates", status.message, self.palette.warning)
                return
            if not status.available:
                self.toast_stack.push("Up to Date", status.message, self.palette.success)
                return
            ans = QMessageBox.question(
                self,
                "TuneDeck Update Available",
                f"{status.message}\n\nInstall update now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self.toast_stack.push("Updating", "Installing latest TuneDeck…", self.palette.accent)

            def _apply():
                res = run_update(check_only=False, restart_daemon=True)
                QTimer.singleShot(0, self, lambda r=res: _on_applied(r))

            threading.Thread(target=_apply, daemon=True).start()

        def _on_applied(res):
            color = self.palette.success if res.ok else self.palette.error
            self.toast_stack.push("Update Complete" if res.ok else "Update Failed", res.message, color)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_state_updated(self, state):
        self.device_spotlight.update_from_state(state)
        self.device_spotlight.sync_volume()
        self.battery_gauge.update_from_state(state)
        self.noise_control.update_from_state(state)
        self.eq_widget.update_from_state(state)
        self.device_bar.set_active_model(state.profile.display_name)

        if self.tray_icon and self.tray_battery_action:
            if state.battery_level >= 0:
                self.tray_battery_action.setText(f"Battery: {state.battery_level}%")
            elif state.battery_left >= 0:
                self.tray_battery_action.setText(
                    f"L:{state.battery_left}% R:{state.battery_right}% C:{state.battery_case}%"
                )

        mode_desc = "Simulated" if self.bridge.simulate else "Hardware"
        msg = (
            f"Device: {state.profile.display_name} · Mode: {mode_desc} · "
            f"Noise: {state.noise_mode_name} · EQ: {state.eq_preset_name} · Theme: {self.palette.scheme_name}"
        )
        if getattr(state, "protocol_warning", ""):
            msg = f"⚠ {state.protocol_warning}"
        self.status_bar.showMessage(msg)

    def _on_health_updated(self, report):
        readings = []
        try:
            comp = "single"
            if report and report.components:
                comp = "single" if "single" in report.components else next(iter(report.components))
            device_id = self.bridge.controller.state.bt_address or self.bridge.controller.state.device_name
            readings = self.bridge.health_tracker.get_readings(device_id, comp, limit=200)
        except Exception:
            pass
        self.health_panel.update_from_report(report, readings=readings)

    def _on_connection_changed(self, connected: bool, message: str):
        self.device_bar.update_connection_state(connected, message)
        if connected or message == "Disconnected":
            self.connection_banner.hide()
        else:
            hint = "" if self.bridge.simulate else "  Tick “Sim” to explore without a device."
            self.connection_banner.setText(f"{message}{hint}")
            self.connection_banner.show()
        self.status_bar.showMessage(f"Status: {message}")

    def _on_error_occurred(self, error_msg: str):
        self.status_bar.showMessage(f"Error: {error_msg}", 6000)
        if "EQ" in error_msg or "TUNEDECK_EXPERIMENTAL" in error_msg:
            self.eq_widget.set_notice(error_msg, is_error=True)
        if hasattr(self, "toast_stack"):
            self.toast_stack.push("Notice", error_msg, duration_ms=3400)

    def _on_power_off_completed(self):
        self.status_bar.showMessage("Device safely powered off", 8000)
        if hasattr(self, "toast_stack"):
            self.toast_stack.push("Power Off", "Device safely powered off")
        if self.tray_icon:
            self.tray_icon.showMessage(
                "TuneDeck", "Device has powered off.", QSystemTrayIcon.MessageIcon.Information, 3000
            )

    def _on_save_shortcut(self):
        self.bridge.save_eq_to_config(self.eq_widget.current_bands)
        self.status_bar.showMessage("Equalizer curve saved to config.json", 4000)
        if hasattr(self, "toast_stack"):
            self.toast_stack.push("Saved EQ", "Equalizer curve written to config.json")

    def _reposition_toasts(self) -> None:
        if not hasattr(self, "toast_stack") or not self.toast_stack.isVisible():
            return
        w = 320
        self.toast_stack.setFixedWidth(w)
        self.toast_stack.adjustSize()
        h = self.toast_stack.sizeHint().height()
        sb_h = self.status_bar.height() if self.status_bar else 24
        x = max(16, self.width() - w - 20)
        y = max(72, self.height() - sb_h - h - 14)
        self.toast_stack.setGeometry(x, y, w, h)
        self.toast_stack.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reposition_toasts()

    def build_command_items(self) -> list[CommandItem]:
        """Build cmdk command palette actions dynamically from current device & Lua config."""
        items: list[CommandItem] = [
            CommandItem("tab_sound", "Sound & EQ Studio", "Navigate", "View noise control & 10-band spline EQ", "sliders", callback=lambda: self.open_tab("sound")),
            CommandItem("tab_health", "Battery Health & Analytics", "Navigate", "View cycle count & telemetry chart", "health", callback=lambda: self.open_tab("health")),
            CommandItem("open_deck", "Toggle Quick Control Deck", "Deck", "Show or hide compact tray deck", "sparkles", callback=self._on_deck_requested),
            CommandItem("save_eq", "Save EQ Curve", "Equalizer", "Persist active curve to config.json", "sliders", callback=self._on_save_shortcut),
            CommandItem("toggle_theme", "Toggle System Theme Sync", "Theme", "Switch between desktop accent and JBL Onyx", "lua", callback=lambda: self.device_bar.theme_btn.toggle()),
            CommandItem("toggle_sim", "Toggle Simulation Mode", "Device", "Switch between simulator and Bluetooth", "headphones", callback=lambda: self.device_bar.sim_check.toggle()),
        ]
        prof = self.bridge.current_profile
        for mode, icon_k, ok in (
            (NoiseMode.ANC, "anc", prof.has_anc),
            (NoiseMode.AMBIENT_AWARE, "ambient", prof.has_ambient_aware),
            (NoiseMode.TALKTHRU, "talkthru", prof.has_talkthru),
            (NoiseMode.OFF, "off", True),
        ):
            if ok:
                label = mode.name.replace("_", " ").title()
                items.append(
                    CommandItem(
                        f"noise_{mode.name.lower()}",
                        f"Noise Mode: {label}",
                        "Noise",
                        f"Switch {prof.display_name} to {label}",
                        icon_k,
                        callback=lambda m=mode: self.bridge.set_noise_mode(m),
                    )
                )
        for preset in (EQPreset.FLAT, EQPreset.JAZZ, EQPreset.VOCAL, EQPreset.BASS, EQPreset.CLUB):
            items.append(
                CommandItem(
                    f"eq_{preset.name.lower()}",
                    f"EQ Preset: {preset.name.title()}",
                    "Equalizer",
                    "Apply built-in EQ curve",
                    "music",
                    callback=lambda p=preset: self.bridge.set_eq_preset(p),
                )
            )
        snap = self._lua_engine.snapshot
        for pre in snap.presets:
            items.append(
                CommandItem(
                    f"lua_eq_{pre.id}",
                    f"Lua Preset: {pre.name}",
                    "Lua EQ",
                    f"Trim {pre.headroom_db:.1f} dB",
                    "lua",
                    callback=lambda b=list(pre.bands), n=pre.name: (
                        self.bridge.set_all_eq_bands(b),
                        self.toast_stack.push(n, "Applied Lua EQ preset"),
                    ),
                )
            )
        for m in SUPPORTED_MODELS:
            items.append(
                CommandItem(
                    f"model_{m.model_id}",
                    m.display_name,
                    "Models",
                    m.category.value,
                    "headphones",
                    callback=lambda name=m.display_name: self.bridge.switch_model(name),
                )
            )
        return items

    def open_command_palette(self) -> None:
        """Open the cmdk-inspired Ctrl+K command palette centered over Studio."""
        dlg = CommandPaletteDialog(self.build_command_items(), self.palette, parent=self)
        geo = self.geometry()
        dlg.move(
            geo.x() + max(0, (geo.width() - dlg.width()) // 2),
            geo.y() + max(40, (geo.height() - dlg.height()) // 3),
        )
        dlg.exec()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowActivate:
            self.device_spotlight.sync_volume()
        super().changeEvent(event)

    def closeEvent(self, event):
        if hasattr(self, "_theme_reload_timer"):
            self._theme_reload_timer.stop()
        if hasattr(self, "toast_stack"):
            self.toast_stack.clear_all()
        if hasattr(self, "device_spotlight"):
            self.device_spotlight.shutdown()
        if self.tray_icon is not None:
            self.tray_icon.hide()

        # Disconnect bridge signals so closing a hosted window never leaves stale slots
        # firing into destroyed widgets while SidebarWindow keeps the bridge alive.
        for sig, slot in (
            (self.bridge.signals.state_updated, self._on_state_updated),
            (self.bridge.signals.health_updated, self._on_health_updated),
            (self.bridge.signals.connection_changed, self._on_connection_changed),
            (self.bridge.signals.error_occurred, self._on_error_occurred),
            (self.bridge.signals.power_off_completed, self._on_power_off_completed),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

        if self._standalone:
            # Release RFCOMM synchronously BEFORE asking Quick Deck daemon to reclaim
            if not self.bridge.simulate:
                self.bridge.disconnect_and_wait(timeout=2.0)
            try:
                from ..sidebar_main import get_ipc_socket_path, send_ipc_command
                send_ipc_command("reclaim", get_ipc_socket_path())
            except Exception:
                pass
        elif self._on_closed_cb is not None:
            self._on_closed_cb()
        super().closeEvent(event)

    def open_tab(self, tab_name: str) -> None:
        """Select a specific section ('sound', 'eq', or 'health') on launch."""
        name = (tab_name or "sound").lower()
        if name == "health":
            self.tabs.setCurrentIndex(1)
        else:
            self.tabs.setCurrentIndex(0)
            if name == "eq":
                scroll = self.tabs.widget(0)
                if hasattr(scroll, "ensureWidgetVisible"):
                    scroll.ensureWidgetVisible(self.eq_widget)
                self.eq_widget.setFocus()
