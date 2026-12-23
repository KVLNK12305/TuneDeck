"""System tray icon and menu, driven by DeckBackend.

The tray stays a Qt Widgets QSystemTrayIcon: Qt Quick has no tray API, and
StatusNotifier (Linux) / Shell_NotifyIcon (Windows) menus need a QMenu.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from jblpc.protocol import NoiseMode

from .caelestia_theme import build_sidebar_stylesheet
from .icons import get_qicon, render_mini_eq_icon

_RING_OFFLINE = "#636A7E"
_RING_LOW = "#FF3D57"
_RING_MID = "#FFD600"


def create_dynamic_tray_icon(
    battery: int = -1,
    connected: bool = False,
    noise_mode: NoiseMode = NoiseMode.OFF,
    accent_hex: str = "#FF6600",
) -> QIcon:
    """64px tray icon: battery ring, headphone glyph, and a dot when noise control is on."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    if not connected:
        ring = QColor(_RING_OFFLINE)
    elif 0 <= battery <= 20:
        ring = QColor(_RING_LOW)
    elif 0 <= battery <= 50:
        ring = QColor(_RING_MID)
    else:
        ring = QColor(accent_hex)

    track = QPen(QColor(255, 255, 255, 42), 5.0)
    track.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(track)
    p.drawArc(6, 6, size - 12, size - 12, 0, 360 * 16)

    # Unknown level while connected draws a full ring rather than an empty one.
    pct = 100 if (connected and battery < 0) else max(0, min(100, battery))
    if connected and pct > 0:
        arc = QPen(ring, 5.5)
        arc.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc)
        p.drawArc(6, 6, size - 12, size - 12, 90 * 16, int(-(pct / 100.0) * 360 * 16))

    glyph = QColor("#FFFFFF") if connected else QColor("#9AA0B2")
    pen = QPen(glyph, 4.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawArc(18, 17, 28, 24, 0, 180 * 16)
    p.setBrush(glyph)
    p.drawRoundedRect(15, 31, 7, 13, 3, 3)
    p.drawRoundedRect(42, 31, 7, 13, 3, 3)

    if connected and noise_mode != NoiseMode.OFF:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#00E5FF") if noise_mode == NoiseMode.ANC else QColor("#00E676"))
        p.drawEllipse(28, 46, 8, 8)
    p.end()
    return QIcon(pm)


class TrayController(QObject):
    """Owns the tray icon; rebuilds its menu only when its structure changes."""

    def __init__(self, backend, *, studio_only: bool = False, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.backend = backend
        self.studio_only = studio_only
        self.icon: Optional[QSystemTrayIcon] = None
        self._menu: Optional[QMenu] = None
        self._menu_sig = None
        self._icon_sig = None
        self._status_action: Optional[QAction] = None
        self._pending_status = ""
        self._rebuild_timer = QTimer(self, singleShot=True, interval=0)
        self._rebuild_timer.timeout.connect(lambda: self._build_menu(self._pending_status))
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.icon = QSystemTrayIcon(create_dynamic_tray_icon(accent_hex=backend.tray_accent), self)
        self.icon.activated.connect(self._on_activated)
        for sig in (backend.stateChanged, backend.luaChanged, backend.themeChanged, backend.trayAccentChanged):
            sig.connect(self.refresh)
        backend.trayNotifyRequested.connect(self.notify)
        self.refresh()
        self.icon.show()

    def _state(self):
        return self.backend.bridge.current_state

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.studio_only:
                self.backend.openStudio("sound")
            else:
                self.backend.toggleDeck()

    def notify(self, title: str, body: str) -> None:
        if self.icon:
            self.icon.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 3500)

    def refresh(self) -> None:
        if not self.icon:
            return
        st = self._state()
        accent = self.backend.tray_accent
        icon_sig = (st.battery_level, st.connected, st.noise_mode, accent)
        if icon_sig != self._icon_sig:
            self._icon_sig = icon_sig
            self.icon.setIcon(create_dynamic_tray_icon(st.battery_level, st.connected, st.noise_mode, accent))
        batt = f"{st.battery_level}%" if st.battery_level >= 0 else "--%"
        status = f"{st.device_name} · {batt}" if st.connected else f"{st.device_name} (offline)"
        self.icon.setToolTip(f"TuneDeck — {status}")

        b = self.backend
        menu_sig = (
            b.palette_obj.accent,
            b.palette_obj.background,
            b.palette_obj.scheme_name,
            tuple(m["key"] for m in b.noiseModes),
            tuple((a["id"], a["label"], a["icon"], a["checked"]) for a in b.actions if a["kind"] != "slider"),
            tuple(p["id"] for p in b.presets),
        )
        if menu_sig == self._menu_sig and self._status_action is not None:
            self._status_action.setText(status)
            return
        self._menu_sig = menu_sig
        self._pending_status = status
        # Deferred: a change triggered *from* the menu (e.g. a toggle action)
        # must not replace that menu while it is still emitting the signal.
        self._rebuild_timer.start()

    def _build_menu(self, status: str) -> None:
        b = self.backend
        pal = b.palette_obj
        menu = QMenu()
        menu.setStyleSheet(build_sidebar_stylesheet(pal))
        fg = pal.text_primary

        self._status_action = QAction(get_qicon("headphones", 18, pal.accent), status, menu)
        self._status_action.setEnabled(False)
        menu.addAction(self._status_action)
        if not self.studio_only:
            menu.addAction(get_qicon("sparkles", 18, pal.accent), "Toggle Quick Deck", b.toggleDeck)
        menu.addSeparator()

        if b.noiseModes:
            noise = menu.addMenu(get_qicon("anc", 18, fg), "Noise control")
            for m in b.noiseModes:
                noise.addAction(get_qicon(m["icon"], 18, fg), m["label"], lambda k=m["key"]: b.setNoiseMode(k))

        actions = [a for a in b.actions if a["kind"] != "slider" and not a["hidden"]]
        if actions:
            sub = menu.addMenu(get_qicon("bolt", 18, fg), "Quick actions")
            for a in actions:
                qa = QAction(get_qicon(a["icon"], 18, fg), a["label"], sub)
                if a["kind"] == "toggle":
                    qa.setCheckable(True)
                    qa.setChecked(a["checked"])
                    qa.toggled.connect(lambda on, aid=a["id"]: b.triggerAction(aid, on))
                else:
                    qa.triggered.connect(lambda _=False, aid=a["id"]: b.triggerAction(aid, None))
                sub.addAction(qa)

        if b.presets:
            sub = menu.addMenu(get_qicon("sliders", 18, fg), "EQ curves")
            for p in b.presets:
                sub.addAction(render_mini_eq_icon(p["bands"], pal.accent), p["name"], lambda pid=p["id"]: b.applyLuaPreset(pid))

        themes = menu.addMenu(get_qicon("sparkles", 18, pal.secondary), "Theme")
        for t in b.themes:
            qa = QAction(t["label"], themes)
            qa.setCheckable(True)
            qa.setChecked(pal.scheme_name == t["label"])
            qa.triggered.connect(lambda _=False, tid=t["id"]: b.setThemePreset(tid))
            themes.addAction(qa)

        menu.addSeparator()
        menu.addAction(get_qicon("sliders", 18, fg), "Equalizer…", lambda: b.openStudio("eq"))
        menu.addAction(get_qicon("health", 18, fg), "Battery health…", lambda: b.openStudio("health"))
        menu.addAction(get_qicon("lua", 18, fg), "Edit init.lua", b.openLuaConfig)
        menu.addAction(get_qicon("refresh", 18, fg), "Reload Lua", b.reloadLua)
        menu.addAction(get_qicon("refresh", 18, pal.accent), "Check for updates…", b.checkForUpdates)
        menu.addSeparator()
        menu.addAction(get_qicon("power", 18, pal.error), "Quit TuneDeck", b.quit)

        old_menu, self._menu = self._menu, menu
        self.icon.setContextMenu(menu)
        if old_menu is not None:
            old_menu.deleteLater()

    def hide(self) -> None:
        if self.icon:
            self.icon.hide()
