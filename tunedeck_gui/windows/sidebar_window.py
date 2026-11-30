"""
Hyprland / Wayland Quick Settings Control Deck for TuneDeck.

Designed to feel like an integrated system Quick Settings deck anchored beside
Caelestia's bottom-left tray — not an individual application window:
- Top bar: [Battery % pill] + circular icon tools (Customize, Full EQ, Edit Lua, Reload)
- Track sliders: Circular icon buttons + sleek filled grooves with white thumb knobs
- 2-column Pill Tile Grid: Core split tiles (Noise Mode ->, EQ Curve ->) + Lua Quick Actions
- Inline QStackedWidget sub-pages (Noise Control modes, Mini-Curve EQ Presets, Icon Customizer)
- Deep links complicated multi-band 10-slider EQ & Battery Health into full TuneDeck app
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from typing import Optional

from PySide6.QtCore import QEvent, QFileSystemWatcher, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QKeyEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from jblpc.controller import HeadsetState, experimental_commands_enabled
from jblpc.lua_engine import LuaConfigSnapshot, LuaEngine, ensure_default_lua_config
from jblpc.protocol import NoiseMode, get_config_file, load_config, save_config
from jblpc.system_audio import (
    find_audio_mixer_cmd,
    get_system_volume,
    open_path_with_default_app,
    set_system_volume as os_set_system_volume,
    toggle_system_mute,
)

from ..bridge import GuiControllerBridge
from ..caelestia_theme import (
    SidebarPalette,
    build_sidebar_stylesheet,
    get_caelestia_scheme_path,
    resolve_sidebar_palette,
)
from ..icons import get_qicon, render_icon_pixmap, render_mini_eq_icon, resolve_icon_key
from ..widgets.fancy_controls import (
    ActionDockContainer,
    BatteryPillButton,
    DeckPillTile,
    DeckTrackSlider,
    IconCustomizerSheet,
    PresetCurvePill,
)
from ..widgets.noise_control import NoiseControlWidget


def create_dynamic_tray_icon(
    battery: int = -1,
    connected: bool = False,
    noise_mode: NoiseMode = NoiseMode.OFF,
    accent_hex: str = "#FF6600",
) -> QIcon:
    """Render a crisp 64x64 tray icon with battery ring, headphone silhouette, and ANC dot."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    if not connected:
        ring_color = QColor("#636A7E")
    elif 0 <= battery <= 20:
        ring_color = QColor("#FF3D57")
    elif 0 <= battery <= 50:
        ring_color = QColor("#FFD600")
    else:
        ring_color = QColor(accent_hex)

    track_pen = QPen(QColor(255, 255, 255, 42), 5.0)
    track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(track_pen)
    p.drawArc(6, 6, size - 12, size - 12, 0, 360 * 16)

    pct = 100 if (connected and battery < 0) else max(0, min(100, battery))
    if connected and pct > 0:
        arc_pen = QPen(ring_color, 5.5)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.drawArc(6, 6, size - 12, size - 12, 90 * 16, int(-(pct / 100.0) * 360 * 16))

    glyph_color = QColor("#FFFFFF") if connected else QColor("#9AA0B2")
    glyph_pen = QPen(glyph_color, 4.0)
    glyph_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(glyph_pen)
    p.drawArc(18, 17, 28, 24, 0, 180 * 16)
    p.setBrush(glyph_color)
    p.drawRoundedRect(15, 31, 7, 13, 3, 3)
    p.drawRoundedRect(42, 31, 7, 13, 3, 3)

    if connected and noise_mode != NoiseMode.OFF:
        dot_color = QColor("#00E5FF") if noise_mode == NoiseMode.ANC else QColor("#00E676")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_color)
        p.drawEllipse(28, 46, 8, 8)

    p.end()
    return QIcon(pm)


def _read_pipewire_volume() -> tuple[Optional[int], bool]:
    """Cross-platform alias returning (volume_pct, muted) from the OS audio backend."""
    return get_system_volume()


