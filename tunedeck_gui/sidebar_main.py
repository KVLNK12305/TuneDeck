"""
Entrypoint and Unix Socket IPC for TuneDeck Hyprland/Wayland Sidebar.

Usage:
    tunedeck-sidebar              # Show sidebar immediately
    tunedeck-sidebar --daemon     # Run in background, auto-show when JBL connects
    tunedeck-sidebar --toggle     # Toggle visibility of running sidebar (for Hyprland keybind)
    tunedeck-sidebar --reload-lua # Reload ~/.config/tunedeck/init.lua in running sidebar
    tunedeck-sidebar --sim        # Test sidebar without physical hardware
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from .app import create_application
from .bridge import GuiControllerBridge
from .windows.sidebar_window import SidebarWindow


def get_ipc_socket_path() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(xdg) if xdg else Path(tempfile.gettempdir())
    return base / "tunedeck-sidebar.sock"


def send_ipc_command(command: str, sock_path: Optional[Path] = None) -> bool:
    """Send a control command ('toggle', 'show', 'hide', 'reload') to a running sidebar."""
    path = sock_path or get_ipc_socket_path()
    if not path.exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(path))
            client.sendall(command.encode("utf-8"))
        return True
    except OSError:
        return False


class _IpcBridge(QObject):
    command_received = Signal(str)


def _start_ipc_server(window: SidebarWindow, sock_path: Path) -> Optional[socket.socket]:
    if sock_path.exists():
        try:
            sock_path.unlink()
        except OSError:
            pass

    ipc_bridge = _IpcBridge(window)
    def _dispatch(cmd: str):
        c = cmd.strip().lower()
        if c == "toggle":
            window.toggle_sidebar()
        elif c == "show":
            window.show_sidebar()
        elif c == "hide":
            window.hide()
        elif c == "reload":
            window.reload_lua()

    ipc_bridge.command_received.connect(_dispatch)

    try:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(4)
        srv.settimeout(0.5)
    except OSError:
        return None

    stop_flag = threading.Event()

    def _serve():
        while not stop_flag.is_set():
            try:
                conn, _ = srv.accept()
                with conn:
                    data = conn.recv(256).decode("utf-8", errors="ignore")
                    if data:
                        ipc_bridge.command_received.emit(data)
            except socket.timeout:
                continue
            except OSError:
                break

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    window._ipc_stop = stop_flag  # type: ignore[attr-defined]
    return srv


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="tunedeck-sidebar",
        description="TuneDeck Lua-Customizable Desktop Sidebar for Hyprland / Wayland",
    )
    parser.add_argument("--sim", action="store_true", default=False, help="Run in simulation mode")
    parser.add_argument("--model", type=str, default=None, help="Override JBL model profile")
    parser.add_argument("--address", "-b", type=str, default=None, help="Bluetooth MAC address")
    parser.add_argument("--daemon", action="store_true", default=False, help="Start hidden and auto-show on connect")
    parser.add_argument("--toggle", action="store_true", default=False, help="Toggle running sidebar visibility")
    parser.add_argument("--show", action="store_true", default=False, help="Show running sidebar")
    parser.add_argument("--hide", action="store_true", default=False, help="Hide running sidebar")
    parser.add_argument("--reload-lua", action="store_true", default=False, help="Reload init.lua in running sidebar")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    sock_path = get_ipc_socket_path()

    # Fast IPC commands for Hyprland keybinds
    for flag, cmd in (
        (args.toggle, "toggle"),
        (args.show, "show"),
        (args.hide, "hide"),
        (args.reload_lua, "reload"),
    ):
        if flag:
            if send_ipc_command(cmd, sock_path):
                return 0
            if cmd != "toggle":
                print("TuneDeck sidebar is not running. Start it with: tunedeck-sidebar --daemon", file=sys.stderr)
                return 1
            # --toggle when not running starts it visibly!
            break

    if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "wayland"

    # Survive terminal closure (SIGHUP) when launched in background or from interactive shells
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    app = create_application()
    persist_tray = bool(args.daemon or args.toggle)
    app.setQuitOnLastWindowClosed(not persist_tray)

    bridge = GuiControllerBridge(
        simulate=args.sim,
        sim_model=args.model,
        hw_model=args.model,
        address=args.address,
    )
    window = SidebarWindow(bridge, daemon_mode=persist_tray)
    srv = _start_ipc_server(window, sock_path)

    if not args.daemon:
        window.show_sidebar()

    bridge.start(auto_connect=True)
    exit_code = app.exec()

    if hasattr(window, "_ipc_stop"):
        window._ipc_stop.set()  # type: ignore[attr-defined]
    if srv:
        try:
            srv.close()
        except OSError:
            pass
    if sock_path.exists():
        try:
            sock_path.unlink()
        except OSError:
            pass

    bridge.shutdown()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
