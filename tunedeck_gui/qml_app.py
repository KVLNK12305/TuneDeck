"""
Window host for the QML user interface.

TuneDeckUi owns the QML engine, the shared DeckBackend, and the two windows:

- Quick Deck (QuickDeck.qml): frameless tray deck, anchored to a screen
  corner, hidden again when it loses focus (daemon mode).
- Studio (Studio.qml): the full window, created on demand and sharing the
  same backend, so both always show the same live device state.

Platform specifics that QML cannot express live here: window flags per
compositor, screen-corner anchoring, global hotkeys (Windows), config file
watching, and the tray icon.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Optional

import shiboken6
from PySide6.QtCore import QFileSystemWatcher, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication

from jblpc.lua_engine import LuaEngine
from jblpc.protocol import get_config_file

from .bridge import GuiControllerBridge
from .caelestia_theme import get_caelestia_scheme_path
from .hyprland import move_window_relative
from .qml_backend import DeckBackend
from .qml_images import IconImageProvider
from .tray import TrayController
from .win_hotkeys import WindowsHotkeyManager

QML_DIR = Path(__file__).resolve().parent / "qml"

# Deck auto-hide: wait this long after focus loss, and never within the
# grace period after showing (moving the pointer from tray icon to deck).
BLUR_HIDE_DELAY_MS = 220
SHOW_GRACE_S = 1.5
HOTPLUG_INTERVAL_MS = 3500
HOTPLUG_MIN_GAP_S = 4.5


class QmlLoadError(RuntimeError):
    """A QML file failed to compile or instantiate."""


def is_hyprland() -> bool:
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")) and not sys.platform.startswith("win")


def animations_enabled() -> bool:
    # Offscreen (tests) needs synchronous show/hide.
    return QGuiApplication.platformName() != "offscreen"


def deck_window_flags() -> Qt.WindowType:
    """Frameless, always-on-top. Non-Hyprland Wayland compositors (e.g. Mutter)
    hide unparented Qt.Tool windows, so a plain Qt.Window is used there."""
    non_hypr_wayland = QGuiApplication.platformName() == "wayland" and not is_hyprland()
    base = Qt.WindowType.Window if non_hypr_wayland else Qt.WindowType.Tool
    return Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | base


class TuneDeckUi(QObject):
    """Creates and coordinates the QML windows around one DeckBackend."""

    def __init__(
        self,
        bridge: GuiControllerBridge,
        *,
        lua_engine: Optional[LuaEngine] = None,
        daemon_mode: bool = False,
        with_deck: bool = True,
        standalone_studio: bool = False,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.bridge = bridge
        self.daemon_mode = daemon_mode
        self.standalone_studio = standalone_studio
        self.backend = DeckBackend(bridge, lua_engine=lua_engine, daemon_mode=daemon_mode, parent=self)
        self.qml_warnings: list[str] = []

        self.engine = QQmlEngine(self)
        self.engine.addImageProvider("icon", IconImageProvider())
        self.engine.rootContext().setContextProperty("backend", self.backend)
        self.engine.rootContext().setContextProperty("animationsEnabled", animations_enabled())
        self.engine.warnings.connect(self._on_qml_warnings)

        self._components: dict[QQuickWindow, QQmlComponent] = {}
        self.deck: Optional[QQuickWindow] = None
        self.studio: Optional[QQuickWindow] = None
        self._deck_shown_at = 0.0
        self._closing = False
        self._last_hotplug = 0.0

        b = self.backend
        b.studioRequested.connect(self.open_studio)
        b.deckToggleRequested.connect(self.toggle_deck)
        b.deckShowRequested.connect(self.show_deck)
        b.deckHideRequested.connect(self.hide_deck)
        b.quitRequested.connect(self.quit)

        if with_deck:
            self.deck = self._create_window("QuickDeck.qml")
            self.deck.setFlags(deck_window_flags())
            self._deck_height = self.deck.height()
            self.deck.heightChanged.connect(self._on_deck_height_changed)
            self.deck.widthChanged.connect(self._position_deck)
            self.deck.activeChanged.connect(self._on_deck_active_changed)
            b.luaChanged.connect(self._position_deck)
            self._position_deck()

        self.tray = TrayController(b, studio_only=not with_deck, parent=self)

        self.hotkeys = WindowsHotkeyManager(self)
        self.hotkeys.hotkey_triggered.connect(b.execute_mapped_command)
        b.luaChanged.connect(self._register_hotkeys)
        self._register_hotkeys()

        self._blur_timer = QTimer(self, singleShot=True, interval=BLUR_HIDE_DELAY_MS)
        self._blur_timer.timeout.connect(self._maybe_hide_on_blur)
        self._setup_watchers()

        self._hotplug_timer = QTimer(self, interval=HOTPLUG_INTERVAL_MS)
        self._hotplug_timer.timeout.connect(self._on_hotplug_tick)
        if daemon_mode and not bridge.simulate:
            self._hotplug_timer.start()

    # ── QML plumbing ────────────────────────────────────────────────────────

    def _on_qml_warnings(self, warnings) -> None:
        for w in warnings:
            msg = w.toString()
            self.qml_warnings.append(msg)
            print(f"QML: {msg}", file=sys.stderr)

    def _create_window(self, filename: str) -> QQuickWindow:
        comp = QQmlComponent(self.engine, QUrl.fromLocalFile(str(QML_DIR / filename)))
        if comp.isError():
            raise QmlLoadError("\n".join(e.toString() for e in comp.errors()))
        obj = comp.create()
        if obj is None or not isinstance(obj, QQuickWindow):
            raise QmlLoadError(f"{filename}: " + "\n".join(e.toString() for e in comp.errors()))
        # Python (TuneDeckUi) decides when windows die, not the QML GC. Under
        # PySide the created object is destroyed with its component, so the
        # component is kept for as long as the window lives.
        QQmlEngine.setObjectOwnership(obj, QQmlEngine.ObjectOwnership.CppOwnership)
        self._components[obj] = comp
        obj.destroyed.connect(lambda *_: self._components.pop(obj, None))
        return obj

    # ── Deck visibility ─────────────────────────────────────────────────────

    def deck_visible(self) -> bool:
        return bool(self.deck and self.deck.property("shown"))

    def show_deck(self) -> None:
        if not self.deck:
            return
        self._deck_shown_at = time.monotonic()
        self.backend.syncVolume()
        self._position_deck()
        self.deck.setProperty("shown", True)
        self.deck.raise_()
        self.deck.requestActivate()

    def hide_deck(self) -> None:
        if self.deck:
            self._blur_timer.stop()
            self.deck.setProperty("shown", False)

    def toggle_deck(self) -> None:
        if not self.deck:
            self._open_deck_elsewhere()
        elif self.deck_visible():
            self.hide_deck()
        else:
            self.show_deck()

    def _open_deck_elsewhere(self) -> None:
        """Studio-only process: ask a running deck daemon, else start one."""
        from .sidebar_main import get_ipc_socket_path, send_ipc_command

        if send_ipc_command("toggle", get_ipc_socket_path()):
            return
        import subprocess

        from jblpc.setup_cmd import windowless_command

        args = [*windowless_command("tunedeck-sidebar", "tunedeck_gui.sidebar_main"), "--toggle"]
        if self.bridge.simulate:
            args.append("--sim")
        subprocess.Popen(args, start_new_session=True)

    def _should_stay_open(self) -> bool:
        d = self.deck
        if d is None or not self.deck_visible():
            return False
        if not self.daemon_mode or not self.backend.snapshot.sidebar.auto_hide_on_blur:
            return True
        if self.backend.customizeMode or d.property("busy"):
            return True  # editing tiles or a popup (command palette) is open
        if d.isActive() or d.property("hovered"):
            return True
        return (time.monotonic() - self._deck_shown_at) < SHOW_GRACE_S

    def _on_deck_active_changed(self) -> None:
        if self.deck and self.deck.isActive():
            self._blur_timer.stop()
        elif not self._should_stay_open():
            self._blur_timer.start()

    def _maybe_hide_on_blur(self) -> None:
        if not self._should_stay_open():
            self.hide_deck()

    def _on_deck_height_changed(self, height: int) -> None:
        old, self._deck_height = self._deck_height, height
        if not is_hyprland():
            self._position_deck()
            return
        # Hyprland's move rule only ran when the window was mapped; keep a
        # bottom-anchored deck's bottom edge fixed as its content grows/shrinks.
        if self.deck_visible() and old != height and self.backend.snapshot.sidebar.anchor in ("bottom-left", "bottom-right", "auto"):
            move_window_relative(0, old - height, self.deck.title())

    def _position_deck(self) -> None:
        """Anchor the deck to the configured screen corner (init.lua `sidebar.anchor`)."""
        d = self.deck
        if d is None or is_hyprland():
            return  # Hyprland places it via window rules (scripts/setup-hyprland.sh)
        screen = d.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        sb = self.backend.snapshot.sidebar
        geo = screen.availableGeometry()
        w, h = d.width(), d.height()
        has_caelestia = get_caelestia_scheme_path().exists()
        margin_left = sb.margin_left if (has_caelestia or sb.margin_left != 72) else sb.margin
        anchor = "bottom-right" if sb.anchor == "auto" else sb.anchor
        right = geo.x() + geo.width() - w - sb.margin
        left = geo.x() + margin_left
        bottom = geo.y() + geo.height() - h - sb.margin_bottom
        top = geo.y() + sb.margin
        x, y = {
            "bottom-left": (left, bottom),
            "bottom-right": (right, bottom),
            "right": (right, top),
            "top-right": (right, top),
        }.get(anchor, (left, top))
        d.setPosition(max(geo.x(), x), max(geo.y(), y))

    # ── Studio ──────────────────────────────────────────────────────────────

    def open_studio(self, tab: str = "sound") -> None:
        tab = tab if tab in ("sound", "eq", "health") else "sound"
        if self.deck is not None:
            self.hide_deck()
            app = QApplication.instance()
            if app is not None and not self.daemon_mode:
                app.setQuitOnLastWindowClosed(False)
        if self.studio is None:
            self.studio = self._create_window("Studio.qml")
            # Not `closing`: PySide cannot convert its QQuickCloseEvent argument,
            # so a Python slot on it never runs. Hiding covers the close button,
            # Esc-to-close and window-manager closes alike.
            self.studio.visibleChanged.connect(self._on_studio_visible_changed)
        self.studio.setProperty("currentTab", tab)
        self.studio.show()
        self.studio.raise_()
        self.studio.requestActivate()

    def _on_studio_visible_changed(self, visible: bool) -> None:
        if not visible and not self._closing:
            # Defer: the window must not be deleted inside its own signal.
            QTimer.singleShot(0, self, self._on_studio_closed)

    def _on_studio_closed(self) -> None:
        studio = self.studio
        if studio is None or studio.isVisible() or self._closing:
            return  # already handled, or reopened before the deferred call ran
        self.studio = None
        shiboken6.delete(studio)  # safe here: we are outside the window's own signals
        self._components.pop(studio, None)
        if self.deck is None:
            # Standalone Studio: free the RFCOMM socket before a deck daemon reclaims it.
            if self.standalone_studio and not self.bridge.simulate:
                self.bridge.disconnect_and_wait()
            try:
                from .sidebar_main import get_ipc_socket_path, send_ipc_command

                send_ipc_command("reclaim", get_ipc_socket_path())
            except OSError:
                pass
            self.quit()
            return
        self.backend.reloadLua()
        if not self.daemon_mode and not self._closing:
            self.show_deck()
            app = QApplication.instance()
            if app is not None:
                app.setQuitOnLastWindowClosed(True)

    # ── Background duties ───────────────────────────────────────────────────

    def _register_hotkeys(self) -> None:
        sb = self.backend.snapshot.sidebar
        bindings = dict(sb.hotkeys or {})
        if sb.hotkey:
            bindings[sb.hotkey] = "toggle"
        registered, failed = self.hotkeys.register_bindings(bindings)
        if registered:
            self.backend.handleLuaUiCommand(f"log:Global hotkeys: {', '.join(registered)}")
        if failed:
            self.backend.handleLuaUiCommand(f"log:Hotkey unavailable (taken by another app): {', '.join(failed)}")

    def _setup_watchers(self) -> None:
        self._watcher = QFileSystemWatcher(self)
        paths = [p for p in (self.backend.lua.script_path, get_caelestia_scheme_path(), get_config_file()) if p.exists()]
        if paths:
            self._watcher.addPaths([str(p) for p in paths])
        self._reload_timer = QTimer(self, singleShot=True, interval=200)
        self._reload_timer.timeout.connect(self.backend.reloadLua)
        self._watcher.fileChanged.connect(self._on_watched_file)

    def _on_watched_file(self, path: str) -> None:
        # Editors replace files on save, which drops the watch; re-add it.
        if os.path.exists(path) and path not in self._watcher.files():
            self._watcher.addPath(path)
        self._reload_timer.start()

    def _on_hotplug_tick(self) -> None:
        if self.bridge.controller.connected:
            return
        now = time.monotonic()
        if now - self._last_hotplug >= HOTPLUG_MIN_GAP_S:
            self._last_hotplug = now
            self.bridge.probe_and_connect_async()

    def ensure_connected(self) -> None:
        """A second ``--daemon`` launch: reconnect if needed, never rebuild the UI."""
        if not self.bridge.simulate:
            self._on_hotplug_tick()

    def reclaim_connection(self) -> None:
        """Reload config and reconnect if another TuneDeck window released the device."""
        self._last_hotplug = 0.0
        self.backend.reloadLua()
        if not self.bridge.simulate and not self.bridge.controller.connected:
            self.bridge.probe_and_connect_async()

    # ── Shutdown ────────────────────────────────────────────────────────────

    def quit(self) -> None:
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        for t in (self._blur_timer, self._reload_timer, self._hotplug_timer):
            t.stop()
        self.hotkeys.unregister_all()
        self.tray.hide()
        # Destroy the windows before the backend they bind to; otherwise every
        # binding re-evaluates against a deleted `backend` during teardown.
        for attr in ("studio", "deck"):
            win = getattr(self, attr)
            if win is not None:
                setattr(self, attr, None)
                win.hide()
                self._components.pop(win, None)
                shiboken6.delete(win)
        self.backend.shutdown()
