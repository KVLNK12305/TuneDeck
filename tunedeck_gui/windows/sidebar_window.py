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

from concurrent.futures import ThreadPoolExecutor
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QFileSystemWatcher,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QKeyEvent, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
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
from ..hyprland import move_window_relative
from ..caelestia_theme import (
    BUILTIN_THEMES,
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
from ..widgets.motion_ui import CommandItem, CommandPaletteDialog, SonnerToastStack
from ..widgets.noise_control import NoiseControlWidget
from ..win_hotkeys import WindowsHotkeyManager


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


class _BridgeHardwareProxy:
    """Routes Lua hardware commands through GuiControllerBridge's serialized worker."""

    def __init__(self, bridge: GuiControllerBridge):
        self._bridge = bridge

    @property
    def state(self) -> HeadsetState:
        return self._bridge.current_state

    def set_noise_mode(self, mode: NoiseMode) -> None:
        self._bridge.set_noise_mode(mode)

    def set_eq_preset(self, preset) -> None:
        self._bridge.set_eq_preset(preset)

    def set_eq_bands(self, bands: list[int]) -> None:
        self._bridge.set_all_eq_bands(bands)


class SidebarWindow(QMainWindow):
    """System-tray Quick Settings Deck anchored seamlessly beside Caelestia's panel."""

    _lua_ui_cmd = Signal(str)
    _lua_hook_done = Signal(str, object, object)
    _volume_synced = Signal(object, bool)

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
        self._theme_preset_override: Optional[str] = None
        self._action_states: dict[str, bool] = {}
        self._last_hotplug_attempt: float = 0.0
        self._shown_ts: float = 0.0
        self._pointer_inside: bool = False
        self._full_gui_proc: Optional[subprocess.Popen] = None
        self._studio_window = None
        self._lua_hw_proxy = _BridgeHardwareProxy(self.bridge)
        self._last_tray_sig: Optional[tuple] = None
        self._last_menu_sig: Optional[tuple] = None
        self._last_card_sig: Optional[tuple] = None
        self._tray_status_act: Optional[QAction] = None
        self._target_visible: bool = False
        self._target_pos: Optional[QPoint] = None
        self._anchor_bottom_y: Optional[int] = None
        self._page_anim: Optional[QPropertyAnimation] = None
        self._page_anim_widget: Optional[QWidget] = None

        self._lua_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-lua")
        self._audio_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-audio")
        self._vol_lock = threading.Lock()
        self._pending_volume: Optional[int] = None
        self._vol_worker_running = False
        self._closing = False
        self._hotkey_mgr = WindowsHotkeyManager(self)
        self._hotkey_mgr.hotkey_triggered.connect(self._execute_mapped_command)

        self._action_widgets: list[QWidget] = []
        self._preset_buttons: list[PresetCurvePill] = []
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[QMenu] = None
        self._tile_noise: Optional[DeckPillTile] = None
        self._tile_eq: Optional[DeckPillTile] = None

        self.setObjectName("tunedeck-sidebar")
        self.setWindowTitle("TuneDeck Sidebar")
        # Non-Hyprland Wayland compositors (e.g. GNOME Mutter) often ignore or hide
        # unparented Qt.Tool windows; use Qt.Window there and Qt.Tool elsewhere.
        is_non_hyprland_wayland = (
            QGuiApplication.platformName() == "wayland" and not self._is_hyprland_wayland()
        )
        base_flag = Qt.WindowType.Window if is_non_hyprland_wayland else Qt.WindowType.Tool
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | base_flag
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._show_anim_group = QParallelAnimationGroup(self)
        self._opacity_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._pos_anim = QPropertyAnimation(self, b"pos", self)
        self._show_anim_group.addAnimation(self._opacity_anim)
        self._show_anim_group.addAnimation(self._pos_anim)
        self._show_anim_group.finished.connect(self._on_visibility_anim_finished)

        self._height_anim = QVariantAnimation(self)
        self._height_anim.setDuration(160)
        self._height_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._height_anim.valueChanged.connect(self._on_height_anim_step)

        # Deferred, coalesced geometry fit. Widgets added to a visible layout
        # are only shown on the next event-loop pass, so measuring in the same
        # call that rebuilt the tiles sees them as hidden (deck collapses to the
        # 240 px floor) or reads the previous layout's stale hint.
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._apply_deck_geometry)

        self._build_ui()
        self._setup_tray()
        self._setup_watchers()
        self._apply_lua_and_theme()
        self._connect_signals()
        self._sync_pipewire_volume()

        self._cmd_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self._cmd_shortcut.activated.connect(self.open_command_palette)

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

        # Sonner Stackable Toasts (replaces flat single banner; keeps _toast_lbl alias)
        self._toast_banner = SonnerToastStack(max_toasts=3, parent=self._root)
        self._toast_banner.apply_palette(self.palette)
        self._toast_banner.changed.connect(self._fit_deck_geometry)
        self._toast_lbl = self._toast_banner.latest_label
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
        # Vaul-inspired subtle top grab-handle pill
        handle_row = QHBoxLayout()
        handle_row.setContentsMargins(0, 0, 0, 2)
        handle_row.addStretch()
        handle = QFrame()
        handle.setFixedSize(34, 4)
        handle.setStyleSheet("background-color: rgba(255, 255, 255, 48); border-radius: 2px;")
        handle_row.addWidget(handle)
        handle_row.addStretch()
        parent_layout.addLayout(handle_row)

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

    @staticmethod
    def _animations_enabled() -> bool:
        # Headless offscreen tests expect synchronous show/hide visibility state,
        # and Wayland does not support client-side windowOpacity / move animations.
        return QGuiApplication.platformName() not in ("offscreen", "wayland")

    @staticmethod
    def _is_hyprland_wayland() -> bool:
        return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and not sys.platform.startswith("win"))

    def _clear_page_anim(self) -> None:
        if self._page_anim is not None:
            self._page_anim.stop()
            self._page_anim = None
        if self._page_anim_widget is not None:
            self._page_anim_widget.setGraphicsEffect(None)
            self._page_anim_widget = None

    def _switch_page(self, index: int) -> None:
        prev_index = self._stack.currentIndex()
        self._clear_page_anim()
        self._stack.setCurrentIndex(index)
        for i in range(self._stack.count()):
            w = self._stack.widget(i)
            if w is not None:
                vpol = QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored
                w.setSizePolicy(QSizePolicy.Policy.Preferred, vpol)
                w.updateGeometry()
        if self._animations_enabled() and self.isVisible() and prev_index != index:
            target = self._stack.widget(index)
            if target is not None:
                eff = QGraphicsOpacityEffect(target)
                eff.setOpacity(0.0)
                target.setGraphicsEffect(eff)
                anim = QPropertyAnimation(eff, b"opacity", self)
                anim.setDuration(140)
                anim.setStartValue(0.0)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)
                anim.finished.connect(self._clear_page_anim)
                self._page_anim = anim
                self._page_anim_widget = target
                anim.start()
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

        theme_menu = menu.addMenu(get_qicon("sparkles", 18, self.palette.secondary), "Theme Palette")
        for tid, tspec in BUILTIN_THEMES.items():
            tact = QAction(tspec["label"], theme_menu)
            tact.setCheckable(True)
            tact.setChecked(self.palette.scheme_name == tspec["label"])
            tact.triggered.connect(lambda _=False, pid=tid: self._set_theme_preset(pid))
            theme_menu.addAction(tact)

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
        menu.addAction(get_qicon("refresh", 18, self.palette.accent), "Check for Updates…", self._check_and_install_update)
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

    def _current_card_schema_sig(self) -> tuple:
        state = self.bridge.controller.state
        has_any_noise = (
            state.profile.has_anc or state.profile.has_ambient_aware or state.profile.has_talkthru
        )
        return (
            self.lua_snapshot.ok,
            self.lua_snapshot.error,
            self._customize_mode,
            has_any_noise,
            tuple(p.id for p in self.lua_snapshot.presets),
            tuple(
                (a.id, a.kind, a.label, a.subtitle, a.icon, a.hidden)
                for a in self.lua_snapshot.actions
            ),
        )

    def _rebuild_lua_cards(self) -> None:
        self._last_card_sig = self._current_card_schema_sig()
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
            # Keep the user's last value across reloads/rebuilds; fall back to
            # the script default only the first time the slider appears.
            fallback = int(act.default) if act.default is not None else act.min_val
            init_v = max(act.min_val, min(act.max_val, int(self._action_states.get(act.id, fallback))))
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
            bar.value_committed.connect(lambda v, aid=act.id: self._on_lua_slider_committed(aid, v))
            bar.customize_clicked.connect(lambda aid=act.id: self._open_icon_customizer(aid))
            self._mark_hidden(bar, act.hidden)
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
                self._mark_hidden(tile, act.hidden)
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

    @staticmethod
    def _mark_hidden(widget: QWidget, hidden: bool) -> None:
        """Dim controls the user hid; they are only listed in customize mode."""
        if hidden:
            eff = QGraphicsOpacityEffect(widget)
            eff.setOpacity(0.45)
            widget.setGraphicsEffect(eff)
            widget.setToolTip(f"{widget.toolTip() or 'Control'} (hidden; tap to edit)")

    def _on_lua_slider_committed(self, action_id: str, value: int) -> None:
        self._action_states[action_id] = int(value)
        self._trigger_lua_action(action_id, value=value)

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

    def _set_theme_preset(self, preset_id: str) -> None:
        self._theme_preset_override = preset_id
        self._apply_lua_and_theme()
        self._rebuild_tray_menu(force=True)
        self._update_tray_icon(self.bridge.current_state)
        if self._studio_window is not None:
            try:
                self._studio_window.apply_theme_preset(self._theme_preset_override)
            except Exception:
                pass
        self._show_toast("Theme", self.palette.scheme_name)

    def _apply_lua_and_theme(self) -> None:
        sb = self.lua_snapshot.sidebar
        prev_scheme = self.palette.scheme_name if hasattr(self, "palette") else ""
        self.palette = resolve_sidebar_palette(
            caelestia_sync=sb.caelestia_sync,
            lua_overrides=self.lua_snapshot.theme,
            preset_override=self._theme_preset_override,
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
        self._toast_banner.apply_palette(self.palette)
        state = self.bridge.controller.state
        self._battery_pill.update_state(state.battery_level, state.connected, self.palette, state.device_name)
        self._refresh_tool_icons()
        self._update_safety_banner()
        self._rebuild_lua_cards()
        self._update_tray_icon(state)
        self._rebuild_tray_menu()
        self._fit_deck_geometry()
        self._register_global_hotkeys()

        if prev_scheme and prev_scheme != self.palette.scheme_name:
            self._run_lua_hook("on_theme_change", {"scheme": self.palette.scheme_name, "accent": self.palette.accent})

    def _update_safety_banner(self) -> None:
        if experimental_commands_enabled():
            self._safety_banner.setText("Experimental EQ writes active (TUNEDECK_EXPERIMENTAL=1)")
        else:
            self._safety_banner.setText("Hardware Safe Mode · ANC, battery & digital headroom protected")

    def _on_height_anim_step(self, val) -> None:
        cur_h = int(round(float(val)))
        w = self.width()
        self.setFixedSize(w, cur_h)
        if not self._is_hyprland_wayland() and self._target_pos is not None and self._anchor_bottom_y is not None:
            sb = self.lua_snapshot.sidebar
            if sb.anchor in ("bottom-left", "bottom-right", "auto"):
                self.move(self._target_pos.x(), self._anchor_bottom_y - cur_h)

    def _fit_deck_geometry(self) -> None:
        """Resize the deck to its content, after any pending child show events.

        While hidden there is nothing pending to wait for, so fit immediately;
        while visible, defer one event-loop pass (multiple calls coalesce).
        """
        if self.isVisible():
            self._fit_timer.start()
        else:
            self._apply_deck_geometry()

    def _apply_deck_geometry(self) -> None:
        if self._closing:
            return
        sb = self.lua_snapshot.sidebar
        w = sb.width
        self.setFixedWidth(w)
        # Recompute the layout now so sizeHint reflects the current children
        # (customize bar, rebuilt tiles), not the previous arrangement.
        root_layout = self._root.layout()
        if root_layout is not None:
            root_layout.invalidate()
            root_layout.activate()
        self._root.adjustSize()
        hint_h = max(210, self._root.sizeHint().height())
        h = max(hint_h, 240)

        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self._height_anim.stop()
            self.setFixedSize(w, h)
            return
        geo = screen.availableGeometry()
        h = min(h, max(240, geo.height() - 28))

        if self._is_hyprland_wayland():
            self._height_anim.stop()
            old_h = self.height()
            self.setFixedSize(w, h)
            # The compositor's move rule only placed us at map time; keep a
            # bottom-anchored deck's bottom edge fixed as its height changes.
            if self.isVisible() and old_h != h and sb.anchor in ("bottom-left", "bottom-right", "auto"):
                move_window_relative(0, old_h - h, self.windowTitle())
            return

        anchor = sb.anchor
        has_caelestia = bool(get_caelestia_scheme_path().exists())
        margin_left = sb.margin_left if (has_caelestia or sb.margin_left != 72) else sb.margin
        if anchor == "auto":
            anchor = "bottom-right"

        if anchor == "bottom-left":
            x = geo.x() + margin_left
            y = geo.y() + geo.height() - h - sb.margin_bottom
            self._anchor_bottom_y = geo.y() + geo.height() - sb.margin_bottom
        elif anchor == "bottom-right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + geo.height() - h - sb.margin_bottom
            self._anchor_bottom_y = geo.y() + geo.height() - sb.margin_bottom
        elif anchor == "right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + sb.margin
            self._anchor_bottom_y = None
        else:
            x = geo.x() + margin_left
            y = geo.y() + sb.margin
            self._anchor_bottom_y = None

        self._target_pos = QPoint(x, y)

        cur_h = self.height()
        if (
            self._animations_enabled()
            and self.isVisible()
            and self._target_visible
            and cur_h != h
            and cur_h >= 120
        ):
            self._height_anim.stop()
            self._height_anim.setStartValue(float(cur_h))
            self._height_anim.setEndValue(float(h))
            self._height_anim.start()
        else:
            self._height_anim.stop()
            self.setFixedSize(w, h)
            self.move(x, y)

    # ── Signals & Handlers ───────────────────────────────────────────────────

    def _connect_signals(self) -> None:
        self.bridge.signals.state_updated.connect(self._on_state_updated)
        self.bridge.signals.connection_changed.connect(self._on_connection_changed)
        self.bridge.signals.error_occurred.connect(self._on_error)
        self.bridge.signals.handoff_ready.connect(self._launch_full_gui_proc)
        self._lua_ui_cmd.connect(self._handle_lua_ui_cmd)
        self._lua_hook_done.connect(self._on_lua_hook_done)
        self._volume_synced.connect(self._apply_synced_volume)

    def _show_toast(self, title: str, body: str = "") -> None:
        self._toast_banner.push(title, body, duration_ms=2400)

    def _hide_toast(self) -> None:
        self._toast_banner.clear_all()

    def open_command_palette(self) -> None:
        """Open cmdk-inspired Ctrl+K quick command palette from the Deck."""
        state = self.bridge.controller.state
        prof = state.profile
        items: list[CommandItem] = []
        for mode, icon_k, cap in (
            (NoiseMode.ANC, "anc", prof.has_anc),
            (NoiseMode.AMBIENT_AWARE, "ambient", prof.has_ambient_aware),
            (NoiseMode.TALKTHRU, "talkthru", prof.has_talkthru),
            (NoiseMode.OFF, "off", True),
        ):
            if cap:
                items.append(
                    CommandItem(
                        f"noise_{mode.name.lower()}",
                        f"Noise: {mode.name.replace('_', ' ').title()}",
                        "Noise",
                        icon=icon_k,
                        callback=lambda m=mode: self._on_noise_selected(m),
                    )
                )
        for pre in self.lua_snapshot.presets:
            items.append(
                CommandItem(
                    f"preset_{pre.id}",
                    f"EQ Curve: {pre.name}",
                    "EQ",
                    f"Trim {pre.headroom_db:.1f} dB",
                    "sliders",
                    callback=lambda p=pre: self._apply_lua_preset(p),
                )
            )
        for act in self.lua_snapshot.actions:
            if not act.hidden and act.kind != "slider":
                val = (not self._action_states.get(act.id, bool(act.default))) if act.kind == "toggle" else None
                items.append(
                    CommandItem(
                        f"act_{act.id}",
                        act.label,
                        "Action",
                        act.subtitle,
                        act.icon or "bolt",
                        callback=lambda aid=act.id, v=val: self._on_action_tile_triggered(aid, v),
                    )
                )
        items.extend([
            CommandItem("studio_eq", "Open Full 10-Band Studio", "App", icon="sliders", callback=lambda: self._open_full_gui(tab="eq")),
            CommandItem("studio_health", "Open Battery Health", "App", icon="health", callback=lambda: self._open_full_gui(tab="health")),
            CommandItem("reload_lua", "Reload init.lua & Theme", "Config", icon="refresh", callback=self.reload_lua),
            CommandItem("check_update", "Check & Install TuneDeck Update", "App", icon="refresh", callback=self._check_and_install_update),
        ])
        dlg = CommandPaletteDialog(items, self.palette, parent=self)
        dlg.exec()

    def _append_log(self, text: str) -> None:
        self._log_box.appendPlainText(text)

    def reload_lua(self) -> None:
        self.lua_snapshot = self.lua.reload()
        self._apply_lua_and_theme()
        self._append_log("Reloaded init.lua & Caelestia palette")

    def _check_and_install_update(self) -> None:
        """Check GitHub/origin for TuneDeck updates in a worker thread and offer 1-click upgrade."""
        import threading
        from PySide6.QtWidgets import QMessageBox
        from jblpc.updater import check_for_updates, run_update

        self._show_toast("Updates", "Checking for TuneDeck updates…")

        def _worker():
            status = check_for_updates(timeout=6.0)
            QTimer.singleShot(0, self, lambda s=status: _on_checked(s))

        def _on_checked(status):
            if not status.ok:
                self._show_toast("Updates", status.message)
                return
            if not status.available:
                self._show_toast("Up to Date", status.message)
                return
            ans = QMessageBox.question(
                self,
                "TuneDeck Update Available",
                f"{status.message}\n\nInstall update and restart Quick Deck now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self._show_toast("Updating", "Installing latest TuneDeck…")

            def _apply():
                res = run_update(check_only=False, restart_daemon=True)
                QTimer.singleShot(0, self, lambda r=res: _on_applied(r))

            threading.Thread(target=_apply, daemon=True).start()

        def _on_applied(res):
            self._show_toast("Update Complete" if res.ok else "Update Failed", res.message)
            if res.ok and res.restarted_daemon:
                self._quit_app()

        threading.Thread(target=_worker, daemon=True).start()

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
            # Current OS output volume, so Lua can enforce limits without
            # overwriting the user's level.
            "system_volume": self._vol_bar.value(),
        }

    def _run_lua_hook(self, hook_name: str, data: dict) -> None:
        if self._closing:
            return

        def _worker():
            try:
                actions, err = self.lua.trigger_hook(hook_name, data)
            except Exception as exc:
                actions, err = [], str(exc)
            if not self._closing:
                self._lua_hook_done.emit(hook_name, actions, err)

        self._lua_executor.submit(_worker)

    def _on_lua_hook_done(self, hook_name: str, actions, err) -> None:
        if self._closing:
            return
        if err:
            self._append_log(f"Lua {hook_name} error: {err}")
        if actions:
            # Route hardware commands through _lua_hw_proxy -> bridge._executor
            # so Lua actions never run blocking RFCOMM I/O on the Qt UI thread.
            self.lua.apply_actions(
                actions,
                self._lua_hw_proxy,
                log_fn=self._append_log,
                ui_callback=self._lua_ui_cmd.emit,
            )

    def _handle_lua_ui_cmd(self, cmd: str) -> None:
        if cmd == "show":
            self.show_sidebar()
        elif cmd == "hide":
            self.hide_sidebar()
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
        if self._closing:
            return
        with self._vol_lock:
            self._pending_volume = int(value)
            if self._vol_worker_running:
                return
            self._vol_worker_running = True
        self._audio_executor.submit(self._drain_volume_writes)

    def _drain_volume_writes(self) -> None:
        while True:
            with self._vol_lock:
                target = self._pending_volume
                self._pending_volume = None
                if target is None or self._closing:
                    self._vol_worker_running = False
                    return
            try:
                os_set_system_volume(target)
            except Exception:
                pass

    def _on_volume_committed(self, value: int) -> None:
        self._run_lua_hook("on_volume_change", {"volume": value})

    def _on_toggle_mute(self) -> None:
        if self._closing:
            return

        def _toggle():
            try:
                toggle_system_mute()
                vol, muted = _read_pipewire_volume()
                if not self._closing:
                    self._volume_synced.emit(vol, muted)
            except Exception:
                pass

        self._audio_executor.submit(_toggle)

    def _apply_synced_volume(self, vol, muted: bool) -> None:
        self._vol_bar.set_muted(muted)
        if vol is not None:
            self._vol_bar.set_value(vol, emit=False)

    def _sync_pipewire_volume(self) -> None:
        if self._closing:
            return

        def _read():
            try:
                vol, muted = _read_pipewire_volume()
                if not self._closing:
                    self._volume_synced.emit(vol, muted)
            except Exception:
                pass

        self._audio_executor.submit(_read)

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

        if self._last_card_sig != self._current_card_schema_sig():
            self._rebuild_lua_cards()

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
            self._run_lua_hook("on_connect", {"device": self._device_dict(state)})
            if self.lua_snapshot.sidebar.auto_show and not self.isVisible():
                self.show_sidebar()
            if getattr(state, "protocol_warning", ""):
                self._show_toast("Protocol Warning", state.protocol_warning)
        elif not state.connected and self._was_connected:
            self._was_connected = False
            self._run_lua_hook("on_disconnect", {"device": self._device_dict(state)})
            if self.daemon_mode and self.lua_snapshot.sidebar.auto_hide and self.isVisible():
                self.hide_sidebar()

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
                return  # Yield RFCOMM while external desktop app is open
            self._full_gui_proc = None
            self._last_hotplug_attempt = 0.0  # Reclaim immediately when full app closes
        if self.bridge.controller.connected:
            return
        now = time.monotonic()
        if now - self._last_hotplug_attempt < 4.5:
            return
        self._last_hotplug_attempt = now
        self.bridge.probe_and_connect_async()

    def ensure_connected(self) -> None:
        """Reconnect if needed, without touching the UI.

        Sent by a second ``--daemon`` launch (session autostart, a service
        restart). It must stay cheap and idempotent: it used to reload init.lua,
        and a restart-looping unit re-sent it every 2 s, rebuilding the deck
        mid-interaction. Shares the hotplug rate limit.
        """
        if self.bridge.simulate or self.bridge.controller.connected:
            return
        now = time.monotonic()
        if now - self._last_hotplug_attempt < 4.5:
            return
        self._last_hotplug_attempt = now
        self.bridge.probe_and_connect_async()

    def reclaim_connection(self) -> None:
        """Studio released the device: reload config/presets and reconnect now."""
        self._full_gui_proc = None
        self._last_hotplug_attempt = 0.0
        self.reload_lua()
        if not self.bridge.simulate and not self.bridge.controller.connected:
            self.bridge.probe_and_connect_async()

    def _open_lua_config(self) -> None:
        open_path_with_default_app(self.lua.script_path)

    def _open_full_gui(self, tab: str = "sound") -> None:
        """Open Studio MainWindow in-process sharing the live RFCOMM bridge."""
        # Reset to PAGE_MAIN so reopening the deck never leaves it stuck in a drawer.
        self._switch_page(self.PAGE_MAIN)
        self.hide_sidebar()

        if self._studio_window is None:
            from .main_window import MainWindow

            # Keep non-daemon app alive while SideDeck is hidden and Studio is open.
            app = QApplication.instance()
            if app is not None and not self.daemon_mode:
                app.setQuitOnLastWindowClosed(False)

            studio = MainWindow(
                self.bridge,
                standalone=False,
                on_deck_requested_cb=self.toggle_sidebar,
                on_closed_cb=self._on_studio_closed,
                theme_preset_override=self._theme_preset_override,
            )
            studio.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            state = self.bridge.current_state
            studio._on_state_updated(state)
            conn_msg = "Connected" if state.connected else (self.bridge.controller.last_error or "Disconnected")
            studio.device_bar.update_connection_state(state.connected, conn_msg)
            self._studio_window = studio

        self._studio_window.open_tab(tab)
        self._studio_window.showNormal()
        self._studio_window.raise_()
        self._studio_window.activateWindow()

    def _on_studio_closed(self) -> None:
        self._studio_window = None
        self.reload_lua()
        app = QApplication.instance()
        if not self.daemon_mode:
            if not self._closing:
                self.show_sidebar()
            if app is not None:
                app.setQuitOnLastWindowClosed(True)

    def _launch_full_gui_proc(self, tab: str = "sound") -> None:
        self._open_full_gui(tab)

    def _register_global_hotkeys(self) -> None:
        sb = self.lua_snapshot.sidebar
        bindings: dict[str, str] = {}
        if sb.hotkey:
            bindings[sb.hotkey] = "toggle"
        if sb.hotkeys:
            bindings.update(sb.hotkeys)
        registered, failed = self._hotkey_mgr.register_bindings(bindings)
        if registered:
            self._append_log(f"Global hotkeys: {', '.join(registered)}")
        if failed:
            self._append_log(f"Hotkey unavailable (taken by OS/app): {', '.join(failed)}")

    def _execute_mapped_command(self, command: str) -> None:
        cmd = (command or "").strip().lower()
        if cmd in ("toggle", "toggle_sidebar"):
            self.toggle_sidebar()
        elif cmd == "show":
            self.show_sidebar()
        elif cmd == "hide":
            self.hide_sidebar()
        elif cmd == "cycle_noise":
            self._cycle_core_noise()
        elif cmd == "cycle_eq":
            self._cycle_eq_preset()
        elif cmd == "toggle_mute":
            self._on_toggle_mute()
        elif cmd == "anc":
            self._on_noise_selected(NoiseMode.ANC)
        elif cmd in ("ambient", "ambient_aware"):
            self._on_noise_selected(NoiseMode.AMBIENT_AWARE)
        elif cmd == "talkthru":
            self._on_noise_selected(NoiseMode.TALKTHRU)
        elif cmd in ("noise_off", "off"):
            self._on_noise_selected(NoiseMode.OFF)
        elif cmd in ("studio", "eq"):
            self._open_full_gui(tab="eq")
        elif cmd == "health":
            self._open_full_gui(tab="health")
        elif cmd == "reload":
            self.reload_lua()
        elif cmd.startswith("action:"):
            aid = command.split(":", 1)[1].strip()
            for act in self.lua_snapshot.actions:
                if act.id == aid:
                    if act.kind == "toggle":
                        nxt = not self._action_states.get(aid, bool(act.default))
                        self._on_action_tile_triggered(aid, nxt)
                    else:
                        self._on_action_tile_triggered(aid, None)
                    break

    def _quit_app(self) -> None:
        if self.tray_icon:
            self.tray_icon.hide()
        app = QApplication.instance()
        if app:
            app.quit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            if self._stack.currentIndex() != self.PAGE_MAIN:
                self._switch_page(self.PAGE_MAIN)
            else:
                self.hide_sidebar()
            return

        # Skip single-key shortcuts while typing in IconCustomizerSheet fields
        from PySide6.QtWidgets import QLineEdit
        if isinstance(self.focusWidget(), QLineEdit):
            super().keyPressEvent(event)
            return

        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_E:
            self._open_full_gui(tab="eq")
            return
        if ((mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_R) or key == Qt.Key.Key_F5:
            self.reload_lua()
            return

        if mods == Qt.KeyboardModifier.NoModifier:
            prof = self.bridge.controller.state.profile
            if key == Qt.Key.Key_1 and prof.has_anc:
                self._on_noise_selected(NoiseMode.ANC)
                return
            if key == Qt.Key.Key_2 and prof.has_ambient_aware:
                self._on_noise_selected(NoiseMode.AMBIENT_AWARE)
                return
            if key == Qt.Key.Key_3 and prof.has_talkthru:
                self._on_noise_selected(NoiseMode.TALKTHRU)
                return
            if key == Qt.Key.Key_4:
                self._on_noise_selected(NoiseMode.OFF)
                return
            if key == Qt.Key.Key_N:
                self._cycle_core_noise()
                return
            if key == Qt.Key.Key_E:
                self._cycle_eq_preset()
                return
            if key == Qt.Key.Key_M:
                self._on_toggle_mute()
                return
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Up):
                nxt = min(100, self._vol_bar.value() + 5)
                self._vol_bar.set_value(nxt, emit=True, animate=True)
                self._on_volume_changed(nxt)
                return
            if key in (Qt.Key.Key_Minus, Qt.Key.Key_Down):
                nxt = max(0, self._vol_bar.value() - 5)
                self._vol_bar.set_value(nxt, emit=True, animate=True)
                self._on_volume_changed(nxt)
                return

        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self._closing = True
        self._hotkey_mgr.shutdown()
        if self._studio_window is not None:
            studio = self._studio_window
            self._studio_window = None
            studio.close()
        self._show_anim_group.stop()
        self._height_anim.stop()
        self._clear_page_anim()
        if hasattr(self, "_toast_banner"):
            self._toast_banner.clear_all()
        for timer_attr in ("_hotplug_timer", "_reload_debounce", "_blur_timer", "_fit_timer"):
            t = getattr(self, timer_attr, None)
            if t is not None:
                t.stop()
        if self.tray_icon:
            self.tray_icon.hide()
        self._lua_executor.shutdown(wait=True)
        self._audio_executor.shutdown(wait=True)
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
        if not self._target_visible:
            return False
        if not self.isVisible() or not self.daemon_mode:
            return True
        if QApplication.activeModalWidget() is not None:
            # Keep deck visible while modal dialogs (e.g. Ctrl+K Command Palette) steal focus.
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
            self.hide_sidebar()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.ActivationChange:
            if self.isActiveWindow():
                if hasattr(self, "_blur_timer"):
                    self._blur_timer.stop()
            elif not self._should_stay_open():
                self._blur_timer.start()
        super().changeEvent(event)

    def _on_visibility_anim_finished(self) -> None:
        if not self._target_visible:
            self.hide()
            self.setWindowOpacity(1.0)
            if not self._is_hyprland_wayland() and self._target_pos is not None:
                self.move(self._target_pos)

    def show_sidebar(self) -> None:
        self._target_visible = True
        self._shown_ts = time.monotonic()
        self._switch_page(self.PAGE_MAIN)
        self._sync_pipewire_volume()
        self._show_anim_group.stop()

        if not self._animations_enabled():
            self.setWindowOpacity(1.0)
            self.show()
            self.raise_()
            self.activateWindow()
            return

        start_op = self.windowOpacity() if self.isVisible() else 0.0
        target_pos = self._target_pos if self._target_pos is not None else self.pos()
        if not self._is_hyprland_wayland():
            start_pos = self.pos() if self.isVisible() else QPoint(target_pos.x(), target_pos.y() + 14)
            self.move(start_pos)
            self._pos_anim.setDuration(180)
            self._pos_anim.setStartValue(start_pos)
            self._pos_anim.setEndValue(target_pos)
            self._pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        else:
            cur_pos = self.pos()
            self._pos_anim.setDuration(180)
            self._pos_anim.setStartValue(cur_pos)
            self._pos_anim.setEndValue(cur_pos)

        self.setWindowOpacity(start_op)
        self._opacity_anim.setDuration(180)
        self._opacity_anim.setStartValue(start_op)
        self._opacity_anim.setEndValue(1.0)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.show()
        self.raise_()
        self.activateWindow()
        self._show_anim_group.start()

    def hide_sidebar(self) -> None:
        self._target_visible = False
        self._show_anim_group.stop()
        if not self._animations_enabled() or not self.isVisible():
            self.hide()
            return

        start_op = self.windowOpacity()
        self._opacity_anim.setDuration(140)
        self._opacity_anim.setStartValue(start_op)
        self._opacity_anim.setEndValue(0.0)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.InCubic)

        cur_pos = self.pos()
        if not self._is_hyprland_wayland():
            base_pos = self._target_pos if self._target_pos is not None else cur_pos
            self._pos_anim.setDuration(140)
            self._pos_anim.setStartValue(cur_pos)
            self._pos_anim.setEndValue(QPoint(base_pos.x(), base_pos.y() + 10))
            self._pos_anim.setEasingCurve(QEasingCurve.Type.InCubic)
        else:
            self._pos_anim.setDuration(140)
            self._pos_anim.setStartValue(cur_pos)
            self._pos_anim.setEndValue(cur_pos)

        self._show_anim_group.start()

    def toggle_sidebar(self) -> None:
        if self._target_visible and self.isVisible():
            self.hide_sidebar()
        else:
            self.show_sidebar()
