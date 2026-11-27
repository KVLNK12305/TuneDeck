"""
Hyprland / Wayland Tray Icon & Fancy Icon-First Popover for TuneDeck.

Design philosophy:
- Simple daily controls (Noise Control, System Volume drag-bar, Lua Quick Actions,
  and Mini-Curve EQ Presets) live inline with tactile painted vector icons & drag interactions.
- Drag-to-reorder & inline Icon Customizer let you personalize controls live.
- Complicated operations (10-band Graphic EQ curves, Battery Health analytics,
  PipeWire Mixer) launch cleanly into dedicated windows when requested.
- Syncs live with Caelestia's Material You palette and watches ~/.config/tunedeck/init.lua.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Optional

from PySide6.QtCore import QEvent, QFileSystemWatcher, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from jblpc.controller import HeadsetState, experimental_commands_enabled
from jblpc.lua_engine import LuaConfigSnapshot, LuaEngine, ensure_default_lua_config
from jblpc.protocol import NoiseMode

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
    BatteryRingWidget,
    DraggableActionTile,
    IconCustomizerSheet,
    InteractiveLevelBar,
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

    # Background track circle
    track_pen = QPen(QColor(255, 255, 255, 42), 5.0)
    track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(track_pen)
    p.drawArc(6, 6, size - 12, size - 12, 0, 360 * 16)

    # Live battery arc
    pct = 100 if (connected and battery < 0) else max(0, min(100, battery))
    if connected and pct > 0:
        arc_pen = QPen(ring_color, 5.5)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        p.drawArc(6, 6, size - 12, size - 12, 90 * 16, int(-(pct / 100.0) * 360 * 16))

    # Minimalist headphone glyph
    glyph_color = QColor("#FFFFFF") if connected else QColor("#9AA0B2")
    glyph_pen = QPen(glyph_color, 4.0)
    glyph_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(glyph_pen)
    p.drawArc(18, 17, 28, 24, 0, 180 * 16)
    p.setBrush(glyph_color)
    p.drawRoundedRect(15, 31, 7, 13, 3, 3)
    p.drawRoundedRect(42, 31, 7, 13, 3, 3)

    # Small ANC / Ambient dot
    if connected and noise_mode != NoiseMode.OFF:
        dot_color = QColor("#00E5FF") if noise_mode == NoiseMode.ANC else QColor("#00E676")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot_color)
        p.drawEllipse(28, 46, 8, 8)

    p.end()
    return QIcon(pm)


def _read_pipewire_volume() -> tuple[Optional[int], bool]:
    """Return (volume_pct, muted) from wpctl, or (None, False) if unavailable."""
    if not shutil.which("wpctl"):
        return None, False
    try:
        res = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            capture_output=True,
            text=True,
            timeout=1,
        )
        out = res.stdout or ""
        muted = "[MUTED]" in out.upper()
        m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", out)
        if m:
            return max(0, min(100, int(round(float(m.group(1)) * 100)))), muted
    except Exception:
        pass
    return None, False


class SidebarWindow(QMainWindow):
    """System-tray icon + tactile Lua-customizable popover for Hyprland / Caelestia."""

    _lua_ui_cmd = Signal(str)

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
        self._last_scheme_name = self.palette.scheme_name
        self._customize_mode = False
        self._active_preset_id: Optional[str] = None
        self._tray_accent_override: Optional[str] = None
        self._action_states: dict[str, bool] = {}
        self._last_hotplug_attempt: float = 0.0

        self._action_widgets: list[QWidget] = []
        self._preset_buttons: list[PresetCurvePill] = []
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[QMenu] = None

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
        self._toast_timer.timeout.connect(lambda: self._toast_banner.setVisible(False))

        self._hotplug_timer = QTimer(self)
        self._hotplug_timer.timeout.connect(self._on_hotplug_tick)
        if self.daemon_mode and not self.bridge.simulate:
            self._hotplug_timer.start(3500)

    # ── UI Construction ──────────────────────────────────────────────────────

    def _make_hdr_icon_btn(self, icon_key: str, tip: str, checkable: bool = False) -> QPushButton:
        btn = QPushButton()
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        btn.setFixedSize(28, 28)
        btn.setObjectName("hdrIconBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty("iconKey", icon_key)
        return btn

    def _build_ui(self) -> None:
        self._root = QWidget()
        self._root.setObjectName("sidebarRoot")
        self._root.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(self._root)

        outer = QVBoxLayout(self._root)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(8)

        # ── Header: Battery Ring + Device + Badge + Customize/Reload/Close ──
        hdr = QHBoxLayout()
        hdr.setSpacing(8)

        self._battery_ring = BatteryRingWidget()
        hdr.addWidget(self._battery_ring)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self._lbl_device = QLabel("JBL Headset")
        self._lbl_device.setStyleSheet("font-size: 13px; font-weight: 700;")
        self._lbl_subtitle = QLabel("Scanning Bluetooth…")
        self._lbl_subtitle.setStyleSheet("font-size: 10px;")
        title_col.addWidget(self._lbl_device)
        title_col.addWidget(self._lbl_subtitle)
        hdr.addLayout(title_col, stretch=1)

        self._lbl_lua_badge = QLabel("")
        self._lbl_lua_badge.setVisible(False)
        hdr.addWidget(self._lbl_lua_badge)

        self._btn_customize = self._make_hdr_icon_btn(
            "customize", "Customize: drag to reorder or click icons to change", checkable=True
        )
        self._btn_customize.toggled.connect(self._on_customize_toggled)
        hdr.addWidget(self._btn_customize)

        self._btn_reload = self._make_hdr_icon_btn("refresh", "Reload init.lua & Caelestia theme")
        self._btn_reload.clicked.connect(self.reload_lua)
        hdr.addWidget(self._btn_reload)

        self._btn_close = self._make_hdr_icon_btn("close", "Hide to bottom-left tray (SUPER+J)")
        self._btn_close.clicked.connect(self._on_close_clicked)
        hdr.addWidget(self._btn_close)

        outer.addLayout(hdr)

        # Thin Hardware Safety Strip
        self._safety_banner = QLabel()
        self._safety_banner.setWordWrap(False)
        outer.addWidget(self._safety_banner)

        # Inline Customize Mode Banner (hidden normally)
        self._customize_bar = QFrame()
        self._customize_bar.setObjectName("cardFrame")
        self._customize_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cb_lay = QHBoxLayout(self._customize_bar)
        cb_lay.setContentsMargins(9, 5, 9, 5)
        cb_lay.setSpacing(6)
        cb_lbl = QLabel("Drag ⋮⋮ to reorder · Click any control to customize icon")
        cb_lbl.setStyleSheet("font-size: 9px; font-weight: 600;")
        cb_lay.addWidget(cb_lbl, stretch=1)
        self._btn_reset_ui = QPushButton("Reset")
        self._btn_reset_ui.setFixedHeight(20)
        self._btn_reset_ui.clicked.connect(self._reset_ui_customizations)
        cb_lay.addWidget(self._btn_reset_ui)
        self._customize_bar.setVisible(False)
        outer.addWidget(self._customize_bar)

        # Inline Toast Feedback Banner (from Lua api.toast or preset switches)
        self._toast_banner = QFrame()
        self._toast_banner.setObjectName("toastBanner")
        self._toast_banner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        tb_lay = QHBoxLayout(self._toast_banner)
        tb_lay.setContentsMargins(10, 5, 10, 5)
        self._toast_lbl = QLabel("")
        self._toast_lbl.setStyleSheet("font-size: 10px; font-weight: 600;")
        tb_lay.addWidget(self._toast_lbl)
        self._toast_banner.setVisible(False)
        outer.addWidget(self._toast_banner)

        # Inline Icon & Label Customizer Sheet (opens on tile/slider click in Customize Mode)
        self._icon_sheet = IconCustomizerSheet()
        self._icon_sheet.saved.connect(self._on_icon_customized)
        outer.addWidget(self._icon_sheet)

        # ── Scrollable Body ──────────────────────────────────────────────────
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        self._body_layout = QVBoxLayout(body)
        self._body_layout.setContentsMargins(0, 0, 2, 0)
        self._body_layout.setSpacing(9)
        scroll.setWidget(body)
        outer.addWidget(scroll, stretch=1)

        # 1. Noise Control (vector icon chips + live plain-English hints)
        self._noise_widget = NoiseControlWidget()
        self._noise_widget.mode_changed.connect(self._on_noise_selected)
        self._body_layout.addWidget(self._noise_widget)

        # 2. Fancy Interactive System Volume Bar (drag, click, scroll wheel, mute icon)
        self._vol_bar = InteractiveLevelBar(
            label="System Volume",
            icon="volume",
            min_val=0,
            max_val=100,
            value=60,
            unit="%",
        )
        self._vol_bar.setToolTip("Drag or scroll to adjust volume · Click speaker icon to mute")
        self._vol_bar.value_changed.connect(self._on_volume_changed)
        self._vol_bar.value_committed.connect(self._on_volume_committed)
        self._vol_bar.icon_clicked.connect(self._on_toggle_mute)
        self._body_layout.addWidget(self._vol_bar)

        # 3. Drag-and-Drop Reorderable Lua Quick Controls Container
        self._lua_actions_card = ActionDockContainer()
        self._lua_actions_card.setObjectName("cardFrame")
        self._lua_actions_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._lua_actions_card.reordered.connect(self._on_actions_reordered)
        self._lua_actions_layout = QVBoxLayout(self._lua_actions_card)
        self._lua_actions_layout.setContentsMargins(11, 9, 11, 9)
        self._lua_actions_layout.setSpacing(7)
        self._body_layout.addWidget(self._lua_actions_card)

        # 4. EQ Presets Strip (each pill paints a mini spline response curve)
        self._lua_presets_card = QFrame()
        self._lua_presets_card.setObjectName("cardFrame")
        self._lua_presets_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._lua_presets_layout = QVBoxLayout(self._lua_presets_card)
        self._lua_presets_layout.setContentsMargins(11, 9, 11, 9)
        self._lua_presets_layout.setSpacing(7)
        self._body_layout.addWidget(self._lua_presets_card)

        # 5. Collapsible Lua Activity Log Drawer (hidden by default)
        self._log_box = QPlainTextEdit()
        self._log_box.setReadOnly(True)
        self._log_box.setMaximumHeight(82)
        self._log_box.setStyleSheet("font-size: 9px; border-radius: 8px; padding: 6px;")
        self._log_box.setVisible(False)
        self._body_layout.addWidget(self._log_box)
        self._body_layout.addStretch()

        # ── Complicated Ops & Tool Dock Footer ───────────────────────────────
        footer = QHBoxLayout()
        footer.setSpacing(5)
        self._footer_buttons: list[QPushButton] = []

        self._btn_eq = self._make_footer_btn(
            "sliders", "Full EQ", "Open 10-band Graphic EQ editor in full app",
            lambda: self._open_full_gui(tab="eq"),
        )
        footer.addWidget(self._btn_eq)

        self._btn_health = self._make_footer_btn(
            "health", "Health", "Open Battery Health retention analytics in full app",
            lambda: self._open_full_gui(tab="health"),
        )
        footer.addWidget(self._btn_health)

        if shutil.which("pwvucontrol"):
            self._btn_mixer = self._make_footer_btn(
                "mixer", "Mixer", "Open PipeWire volume mixer (pwvucontrol)",
                lambda: subprocess.Popen(["pwvucontrol"], start_new_session=True),
            )
            footer.addWidget(self._btn_mixer)

        self._btn_lua = self._make_footer_btn(
            "lua", "Lua", "Edit ~/.config/tunedeck/init.lua",
            self._open_lua_config,
        )
        footer.addWidget(self._btn_lua)

        self._btn_log = self._make_footer_btn(
            "log", "", "Show/hide Lua activity log", None, checkable=True,
        )
        self._btn_log.setFixedWidth(30)
        self._btn_log.toggled.connect(self._log_box.setVisible)
        footer.addWidget(self._btn_log)

        outer.addLayout(footer)
        self._update_safety_banner()

    def _make_footer_btn(
        self,
        icon_key: str,
        label: str,
        tip: str,
        slot,
        checkable: bool = False,
    ) -> QPushButton:
        btn = QPushButton(label)
        btn.setToolTip(tip)
        btn.setCheckable(checkable)
        btn.setObjectName("footerBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty("iconKey", icon_key)
        if slot is not None:
            btn.clicked.connect(slot)
        self._footer_buttons.append(btn)
        return btn

    # ── Watchers ─────────────────────────────────────────────────────────────

    def _setup_watchers(self) -> None:
        self._watcher = QFileSystemWatcher(self)
        watch_paths = []
        if self.lua.script_path.exists():
            watch_paths.append(str(self.lua.script_path))
        scheme_path = get_caelestia_scheme_path()
        if scheme_path.exists():
            watch_paths.append(str(scheme_path))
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

    # ── System Tray Icon & Visual Context Menu ───────────────────────────────

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = None
            return
        icon = create_dynamic_tray_icon(accent_hex=self._tray_accent_override or self.palette.accent)
        self.tray_icon = QSystemTrayIcon(icon, self)
        self.tray_icon.setToolTip("TuneDeck — JBL Headset Controller")
        self.tray_icon.activated.connect(self._on_tray_activated)
        self._rebuild_tray_menu()
        self.tray_icon.show()

    def _update_tray_icon(self, state: HeadsetState) -> None:
        if not self.tray_icon:
            return
        accent = self._tray_accent_override or self.palette.accent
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

    def _rebuild_tray_menu(self) -> None:
        if not self.tray_icon:
            return
        menu = QMenu()
        menu.setStyleSheet(build_sidebar_stylesheet(self.palette))

        state = self.bridge.controller.state
        batt_str = f"{state.battery_level}%" if state.battery_level >= 0 else "--%"
        status_txt = (
            f"{state.device_name} · {batt_str}"
            if state.connected
            else f"{state.device_name} (Offline)"
        )
        hdr_act = QAction(get_qicon("headphones", 18, self.palette.accent), status_txt, menu)
        hdr_act.setEnabled(False)
        menu.addAction(hdr_act)

        open_sb = QAction(get_qicon("sparkles", 18, self.palette.accent), "Open Control Popover", menu)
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
            pre_menu = menu.addMenu(get_qicon("sliders", 18, self.palette.text_primary), "EQ Presets")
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

    # ── Dynamic Lua Cards & Customization ────────────────────────────────────

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_layout(item.layout())

    def _rebuild_lua_cards(self) -> None:
        self._clear_layout(self._lua_actions_layout)
        self._clear_layout(self._lua_presets_layout)
        self._action_widgets.clear()
        self._preset_buttons.clear()

        # Quick Actions Header
        act_hdr = QHBoxLayout()
        hdr_lbl = QLabel("QUICK CONTROLS")
        hdr_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {self.palette.text_muted}; letter-spacing: 1px;"
        )
        act_hdr.addWidget(hdr_lbl)
        act_hdr.addStretch()
        self._lua_actions_layout.addLayout(act_hdr)

        visible_actions = [
            a for a in self.lua_snapshot.actions
            if not a.hidden or self._customize_mode
        ]

        if not self.lua_snapshot.ok:
            err = QLabel(f"Lua error: {self.lua_snapshot.error}")
            err.setWordWrap(True)
            err.setStyleSheet(f"color: {self.palette.error}; font-size: 10px;")
            self._lua_actions_layout.addWidget(err)
        elif not visible_actions:
            hint = QLabel("Click Edit to restore controls or add actions in init.lua")
            hint.setStyleSheet(f"color: {self.palette.text_muted}; font-size: 10px;")
            self._lua_actions_layout.addWidget(hint)
        else:
            tiles = [a for a in visible_actions if a.kind != "slider"]
            sliders = [a for a in visible_actions if a.kind == "slider"]

            if tiles:
                row = QHBoxLayout()
                row.setSpacing(6)
                for idx, act in enumerate(tiles):
                    if idx > 0 and idx % 3 == 0:
                        self._lua_actions_layout.addLayout(row)
                        row = QHBoxLayout()
                        row.setSpacing(6)
                    checked = self._action_states.get(act.id, bool(act.default))
                    tile = DraggableActionTile(act, self.palette, checked=checked)
                    tile.set_customize_mode(self._customize_mode)
                    tile.triggered.connect(self._on_action_tile_triggered)
                    tile.customize_requested.connect(self._open_icon_customizer)
                    row.addWidget(tile, stretch=1)
                    self._action_widgets.append(tile)
                self._lua_actions_layout.addLayout(row)

            for act in sliders:
                init_v = int(act.default) if act.default is not None else act.min_val
                bar = InteractiveLevelBar(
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
                bar.setToolTip(act.description or act.label)
                bar.value_committed.connect(lambda v, aid=act.id: self._trigger_lua_action(aid, value=v))
                bar.customize_clicked.connect(lambda aid=act.id: self._open_icon_customizer(aid))
                self._lua_actions_layout.addWidget(bar)
                self._action_widgets.append(bar)

        # EQ Presets Strip (mini curves!)
        if not self.lua_snapshot.presets:
            self._lua_presets_card.setVisible(False)
            return

        self._lua_presets_card.setVisible(True)
        pre_hdr = QHBoxLayout()
        pre_lbl = QLabel("EQ CURVES")
        pre_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {self.palette.text_muted}; letter-spacing: 1px;"
        )
        pre_hdr.addWidget(pre_lbl)
        pre_hint = QLabel("· Click to apply · Full EQ below for 10 bands")
        pre_hint.setStyleSheet(f"font-size: 9px; color: {self.palette.text_secondary};")
        pre_hdr.addWidget(pre_hint, stretch=1)
        self._lua_presets_layout.addLayout(pre_hdr)

        strip = QHBoxLayout()
        strip.setSpacing(6)
        for pre in self.lua_snapshot.presets:
            pill = PresetCurvePill(pre)
            pill.set_state(pre.id == self._active_preset_id, self.palette)
            pill.clicked.connect(self._apply_lua_preset)
            strip.addWidget(pill, stretch=1)
            self._preset_buttons.append(pill)
        self._lua_presets_layout.addLayout(strip)

    def _on_action_tile_triggered(self, action_id: str, value) -> None:
        if value is not None:
            self._action_states[action_id] = bool(value)
        self._trigger_lua_action(action_id, value=value)

    def _on_customize_toggled(self, checked: bool) -> None:
        self._customize_mode = checked
        self._customize_bar.setVisible(checked)
        self._lua_actions_card.set_customize_mode(checked)
        if not checked:
            self._icon_sheet.setVisible(False)
        self._rebuild_lua_cards()

    def _open_icon_customizer(self, action_id: str) -> None:
        for act in self.lua_snapshot.actions:
            if act.id == action_id:
                self._icon_sheet.open_for(act, self.palette)
                break

    def _on_icon_customized(self, action_id: str, icon: str, label: str, hidden: bool) -> None:
        self.lua.update_ui_override(action_id=action_id, icon=icon, label=label, hidden=hidden)
        self.reload_lua()
        self._show_toast(f"Updated '{label}'", "Saved icon & label")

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
        self._show_toast("Layout Reset", "Restored defaults from init.lua")

    # ── Theme Sync ───────────────────────────────────────────────────────────

    def _refresh_tool_icons(self) -> None:
        for btn in (self._btn_customize, self._btn_reload, self._btn_close):
            key = btn.property("iconKey")
            col = self.palette.accent_text if (btn.isCheckable() and btn.isChecked()) else self.palette.text_primary
            btn.setIcon(QIcon(render_icon_pixmap(key, size=15, color_hex=col)))
        for btn in self._footer_buttons:
            key = btn.property("iconKey")
            col = self.palette.accent_text if (btn.isCheckable() and btn.isChecked()) else self.palette.text_secondary
            btn.setIcon(QIcon(render_icon_pixmap(key, size=14, color_hex=col)))

    def _extra_qss(self) -> str:
        p = self.palette
        return f"""
