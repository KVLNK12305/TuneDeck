"""
Application bootstrap and runner for TuneDeck GUI.
"""

import ctypes.util
import os
import signal
import sys
from typing import Optional

# Suppress benign Qt Wayland textinput warnings on Linux
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.wayland.textinput=false;*.debug=false")

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .theme import (
    default_stylesheet,
    COLOR_BG_DARK,
    COLOR_BG_CARD,
    COLOR_BG_CARD_ALT,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_MUTED,
)
from .bridge import GuiControllerBridge
from .icons import create_app_icon


def check_linux_display_libs(*, prefer_wayland: bool = False) -> Optional[str]:
    """Return a hint if Qt can't open a window on Linux/BSD, instead of letting Qt abort.

    When `prefer_wayland` is True (e.g. Hyprland where compositor windowrules position
    the deck), native Wayland is chosen first. Otherwise X11/XWayland (`xcb`) is used
    when `libxcb-cursor` is available so frameless floating decks can position themselves.
    """
    if not sys.platform.startswith(("linux", "freebsd", "openbsd", "netbsd")):
        return None
    if os.environ.get("QT_QPA_PLATFORM"):
        return None
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return (
            "TuneDeck GUI needs a graphical desktop session, and none was found "
            "(no DISPLAY or WAYLAND_DISPLAY, e.g. over SSH).\n"
            "Use the terminal UI instead:  tunedeck"
        )
    if prefer_wayland and os.environ.get("WAYLAND_DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "wayland"
        return None
    if ctypes.util.find_library("xcb-cursor") and os.environ.get("DISPLAY"):
        return None
    if os.environ.get("WAYLAND_DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "wayland"
        return None
    return (
        "TuneDeck GUI can't open a window: the system library libxcb-cursor is missing "
        "(required by Qt 6.5+ on X11).\n"
        "Install it, then run tunedeck-gui again:\n"
        "  Ubuntu/Debian:  sudo apt install libxcb-cursor0\n"
        "  Fedora:         sudo dnf install xcb-util-cursor\n"
        "  Arch:           sudo pacman -S xcb-util-cursor\n"
        "Or use the terminal UI instead:  tunedeck"
    )


def _dark_palette() -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: COLOR_BG_DARK,
        QPalette.ColorRole.Base: COLOR_BG_CARD,
        QPalette.ColorRole.AlternateBase: COLOR_BG_CARD_ALT,
        QPalette.ColorRole.Button: COLOR_BG_CARD_ALT,
        QPalette.ColorRole.WindowText: COLOR_TEXT_PRIMARY,
        QPalette.ColorRole.Text: COLOR_TEXT_PRIMARY,
        QPalette.ColorRole.ButtonText: COLOR_TEXT_PRIMARY,
        QPalette.ColorRole.ToolTipBase: COLOR_BG_CARD_ALT,
        QPalette.ColorRole.ToolTipText: COLOR_TEXT_PRIMARY,
        QPalette.ColorRole.PlaceholderText: COLOR_TEXT_MUTED,
        QPalette.ColorRole.Highlight: COLOR_JBL_ORANGE,
        QPalette.ColorRole.HighlightedText: "#FFFFFF",
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    return pal


def create_application() -> QApplication:
    """Create and configure the Qt Application instance."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)

    app.setApplicationName("TuneDeck")
    app.setApplicationDisplayName("TuneDeck — JBL Audio Controller")
    app.setOrganizationName("TuneDeck")
    app.setOrganizationDomain("tunedeck.github.io")
    app.setWindowIcon(create_app_icon())
    # Fusion + an explicit dark palette keep the look identical regardless of the
    # desktop's own (possibly light) theme.
    app.setStyle("Fusion")
    app.setPalette(_dark_palette())
    app.setStyleSheet(default_stylesheet())  # tray menu and native dialogs
    # The windows are QML. "Basic" is fully restylable and looks the same on
    # every platform, which the palette-driven components rely on.
    from PySide6.QtQuickControls2 import QQuickStyle

    QQuickStyle.setStyle("Basic")
    return app


def quit_on_signals(app: QApplication) -> QTimer:
    """Quit cleanly on SIGTERM (systemd) and Ctrl+C, so the headset is released.

    Keep the returned timer: Python only runs signal handlers when Qt calls
    back into it, which an idle app may not do for a long time.
    """
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: app.quit())
    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(500)
    return timer


def run_gui(
    simulate: bool = False,
    model: Optional[str] = None,
    address: Optional[str] = None,
    initial_tab: str = "sound",
) -> int:
    """Launch the GUI application.

    Hardware mode by default: if a Quick Deck daemon (`tunedeck-sidebar`) is
    already running, delegate to it over IPC so Studio and Quick Deck share the
    live controller bridge and RFCOMM socket in-process.
    """
    if not simulate and model is None and address is None:
        from .sidebar_main import get_ipc_socket_path, send_ipc_command

        if send_ipc_command(f"studio:{initial_tab}", get_ipc_socket_path()):
            return 0

    app = create_application()

    bridge = GuiControllerBridge(
        simulate=simulate,
        sim_model=model,
        hw_model=model,
        address=address,
    )

    from .qml_app import TuneDeckUi

    # Studio only: no deck window in this process. Closing Studio quits and
    # hands the device back to a deck daemon if one is running.
    ui = TuneDeckUi(bridge, with_deck=False, standalone_studio=True)
    ui.open_studio(initial_tab)
    bridge.start(auto_connect=True)

    _signals = quit_on_signals(app)
    exit_code = app.exec()
    ui.close()
    bridge.shutdown()
    return exit_code