class SidebarWindow(QMainWindow):
    """System-tray Quick Settings Deck anchored seamlessly beside Caelestia's panel."""

    _lua_ui_cmd = Signal(str)

    PAGE_MAIN = 0
    PAGE_NOISE = 1
    PAGE_EQ = 2
    PAGE_CUSTOMIZE = 3

    def __init__(
        self,
        bridge: GuiControllerBridge,
        lua_engine: Optional[LuaEngine] = None,
        daemon_mode: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.bridge = bridge
        self.daemon_mode = daemon_mode
        ensure_default_lua_config()
        self.lua = lua_engine or LuaEngine()
        self.lua_snapshot: LuaConfigSnapshot = self.lua.reload()
        self.palette: SidebarPalette = resolve_sidebar_palette(
            caelestia_sync=self.lua_snapshot.sidebar.caelestia_sync,
            lua_overrides=self.lua_snapshot.theme,
        )

        self._was_connected = False
        self._last_battery = -1
        self._customize_mode = False
        self._active_preset_id: Optional[str] = None
        self._tray_accent_override: Optional[str] = None
        self._action_states: dict[str, bool] = {}
        self._last_hotplug_attempt: float = 0.0
        self._shown_ts: float = 0.0
        self._pointer_inside: bool = False
        self._full_gui_proc: Optional[subprocess.Popen] = None
        self._last_tray_sig: Optional[tuple] = None
        self._last_menu_sig: Optional[tuple] = None
        self._tray_status_act: Optional[QAction] = None

        self._action_widgets: list[QWidget] = []
        self._preset_buttons: list[PresetCurvePill] = []
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[QMenu] = None
        self._tile_noise: Optional[DeckPillTile] = None
        self._tile_eq: Optional[DeckPillTile] = None

        self.setObjectName("tunedeck-sidebar")
        self.setWindowTitle("TuneDeck Sidebar")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._build_ui()
        self._setup_tray()
        self._setup_watchers()
        self._apply_lua_and_theme()
        self._connect_signals()
        self._sync_pipewire_volume()

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self._blur_timer = QTimer(self)
        self._blur_timer.setSingleShot(True)
        self._blur_timer.setInterval(220)
        self._blur_timer.timeout.connect(self._check_blur_hide)

        self._hotplug_timer = QTimer(self)
        self._hotplug_timer.timeout.connect(self._on_hotplug_tick)
        if self.daemon_mode and not self.bridge.simulate:
            self._hotplug_timer.start(3500)

    # ── UI Construction ──────────────────────────────────────────────────────

    def _make_circle_btn(self, icon_key: str, tip: str, checkable: bool = False) -> QPushButton:
        btn = QPushButton()
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        btn.setFixedSize(34, 34)
        btn.setObjectName("circleIconBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty("iconKey", icon_key)
        return btn

    def _build_ui(self) -> None:
        self._root = QWidget()
        self._root.setObjectName("sidebarRoot")
        self._root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(self._root)

        outer = QVBoxLayout(self._root)
        outer.setContentsMargins(16, 15, 16, 16)
        outer.setSpacing(12)

        # ── Top Utility Row: [Battery Pill]  ...  [Customize] [Full EQ] [Lua] [Reload] ──
        top_row = QHBoxLayout()
        top_row.setSpacing(7)

        self._battery_pill = BatteryPillButton()
        self._battery_pill.clicked.connect(lambda: self._open_full_gui(tab="health"))
        top_row.addWidget(self._battery_pill)

        self._lbl_lua_badge = QLabel("")
        self._lbl_lua_badge.setVisible(False)
        top_row.addWidget(self._lbl_lua_badge)

        top_row.addStretch()

        self._btn_customize = self._make_circle_btn(
            "customize", "Customize Deck: drag tiles to reorder or click to edit icons", checkable=True
        )
        self._btn_customize.toggled.connect(self._on_customize_toggled)
        top_row.addWidget(self._btn_customize)

        self._btn_full_eq = self._make_circle_btn(
            "sliders", "Open Full TuneDeck App (10-Band EQ & Health)"
        )
        self._btn_full_eq.clicked.connect(lambda: self._open_full_gui(tab="eq"))
        top_row.addWidget(self._btn_full_eq)

        self._btn_lua = self._make_circle_btn("lua", "Edit ~/.config/tunedeck/init.lua")
        self._btn_lua.clicked.connect(self._open_lua_config)
        top_row.addWidget(self._btn_lua)

        self._btn_reload = self._make_circle_btn("refresh", "Reload init.lua & Caelestia palette")
        self._btn_reload.clicked.connect(self.reload_lua)
        top_row.addWidget(self._btn_reload)

        outer.addLayout(top_row)

        # Compatibility status labels (kept light for inline drawers / tooltips)
        self._lbl_device = QLabel("JBL Headset")
        self._lbl_device.setVisible(False)
        self._safety_banner = QLabel("Hardware Safe Mode")
        self._safety_banner.setVisible(False)

        # Inline Toast Pill (shows briefly only when Lua emits toast or preset changes)
        self._toast_banner = QFrame()
        self._toast_banner.setObjectName("toastBanner")
        self._toast_banner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        tb_lay = QHBoxLayout(self._toast_banner)
        tb_lay.setContentsMargins(12, 5, 12, 5)
        self._toast_lbl = QLabel("")
        self._toast_lbl.setStyleSheet("font-size: 11px; font-weight: 600;")
        tb_lay.addWidget(self._toast_lbl)
        self._toast_banner.setVisible(False)
        outer.addWidget(self._toast_banner)

        # ── Inline Multi-Page Deck Stack ─────────────────────────────────────
        self._stack = QStackedWidget()
        outer.addWidget(self._stack)

        # Page 0: Main Quick Settings Deck
        self._page_main = QWidget()
        main_lay = QVBoxLayout(self._page_main)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(10)

        # Customize mode helper strip (hidden normally)
        self._customize_bar = QHBoxLayout()
        self._customize_bar_frame = QFrame()
        self._customize_bar_frame.setObjectName("deckUtilityPill")
        cb_lay = QHBoxLayout(self._customize_bar_frame)
        cb_lay.setContentsMargins(10, 4, 8, 4)
        cb_lay.setSpacing(6)
        cb_lbl = QLabel("Drag tiles · Click to edit")
        cb_lbl.setStyleSheet("font-size: 10px; font-weight: 600;")
        cb_lay.addWidget(cb_lbl, stretch=1)

        mixer_cmd = find_audio_mixer_cmd()
        if mixer_cmd:
            btn_mixer = QPushButton("Mixer")
            btn_mixer.setFixedHeight(22)
            btn_mixer.clicked.connect(lambda: subprocess.Popen(mixer_cmd, start_new_session=True))
            cb_lay.addWidget(btn_mixer)

        btn_log = QPushButton("Log")
        btn_log.setCheckable(True)
        btn_log.setFixedHeight(22)
        btn_log.toggled.connect(self._on_toggle_log)
        cb_lay.addWidget(btn_log)

        btn_reset = QPushButton("Reset")
        btn_reset.setFixedHeight(22)
        btn_reset.clicked.connect(self._reset_ui_customizations)
        cb_lay.addWidget(btn_reset)
        self._customize_bar_frame.setVisible(False)
        main_lay.addWidget(self._customize_bar_frame)

        # Drag-and-drop container holding sliders + 2-column pill grid
        self._dock = ActionDockContainer()
        self._dock.reordered.connect(self._on_actions_reordered)
        self._dock_lay = QVBoxLayout(self._dock)
        self._dock_lay.setContentsMargins(0, 0, 0, 0)
        self._dock_lay.setSpacing(10)

        # Primary PipeWire volume slider
        self._vol_bar = DeckTrackSlider(
            label="Volume",
            icon="volume",
            min_val=0,
            max_val=100,
            value=60,
            unit="%",
        )
        self._vol_bar.value_changed.connect(self._on_volume_changed)
        self._vol_bar.value_committed.connect(self._on_volume_committed)
        self._vol_bar.icon_clicked.connect(self._on_toggle_mute)
        self._dock_lay.addWidget(self._vol_bar)

        # Lua sliders container (placed right under System Volume, matching screenshot!)
        self._lua_sliders_box = QVBoxLayout()
        self._lua_sliders_box.setSpacing(10)
        self._dock_lay.addLayout(self._lua_sliders_box)

        # 2-Column Pill Tile Grid (Noise -> + EQ -> + Lua Quick Actions!)
        self._tile_grid = QGridLayout()
        self._tile_grid.setSpacing(10)
        self._dock_lay.addLayout(self._tile_grid)

        main_lay.addWidget(self._dock)

        self._log_box = QPlainTextEdit()
        self._log_box.setReadOnly(True)
        self._log_box.setMaximumHeight(76)
        self._log_box.setStyleSheet("font-size: 9px; border-radius: 10px; padding: 6px;")
        self._log_box.setVisible(False)
        main_lay.addWidget(self._log_box)
        self._stack.addWidget(self._page_main)

        # Page 1: Noise Control Drawer (opens cleanly when clicking `->` on Noise tile)
        self._page_noise = QWidget()
        noise_lay = QVBoxLayout(self._page_noise)
        noise_lay.setContentsMargins(0, 0, 0, 0)
        noise_lay.setSpacing(10)
        self._btn_noise_back = self._add_subpage_header(noise_lay, "Noise Control")
        self._noise_widget = NoiseControlWidget()
        self._noise_widget.mode_changed.connect(self._on_noise_selected)
        noise_lay.addWidget(self._noise_widget)
        self._lbl_noise_device = QLabel("")
        self._lbl_noise_device.setStyleSheet("font-size: 10px; padding-left: 4px;")
        noise_lay.addWidget(self._lbl_noise_device)
        self._stack.addWidget(self._page_noise)

        # Page 2: EQ Curves Drawer (opens cleanly when clicking `->` on EQ tile)
        self._page_eq = QWidget()
        eq_lay = QVBoxLayout(self._page_eq)
        eq_lay.setContentsMargins(0, 0, 0, 0)
        eq_lay.setSpacing(10)
        btn_open_10band = QPushButton("10-Band App ↗")
        btn_open_10band.setFixedHeight(28)
        btn_open_10band.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_open_10band.clicked.connect(lambda: self._open_full_gui(tab="eq"))
        self._btn_eq_back = self._add_subpage_header(eq_lay, "Sound Profile", trailing_widget=btn_open_10band)
        self._lua_presets_layout = QVBoxLayout()
        self._lua_presets_layout.setSpacing(7)
        eq_lay.addLayout(self._lua_presets_layout)
        self._stack.addWidget(self._page_eq)

        # Page 3: Inline Icon & Tile Customizer
        self._icon_sheet = IconCustomizerSheet()
        self._icon_sheet.saved.connect(self._on_icon_customized)
        self._icon_sheet.cancelled.connect(lambda: self._switch_page(self.PAGE_MAIN))
        self._stack.addWidget(self._icon_sheet)
        for i in range(1, self._stack.count()):
            w = self._stack.widget(i)
            if w is not None:
                w.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)

        self._update_safety_banner()

    def _add_subpage_header(
        self,
        parent_layout: QVBoxLayout,
        title: str,
        trailing_widget: Optional[QWidget] = None,
    ) -> QPushButton:
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        back_btn = self._make_circle_btn("arrow_left", "Back to deck")
        back_btn.setFixedSize(30, 30)
        back_btn.clicked.connect(lambda: self._switch_page(self.PAGE_MAIN))
        hdr.addWidget(back_btn)
        lbl = QLabel(title)
        lbl.setStyleSheet("font-size: 13px; font-weight: 700;")
        hdr.addWidget(lbl, stretch=1)
        if trailing_widget is not None:
            hdr.addWidget(trailing_widget)
        parent_layout.addLayout(hdr)
        return back_btn

    def _switch_page(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for i in range(self._stack.count()):
            w = self._stack.widget(i)
            if w is not None:
                vpol = QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored
                w.setSizePolicy(QSizePolicy.Policy.Preferred, vpol)
                w.updateGeometry()
        self._fit_deck_geometry()

    # ── Watchers ─────────────────────────────────────────────────────────────

    def _setup_watchers(self) -> None:
        self._watcher = QFileSystemWatcher(self)
        watch_paths = []
        if self.lua.script_path.exists():
            watch_paths.append(str(self.lua.script_path))
        scheme_path = get_caelestia_scheme_path()
        if scheme_path.exists():
            watch_paths.append(str(scheme_path))
        cfg_path = get_config_file()
        if cfg_path.exists():
            watch_paths.append(str(cfg_path))
        if watch_paths:
            self._watcher.addPaths(watch_paths)

        self._reload_debounce = QTimer(self)
        self._reload_debounce.setSingleShot(True)
        self._reload_debounce.setInterval(200)
        self._reload_debounce.timeout.connect(self.reload_lua)
        self._watcher.fileChanged.connect(self._on_watched_file_changed)

    def _on_watched_file_changed(self, path: str) -> None:
        if os.path.exists(path) and path not in self._watcher.files():
            self._watcher.addPath(path)
        self._reload_debounce.start()

    # ── Tray Icon & Context Menu ─────────────────────────────────────────────

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = None
            return
        icon = create_dynamic_tray_icon(accent_hex=self._tray_accent_override or self.palette.accent)
        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("TuneDeck — JBL Quick Deck")
        self.tray_icon.activated.connect(self._on_tray_activated)
        self._rebuild_tray_menu()
        self.tray_icon.show()

    def _update_tray_icon(self, state: HeadsetState) -> None:
        if not self.tray_icon:
            return
        accent = self._tray_accent_override or self.palette.accent
        sig = (state.battery_level, state.connected, state.noise_mode, accent, state.device_name)
        if sig == self._last_tray_sig:
            return
        self._last_tray_sig = sig

        icon = create_dynamic_tray_icon(
            battery=state.battery_level,
            connected=state.connected,
            noise_mode=state.noise_mode,
            accent_hex=accent,
        )
        self.tray_icon.setIcon(icon)
        batt_str = f"{state.battery_level}%" if state.battery_level >= 0 else "--%"
        tip = (
            f"TuneDeck — {state.device_name} ({batt_str}, {state.noise_mode_name})"
            if state.connected
            else "TuneDeck — Disconnected"
        )
        self.tray_icon.setToolTip(tip)

    def _rebuild_tray_menu(self, force: bool = False) -> None:
        if not self.tray_icon:
            return
        state = self.bridge.controller.state
        batt_str = f"{state.battery_level}%" if state.battery_level >= 0 else "--%"
        status_txt = (
            f"{state.device_name} · {batt_str}"
            if state.connected
            else f"{state.device_name} (Offline)"
        )

        struct_sig = (
            self.palette.accent,
            self.palette.background,
            tuple((a.id, a.label, a.icon, a.hidden, self._action_states.get(a.id, bool(a.default))) for a in self.lua_snapshot.actions),
            tuple((p.id, p.name) for p in self.lua_snapshot.presets),
        )
        if not force and struct_sig == self._last_menu_sig and self._tray_status_act is not None:
            if self._tray_status_act.text() != status_txt:
                self._tray_status_act.setText(status_txt)
            return
        self._last_menu_sig = struct_sig

        menu = QMenu()
        menu.setStyleSheet(build_sidebar_stylesheet(self.palette))

        hdr_act = QAction(get_qicon("headphones", 18, self.palette.accent), status_txt, menu)
        hdr_act.setEnabled(False)
        self._tray_status_act = hdr_act
        menu.addAction(hdr_act)

        open_sb = QAction(get_qicon("sparkles", 18, self.palette.accent), "Toggle Quick Deck", menu)
        open_sb.triggered.connect(self.toggle_sidebar)
        menu.addAction(open_sb)
        menu.addSeparator()

        noise_menu = menu.addMenu(get_qicon("anc", 18, self.palette.text_primary), "Noise Control")
        for mode, icon_k in (
            (NoiseMode.ANC, "anc"),
            (NoiseMode.AMBIENT_AWARE, "ambient"),
            (NoiseMode.TALKTHRU, "talkthru"),
            (NoiseMode.OFF, "off"),
        ):
            act = QAction(
                get_qicon(icon_k, 18, self.palette.text_primary),
                mode.name.replace("_", " ").title(),
                noise_menu,
            )
            act.triggered.connect(lambda _=False, m=mode: self.bridge.set_noise_mode(m))
            noise_menu.addAction(act)

        visible_actions = [a for a in self.lua_snapshot.actions if not a.hidden and a.kind != "slider"]
        if visible_actions:
            act_menu = menu.addMenu(get_qicon("bolt", 18, self.palette.text_primary), "Quick Actions")
            for a in visible_actions:
                ik = resolve_icon_key(a.icon, a.id, a.label)
                qact = QAction(get_qicon(ik, 18, self.palette.text_primary), a.label, act_menu)
                if a.kind == "toggle":
                    qact.setCheckable(True)
                    qact.setChecked(self._action_states.get(a.id, bool(a.default)))
                    qact.toggled.connect(lambda chk=False, aid=a.id: self._trigger_lua_action(aid, value=chk))
                else:
                    qact.triggered.connect(lambda _=False, aid=a.id: self._trigger_lua_action(aid))
                act_menu.addAction(qact)

        if self.lua_snapshot.presets:
            pre_menu = menu.addMenu(get_qicon("sliders", 18, self.palette.text_primary), "EQ Curves")
            for p in self.lua_snapshot.presets:
                qp = QAction(render_mini_eq_icon(p.bands, self.palette.accent), p.name, pre_menu)
                qp.triggered.connect(lambda _=False, pr=p: self._apply_lua_preset(pr))
                pre_menu.addAction(qp)

        menu.addSeparator()
        menu.addAction(
            get_qicon("sliders", 18, self.palette.text_primary),
            "Full EQ & Settings…",
            lambda: self._open_full_gui(tab="eq"),
        )
        menu.addAction(
            get_qicon("health", 18, self.palette.text_primary),
            "Battery Health…",
            lambda: self._open_full_gui(tab="health"),
        )
        menu.addAction(get_qicon("lua", 18, self.palette.text_primary), "Edit init.lua", self._open_lua_config)
        menu.addAction(get_qicon("refresh", 18, self.palette.text_primary), "Reload Lua", self.reload_lua)
        menu.addSeparator()
        menu.addAction(get_qicon("power", 18, self.palette.error), "Quit TuneDeck", self._quit_app)

        self._tray_menu = menu
        self.tray_icon.setContextMenu(menu)

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_sidebar()

    # ── Dynamic Deck Grid & Preset Drawer ────────────────────────────────────

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                w = item.widget()
                w.hide()
                w.deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _rebuild_lua_cards(self) -> None:
        self._clear_layout(self._lua_sliders_box)
        self._clear_layout(self._tile_grid)
        self._clear_layout(self._lua_presets_layout)
        self._action_widgets.clear()
        self._preset_buttons.clear()
        self._tile_noise = None
        self._tile_eq = None

        visible_actions = [
            a for a in self.lua_snapshot.actions
            if not a.hidden or self._customize_mode
        ]

        # 1. Lua sliders right below System Volume (GNOME slider stack)
        sliders = [a for a in visible_actions if a.kind == "slider"]
        for act in sliders:
            init_v = int(act.default) if act.default is not None else act.min_val
            bar = DeckTrackSlider(
                label=act.label,
                icon=act.icon or "sliders",
                min_val=act.min_val,
                max_val=act.max_val,
                value=init_v,
                unit=act.unit,
                action_id=act.id,
            )
            bar.set_palette(self.palette)
            bar.set_customize_mode(self._customize_mode)
            bar.value_committed.connect(lambda v, aid=act.id: self._trigger_lua_action(aid, value=v))
            bar.customize_clicked.connect(lambda aid=act.id: self._open_icon_customizer(aid))
            self._lua_sliders_box.addWidget(bar)
            self._action_widgets.append(bar)

        # 2. 2-Column Pill Grid: Core split tiles + Lua quick actions
        state = self.bridge.controller.state
        tiles_to_place: list[QWidget] = []

        has_any_noise = (
            state.profile.has_anc or state.profile.has_ambient_aware or state.profile.has_talkthru
        )
        if has_any_noise:
            noise_icon = {
                NoiseMode.ANC: "anc",
                NoiseMode.AMBIENT_AWARE: "ambient",
                NoiseMode.TALKTHRU: "talkthru",
                NoiseMode.OFF: "off",
            }.get(state.noise_mode, "anc")
            self._tile_noise = DeckPillTile(
                action_id="__core_noise",
                label="Noise Mode",
                subtitle=state.noise_mode_name if state.connected else "Offline",
                icon=noise_icon,
                kind="button",
                checked=(state.connected and state.noise_mode != NoiseMode.OFF),
                expandable=True,
                customizable=False,
                pal=self.palette,
            )
            self._tile_noise.primary_clicked.connect(lambda *_: self._cycle_core_noise())
            self._tile_noise.arrow_clicked.connect(lambda *_: self._switch_page(self.PAGE_NOISE))
            tiles_to_place.append(self._tile_noise)

        if self.lua_snapshot.presets:
            cfg_preset = None
            try:
                cfg_preset = load_config().get("eq_preset")
            except Exception:
                pass
            active_name = next(
                (p.name for p in self.lua_snapshot.presets if p.id == self._active_preset_id),
                cfg_preset or state.eq_preset_name or "Custom",
            )
            self._tile_eq = DeckPillTile(
                action_id="__core_eq",
                label="EQ Curve",
                subtitle=active_name,
                icon="sliders",
                kind="button",
                checked=(state.connected and self._active_preset_id is not None),
                expandable=True,
                customizable=False,
                pal=self.palette,
            )
            self._tile_eq.primary_clicked.connect(lambda *_: self._cycle_eq_preset())
            self._tile_eq.arrow_clicked.connect(lambda *_: self._switch_page(self.PAGE_EQ))
            tiles_to_place.append(self._tile_eq)

        # Append Lua quick action pills
        if not self.lua_snapshot.ok:
            err = QLabel(f"Lua error: {self.lua_snapshot.error}")
            err.setWordWrap(True)
            err.setStyleSheet(f"color: {self.palette.error}; font-size: 10px;")
            self._lua_sliders_box.addWidget(err)
        else:
            for act in visible_actions:
                if act.kind == "slider":
                    continue
                checked = self._action_states.get(act.id, bool(act.default))
                tile = DeckPillTile(
                    action_id=act.id,
                    label=act.label,
                    subtitle=act.subtitle,
                    icon=act.icon or "sparkles",
                    kind=act.kind,
                    checked=checked,
                    expandable=False,
                    customizable=True,
                    pal=self.palette,
                )
                tile.setToolTip(act.description or act.label)
                tile.set_customize_mode(self._customize_mode)
                tile.primary_clicked.connect(self._on_action_tile_triggered)
                tile.customize_requested.connect(self._open_icon_customizer)
                tiles_to_place.append(tile)
                self._action_widgets.append(tile)

        for idx, widget in enumerate(tiles_to_place):
            self._tile_grid.addWidget(widget, idx // 2, idx % 2)

        # 3. Populate EQ Presets Sub-Page
        if not self.lua_snapshot.presets:
            hint = QLabel("No presets in ~/.config/tunedeck/init.lua")
            hint.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 11px;")
            self._lua_presets_layout.addWidget(hint)
        else:
            for pre in self.lua_snapshot.presets:
                pill = PresetCurvePill(pre)
                pill.set_state(pre.id == self._active_preset_id, self.palette)
                pill.clicked.connect(self._apply_lua_preset)
                self._lua_presets_layout.addWidget(pill)
                self._preset_buttons.append(pill)

        self._fit_deck_geometry()

    def _cycle_core_noise(self) -> None:
        state = self.bridge.controller.state
        prof = state.profile
        modes = [
            m for m, cap in (
                (NoiseMode.ANC, prof.has_anc),
                (NoiseMode.AMBIENT_AWARE, prof.has_ambient_aware),
                (NoiseMode.TALKTHRU, prof.has_talkthru),
                (NoiseMode.OFF, True),
            ) if cap
        ]
        if not modes:
            return
        idx = modes.index(state.noise_mode) if state.noise_mode in modes else -1
        nxt = modes[(idx + 1) % len(modes)]
        self._on_noise_selected(nxt)

    def _cycle_eq_preset(self) -> None:
        presets = self.lua_snapshot.presets
        if not presets:
            return
        ids = [p.id for p in presets]
        idx = ids.index(self._active_preset_id) if self._active_preset_id in ids else -1
        self._apply_lua_preset(presets[(idx + 1) % len(presets)])

    def _on_action_tile_triggered(self, action_id: str, value) -> None:
        if value is not None:
            self._action_states[action_id] = bool(value)
        self._trigger_lua_action(action_id, value=value)

    def _on_customize_toggled(self, checked: bool) -> None:
        self._customize_mode = checked
        self._customize_bar_frame.setVisible(checked)
        self._dock.set_customize_mode(checked)
        self._vol_bar.set_customize_mode(False)  # Core volume stays fixed at top
        if checked:
            self._switch_page(self.PAGE_MAIN)
        self._refresh_tool_icons()
        self._rebuild_lua_cards()

    def _on_toggle_log(self, checked: bool) -> None:
        self._log_box.setVisible(checked)
        self._fit_deck_geometry()

    def _open_icon_customizer(self, action_id: str) -> None:
        for act in self.lua_snapshot.actions:
            if act.id == action_id:
                self._icon_sheet.open_for(act, self.palette)
                self._switch_page(self.PAGE_CUSTOMIZE)
                break

    def _on_icon_customized(
        self, action_id: str, icon: str, label: str, subtitle: str, hidden: bool
    ) -> None:
        self.lua.update_ui_override(
            action_id=action_id, icon=icon, label=label, subtitle=subtitle, hidden=hidden
        )
        self.reload_lua()
        self._switch_page(self.PAGE_MAIN)
        self._show_toast(f"Saved '{label}'", "Updated")

    def _on_actions_reordered(self, dragged_id: str, target_id: str) -> None:
        order = [a.id for a in self.lua_snapshot.actions]
        if dragged_id not in order or target_id not in order:
            return
        src_i, dst_i = order.index(dragged_id), order.index(target_id)
        order.insert(dst_i, order.pop(src_i))
        self.lua.update_ui_override(action_order=order)
        self.reload_lua()

    def _reset_ui_customizations(self) -> None:
        self.lua.update_ui_override(reset=True)
        self.reload_lua()
        self._show_toast("Deck Reset", "Defaults restored")

    # ── Theme Sync ───────────────────────────────────────────────────────────

    def _refresh_tool_icons(self) -> None:
        for btn in (
            self._btn_customize,
            self._btn_full_eq,
            self._btn_lua,
            self._btn_reload,
            self._btn_noise_back,
            self._btn_eq_back,
        ):
            key = btn.property("iconKey")
            col = self.palette.accent_text if (btn.isCheckable() and btn.isChecked()) else self.palette.text_primary
            btn.setIcon(QIcon(render_icon_pixmap(key, size=15, color_hex=col)))

    def _extra_qss(self) -> str:
        p = self.palette
        return f"""
#deckUtilityPill {{
    background-color: {p.surface_alt};
    border: none;
    border-radius: 17px;
}}
#deckUtilityPill:hover {{
    background-color: {p.hover};
}}

QPushButton#circleIconBtn {{
    background-color: {p.surface_alt};
    border: none;
    border-radius: 17px;
    padding: 0px;
}}
QPushButton#circleIconBtn:hover {{
    background-color: {p.hover};
}}
QPushButton#circleIconBtn:checked {{
    background-color: {p.accent};
}}

#modeChip {{
    background-color: {p.surface_alt};
    border: none;
    border-radius: 14px;
}}
#modeChip:hover {{
    background-color: {p.hover};
}}
#modeChipActive {{
    background-color: {p.accent};
    border: none;
    border-radius: 14px;
}}
#modeChipDisabled {{
    background-color: {p.surface};
    border: none;
    border-radius: 14px;
}}

#presetPill {{
    background-color: {p.surface_alt};
    border: none;
    border-radius: 16px;
}}
#presetPill:hover {{
    background-color: {p.hover};
}}
#presetPillActive {{
    background-color: {p.accent};
    border: none;
    border-radius: 16px;
}}

#toastBanner {{
    background-color: {p.surface_alt};
    border: 1px solid {p.accent};
    border-radius: 14px;
}}

QLineEdit {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 10px;
    padding: 6px 10px;
    color: {p.text_primary};
    font-size: 12px;
}}
QLineEdit:focus {{
    border-color: {p.accent};
}}
"""

    def _apply_lua_and_theme(self) -> None:
        sb = self.lua_snapshot.sidebar
        prev_scheme = self.palette.scheme_name if hasattr(self, "palette") else ""
        self.palette = resolve_sidebar_palette(
            caelestia_sync=sb.caelestia_sync,
            lua_overrides=self.lua_snapshot.theme,
        )
        self.setStyleSheet(build_sidebar_stylesheet(self.palette, opacity=sb.opacity) + self._extra_qss())

        self._noise_widget.apply_palette(
            self.palette.accent,
            self.palette.text_muted,
            self.palette.accent_text,
            self.palette.text_primary,
            self.palette.text_secondary,
        )
        self._vol_bar.set_palette(self.palette)
        state = self.bridge.controller.state
        self._battery_pill.update_state(state.battery_level, state.connected, self.palette, state.device_name)
        self._refresh_tool_icons()
        self._update_safety_banner()
        self._rebuild_lua_cards()
        self._update_tray_icon(state)
        self._rebuild_tray_menu()
        self._fit_deck_geometry()

        if prev_scheme and prev_scheme != self.palette.scheme_name:
            self._run_lua_hook("on_theme_change", {"scheme": self.palette.scheme_name, "accent": self.palette.accent})

    def _update_safety_banner(self) -> None:
        if experimental_commands_enabled():
            self._safety_banner.setText("Experimental EQ writes active (TUNEDECK_EXPERIMENTAL=1)")
        else:
            self._safety_banner.setText("Hardware Safe Mode · ANC, battery & digital headroom protected")

    def _fit_deck_geometry(self) -> None:
        sb = self.lua_snapshot.sidebar
        w = sb.width
        self.setFixedWidth(w)
        self._root.adjustSize()
        hint_h = max(210, self._root.sizeHint().height())
        h = max(hint_h, 240)

        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.setFixedSize(w, h)
            return
        geo = screen.availableGeometry()
        h = min(h, max(240, geo.height() - 28))

        self.setFixedSize(w, h)
        # Wayland compositors ignore client move() and use compositor rules; keep desktop X11/Windows anchored cleanly
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and not sys.platform.startswith("win"):
            return

        anchor = sb.anchor
        has_caelestia = bool(get_caelestia_scheme_path().exists())
        margin_left = sb.margin_left if (has_caelestia or sb.margin_left != 72) else sb.margin
        if anchor == "auto":
            anchor = "bottom-right"

        if anchor == "bottom-left":
            x = geo.x() + margin_left
            y = geo.y() + geo.height() - h - sb.margin_bottom
        elif anchor == "bottom-right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + geo.height() - h - sb.margin_bottom
        elif anchor == "right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + sb.margin
        else:
            x = geo.x() + margin_left
            y = geo.y() + sb.margin

        self.move(x, y)

    # ── Signals & Handlers ───────────────────────────────────────────────────

    def _connect_signals(self) -> None:
        self.bridge.signals.state_updated.connect(self._on_state_updated)
        self.bridge.signals.connection_changed.connect(self._on_connection_changed)
        self.bridge.signals.error_occurred.connect(self._on_error)
        self._lua_ui_cmd.connect(self._handle_lua_ui_cmd)

    def _show_toast(self, title: str, body: str = "") -> None:
        msg = f"{title} · {body}" if (title and body) else (title or body)
        if not msg:
            return
        self._toast_lbl.setText(msg)
        self._toast_banner.setVisible(True)
        self._fit_deck_geometry()
        self._toast_timer.start(2400)

    def _hide_toast(self) -> None:
        self._toast_banner.setVisible(False)
        self._fit_deck_geometry()

    def _append_log(self, text: str) -> None:
        self._log_box.appendPlainText(text)

    def reload_lua(self) -> None:
        self.lua_snapshot = self.lua.reload()
        self._apply_lua_and_theme()
        self._append_log("Reloaded init.lua & Caelestia palette")

    def _device_dict(self, state: HeadsetState) -> dict:
        return {
            "name": state.device_name,
            "address": state.bt_address,
            "model_id": state.profile.model_id,
            "protocol_family": state.profile.protocol_family.name.lower(),
            "connected": state.connected,
            "battery": state.battery_level,
            "noise_mode": state.noise_mode_name,
            "eq_preset": state.eq_preset_name,
            "eq_bands": list(state.eq_bands),
            "has_anc": state.profile.has_anc,
            "has_ambient_aware": state.profile.has_ambient_aware,
            "has_talkthru": state.profile.has_talkthru,
            "experimental_enabled": experimental_commands_enabled(),
        }

    def _run_lua_hook(self, hook_name: str, data: dict) -> None:
        actions, err = self.lua.trigger_hook(hook_name, data)
        if err:
            self._append_log(f"Lua {hook_name} error: {err}")
        if actions:
            self.lua.apply_actions(
                actions,
                self.bridge.controller,
                log_fn=self._append_log,
                ui_callback=self._lua_ui_cmd.emit,
            )

    def _handle_lua_ui_cmd(self, cmd: str) -> None:
        if cmd == "show":
            self.show_sidebar()
        elif cmd == "hide":
            self.hide()
        elif cmd.startswith("badge:"):
            txt = cmd.split(":", 1)[1].strip()
            self._lbl_lua_badge.setText(txt)
            self._lbl_lua_badge.setVisible(bool(txt))
            if txt:
                self._lbl_lua_badge.setStyleSheet(
                    f"font-size: 10px; font-weight: 700; padding: 3px 9px; border-radius: 10px; "
                    f"background-color: {self.palette.accent}; color: {self.palette.accent_text};"
                )
        elif cmd.startswith("toast:"):
            raw = cmd.split(":", 1)[1]
            title, _, body = raw.partition("|")
            self._show_toast(title, body)
        elif cmd.startswith("tray_notify:"):
            raw = cmd.split(":", 1)[1]
            title, _, body = raw.partition("|")
            if self.tray_icon:
                self.tray_icon.showMessage(
                    title or "TuneDeck", body, QSystemTrayIcon.MessageIcon.Information, 3500
                )
        elif cmd.startswith("tray_accent:"):
            hex_col = cmd.split(":", 1)[1].strip()
            self._tray_accent_override = hex_col if hex_col else None
            self._update_tray_icon(self.bridge.controller.state)

    def _trigger_lua_action(self, action_id: str, value=None) -> None:
        state = self.bridge.controller.state
        payload = {"action_id": action_id, "device": self._device_dict(state)}
        if value is not None:
            payload["value"] = value
        self._run_lua_hook("on_action", payload)

    def _apply_lua_preset(self, preset) -> None:
        self._active_preset_id = preset.id
        expected = len(self.bridge.controller.state.profile.eq_band_frequencies)
        bands = preset.bands[:expected]
        if len(bands) < expected:
            bands = bands + [0] * (expected - len(bands))
        self.bridge.set_all_eq_bands(bands)
        try:
            cfg = load_config()
            cfg["eq_preset"] = preset.name
            cfg["eq_bands"] = list(bands)
            save_config(cfg)
        except Exception:
            pass
        for pill in self._preset_buttons:
            pill.set_state(pill.preset.id == preset.id, self.palette)
        if self._tile_eq is not None:
            self._tile_eq.set_meta(subtitle=preset.name, checked=self.bridge.controller.connected)
        self._show_toast(preset.name, f"Trim {preset.headroom_db:.1f} dB")
        self._run_lua_hook("on_eq_change", {"preset": preset.name, "bands": bands})

    def _on_noise_selected(self, mode: NoiseMode) -> None:
        self.bridge.set_noise_mode(mode)
        self._run_lua_hook("on_noise_mode", {"mode": mode.name.lower()})

    def _on_volume_changed(self, value: int) -> None:
        os_set_system_volume(value)

    def _on_volume_committed(self, value: int) -> None:
        self._run_lua_hook("on_volume_change", {"volume": value})

    def _on_toggle_mute(self) -> None:
        toggle_system_mute()
        self._sync_pipewire_volume()

    def _sync_pipewire_volume(self) -> None:
        vol, muted = _read_pipewire_volume()
        self._vol_bar.set_muted(muted)
        if vol is not None:
            self._vol_bar.set_value(vol, emit=False)

    def _on_state_updated(self, state: HeadsetState) -> None:
        self._lbl_device.setText(state.device_name)
        mode_tag = "SIM" if self.bridge.simulate else "BT"
        self._lbl_noise_device.setText(
            f"{state.device_name} · {'Connected' if state.connected else 'Offline'} ({mode_tag})"
        )
        self._battery_pill.update_state(state.battery_level, state.connected, self.palette, state.device_name)
        self._update_tray_icon(state)
        self._rebuild_tray_menu()
        self._noise_widget.update_from_state(state)

        if self._tile_noise is not None:
            noise_icon = {
                NoiseMode.ANC: "anc",
                NoiseMode.AMBIENT_AWARE: "ambient",
                NoiseMode.TALKTHRU: "talkthru",
                NoiseMode.OFF: "off",
            }.get(state.noise_mode, "anc")
            self._tile_noise.set_meta(
                subtitle=state.noise_mode_name if state.connected else "Offline",
                icon=noise_icon,
                checked=(state.connected and state.noise_mode != NoiseMode.OFF),
            )
        if self._tile_eq is not None:
            self._tile_eq.set_meta(checked=(state.connected and self._active_preset_id is not None))

        if state.connected and not self._was_connected:
            self._was_connected = True
            self._rebuild_lua_cards()
            self._run_lua_hook("on_connect", {"device": self._device_dict(state)})
            if self.lua_snapshot.sidebar.auto_show and not self.isVisible():
                self.show_sidebar()
        elif not state.connected and self._was_connected:
            self._was_connected = False
            self._run_lua_hook("on_disconnect", {"device": self._device_dict(state)})
            if self.daemon_mode and self.lua_snapshot.sidebar.auto_hide and self.isVisible():
                self.hide()

        if state.battery_level >= 0 and state.battery_level != self._last_battery:
            self._last_battery = state.battery_level
            self._run_lua_hook("on_battery", {"battery": state.battery_level, "device": self._device_dict(state)})

    def _on_connection_changed(self, connected: bool, message: str) -> None:
        self._append_log(f"{'✓' if connected else '·'} {message}")

    def _on_error(self, message: str) -> None:
        self._append_log(f"✗ {message}")

    def _on_hotplug_tick(self) -> None:
        if self._full_gui_proc is not None:
            if self._full_gui_proc.poll() is None:
                return  # Yield RFCOMM while full desktop app is open
            self._full_gui_proc = None
            self._last_hotplug_attempt = 0.0  # Reclaim immediately when full app closes
        if self.bridge.controller.connected:
            return
        now = time.monotonic()
        if now - self._last_hotplug_attempt < 4.5:
            return
        try:
            from jblpc.protocol import get_active_jbl_device
            dev = get_active_jbl_device()
            if dev and dev.get("connected") and dev.get("address"):
                self._last_hotplug_attempt = now
                addr = dev["address"]
                if self.bridge.address != addr or not self.bridge.controller.bt_address:
                    self.bridge.address = addr
                    self.bridge._controller = None
                self.bridge.connect_device()
        except Exception:
            pass

    def _open_lua_config(self) -> None:
        open_path_with_default_app(self.lua.script_path)

    def _open_full_gui(self, tab: str = "sound") -> None:
        # Release single RFCOMM socket cleanly so the full desktop app can connect
        if self.bridge.controller.connected and not self.bridge.simulate:
            self.bridge.disconnect_device()
        args = ["--tab", tab]
        if self.bridge.simulate:
            args.append("--sim")
        self._full_gui_proc = subprocess.Popen([sys.executable, "-m", "tunedeck_gui", *args], start_new_session=True)

    def _quit_app(self) -> None:
        if self.tray_icon:
            self.tray_icon.hide()
        app = QApplication.instance()
        if app:
            app.quit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self._stack.currentIndex() != self.PAGE_MAIN:
                self._switch_page(self.PAGE_MAIN)
            else:
                self.hide()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        for timer_attr in ("_hotplug_timer", "_toast_timer", "_reload_debounce", "_blur_timer"):
            t = getattr(self, timer_attr, None)
            if t is not None:
                t.stop()
        if self.tray_icon:
            self.tray_icon.hide()
        super().closeEvent(event)

    def enterEvent(self, event) -> None:
        self._pointer_inside = True
        if hasattr(self, "_blur_timer"):
            self._blur_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pointer_inside = False
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._pointer_inside = False
        if hasattr(self, "_blur_timer"):
            self._blur_timer.stop()
        super().hideEvent(event)

    def _should_stay_open(self) -> bool:
        if not self.isVisible() or not self.daemon_mode:
            return True
        if not self.lua_snapshot.sidebar.auto_hide_on_blur:
            return True
        if self._customize_mode or self._stack.currentIndex() == self.PAGE_CUSTOMIZE:
            return True
        if self._pointer_inside or self.isActiveWindow():
            return True
        # Grace window so moving the cursor from tray icon to deck never prematurely closes it
        if (time.monotonic() - self._shown_ts) < 1.5:
            return True
        return False

    def _check_blur_hide(self) -> None:
        if not self._should_stay_open():
            self.hide()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                if hasattr(self, "_blur_timer"):
                    self._blur_timer.stop()
            elif not self._should_stay_open():
                self._blur_timer.start()
        super().changeEvent(event)

    def show_sidebar(self) -> None:
        self._shown_ts = time.monotonic()
        self._switch_page(self.PAGE_MAIN)
        self._sync_pipewire_volume()
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_sidebar(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show_sidebar()