QPushButton#hdrIconBtn {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 0px;
}}
QPushButton#hdrIconBtn:hover {{
    background-color: {p.hover};
    border-color: {p.accent};
}}
QPushButton#hdrIconBtn:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}

#modeChip, #actionTile, #presetPill {{
    background-color: {p.surface_alt};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
#modeChip:hover, #actionTile:hover, #presetPill:hover {{
    background-color: {p.hover};
    border-color: {p.accent};
}}
#modeChipActive, #actionTileActive, #presetPillActive {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    border-radius: 10px;
}}
#modeChipDisabled {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
#actionTileCustomize {{
    background-color: {p.surface_alt};
    border: 1.5px dashed {p.accent};
    border-radius: 10px;
}}

#toastBanner {{
    background-color: {p.surface_alt};
    border: 1px solid {p.accent};
    border-radius: 9px;
}}

QPushButton#footerBtn {{
    background-color: {p.surface};
    border: 1px solid {p.border};
    border-radius: 9px;
    padding: 6px 8px;
    font-size: 11px;
    font-weight: 600;
    color: {p.text_secondary};
}}
QPushButton#footerBtn:hover {{
    background-color: {p.hover};
    color: {p.text_primary};
    border-color: {p.accent};
}}
QPushButton#footerBtn:checked {{
    background-color: {p.accent};
    color: {p.accent_text};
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
        self._battery_ring.update_state(
            self.bridge.controller.state.battery_level,
            self.bridge.controller.state.connected,
            self.palette,
        )
        self._refresh_tool_icons()
        self._update_safety_banner()
        self._rebuild_lua_cards()
        self._update_tray_icon(self.bridge.controller.state)
        self._rebuild_tray_menu()
        self._position_sidebar()

        if prev_scheme and prev_scheme != self.palette.scheme_name:
            self._run_lua_hook("on_theme_change", {"scheme": self.palette.scheme_name, "accent": self.palette.accent})

    def _update_safety_banner(self) -> None:
        if experimental_commands_enabled():
            self._safety_banner.setText("Experimental EQ writes active (TUNEDECK_EXPERIMENTAL=1)")
            self._safety_banner.setStyleSheet(f"font-size: 9px; font-weight: 600; color: {self.palette.warning};")
        else:
            self._safety_banner.setText("Hardware Safe Mode · ANC, battery & digital headroom protected")
            self._safety_banner.setStyleSheet(f"font-size: 9px; font-weight: 600; color: {self.palette.success};")

    def _position_sidebar(self, custom_height: Optional[int] = None) -> None:
        sb = self.lua_snapshot.sidebar
        screen = QGuiApplication.primaryScreen()
        w = sb.width
        h = custom_height or sb.height
        if screen is None:
            self.resize(w, h)
            return
        geo = screen.availableGeometry()
        h = min(h, max(340, geo.height() - 28))

        if sb.anchor == "bottom-left":
            x = geo.x() + sb.margin_left
            y = geo.y() + geo.height() - h - sb.margin_bottom
        elif sb.anchor == "bottom-right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + geo.height() - h - sb.margin_bottom
        elif sb.anchor == "right":
            x = geo.x() + geo.width() - w - sb.margin
            y = geo.y() + sb.margin
            h = max(480, geo.height() - sb.margin * 2)
        else:
            x = geo.x() + sb.margin_left
            y = geo.y() + sb.margin
            h = max(480, geo.height() - sb.margin * 2)

        self.setGeometry(x, y, w, h)

    # ── Signal & Action Handlers ─────────────────────────────────────────────

    def _connect_signals(self) -> None:
        self.bridge.signals.state_updated.connect(self._on_state_updated)
        self.bridge.signals.connection_changed.connect(self._on_connection_changed)
        self.bridge.signals.error_occurred.connect(self._on_error)
        self._lua_ui_cmd.connect(self._handle_lua_ui_cmd)

    def _show_toast(self, title: str, body: str = "") -> None:
        msg = f"{title} — {body}" if (title and body) else (title or body)
        if not msg:
            return
        self._toast_lbl.setText(msg)
        self._toast_banner.setVisible(True)
        self._toast_timer.start(2600)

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
                    f"font-size: 9px; font-weight: 700; padding: 2px 7px; border-radius: 7px; "
                    f"background-color: {self.palette.accent}; color: {self.palette.accent_text};"
                )
        elif cmd.startswith("toast:"):
            raw = cmd.split(":", 1)[1]
            title, _, body = raw.partition("|")
            self._show_toast(title, body)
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
        for pill in self._preset_buttons:
            pill.set_state(pill.preset.id == preset.id, self.palette)
        self._show_toast(f"EQ: {preset.name}", f"Headroom trim {preset.headroom_db:.1f} dB")
        self._run_lua_hook("on_eq_change", {"preset": preset.name, "bands": bands})

    def _on_noise_selected(self, mode: NoiseMode) -> None:
        self.bridge.set_noise_mode(mode)
        self._run_lua_hook("on_noise_mode", {"mode": mode.name.lower()})

    def _on_volume_changed(self, value: int) -> None:
        if shutil.which("wpctl"):
            try:
                subprocess.run(
                    ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{value}%"],
                    timeout=1,
                )
            except Exception:
                pass

    def _on_volume_committed(self, value: int) -> None:
        self._run_lua_hook("on_volume_change", {"volume": value})

    def _on_toggle_mute(self) -> None:
        if shutil.which("wpctl"):
            try:
                subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], timeout=1)
            except Exception:
                pass
        self._sync_pipewire_volume()

    def _sync_pipewire_volume(self) -> None:
        vol, muted = _read_pipewire_volume()
        self._vol_bar.set_muted(muted)
        if vol is not None:
            self._vol_bar.set_value(vol, emit=False)

    def _on_state_updated(self, state: HeadsetState) -> None:
        self._lbl_device.setText(state.device_name)
        mode_tag = "SIM" if self.bridge.simulate else "BT"
        self._lbl_subtitle.setText(
            f"{'Connected' if state.connected else 'Offline'} · {mode_tag} · {state.profile.protocol_family.name}"
        )
        self._battery_ring.update_state(state.battery_level, state.connected, self.palette)
        self._update_tray_icon(state)
        self._rebuild_tray_menu()
        self._noise_widget.update_from_state(state)

        if state.connected and not self._was_connected:
            self._was_connected = True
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
        if self.bridge.controller.connected:
            return
        import time as _time
        now = _time.monotonic()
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
        path = str(self.lua.script_path)
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", path], start_new_session=True)

    def _open_full_gui(self, tab: str = "sound") -> None:
        args = ["--tab", tab]
        if self.bridge.simulate:
            args.append("--sim")
        subprocess.Popen([sys.executable, "-m", "tunedeck_gui", *args], start_new_session=True)

    def _on_close_clicked(self) -> None:
        if self.daemon_mode or self.tray_icon is not None:
            self.hide()
        else:
            self.close()

    def _quit_app(self) -> None:
        if self.tray_icon:
            self.tray_icon.hide()
        app = QApplication.instance()
        if app:
            app.quit()

    def closeEvent(self, event) -> None:
        if hasattr(self, "_hotplug_timer"):
            self._hotplug_timer.stop()
        if hasattr(self, "_toast_timer"):
            self._toast_timer.stop()
        if hasattr(self, "_reload_debounce"):
            self._reload_debounce.stop()
        if self.tray_icon:
            self.tray_icon.hide()
        super().closeEvent(event)

    def changeEvent(self, event) -> None:
        if (
            event.type() == QEvent.Type.ActivationChange
            and not self.isActiveWindow()
            and self.daemon_mode
            and self.lua_snapshot.sidebar.auto_hide_on_blur
            and not self._customize_mode
            and self.isVisible()
        ):
            self.hide()
        super().changeEvent(event)

    def show_sidebar(self) -> None:
        self._sync_pipewire_volume()
        self._position_sidebar()
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_sidebar(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show_sidebar()
