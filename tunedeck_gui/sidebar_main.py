"""
Cross-Platform Entrypoint and Local IPC for TuneDeck Quick Settings Deck.

Supports Linux (Hyprland, GNOME, KDE, Sway, XFCE, X11/Wayland), Windows 10/11, and macOS:
- Uses Unix Domain Sockets on POSIX and 127.0.0.1 loopback portfile on Windows.

Usage:
    tunedeck-sidebar              # Show Quick Deck immediately
    tunedeck-sidebar --daemon     # Sit quietly in tray, reconnect on Bluetooth attach
    tunedeck-sidebar --toggle     # Toggle visibility of running deck (for hotkeys)
    tunedeck-sidebar --reload-lua # Reload init.lua and palette in running deck
    tunedeck-sidebar --sim        # Test deck without physical hardware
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

from .app import check_linux_display_libs, create_application
from .bridge import GuiControllerBridge
from .windows.sidebar_window import SidebarWindow

_USE_UNIX_IPC = hasattr(socket, "AF_UNIX") and not sys.platform.startswith("win")


def get_ipc_socket_path() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(xdg) if xdg else Path(tempfile.gettempdir())
    ext = "sock" if _USE_UNIX_IPC else "port"
    return base / f"tunedeck-sidebar.{ext}"


def send_ipc_command(command: str, sock_path: Optional[Path] = None) -> bool:
    """Send a control command ('toggle', 'show', 'hide', 'reload') to a running deck."""
    path = sock_path or get_ipc_socket_path()
    if not path.exists():
        return False
    try:
        if _USE_UNIX_IPC and path.suffix != ".port":
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(1.0)
                client.connect(str(path))
                client.sendall(command.encode("utf-8"))
            return True
        port = int(path.read_text(encoding="utf-8").strip())
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(("127.0.0.1", port))
            client.sendall(command.encode("utf-8"))
        return True
    except (OSError, ValueError):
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
            window.hide_sidebar()
        elif c == "reload":
            window.reload_lua()
        elif c == "reconnect":
            window.ensure_connected()
        elif c == "reclaim":
            window.reclaim_connection()
        elif c == "studio" or c.startswith("studio:"):
            tab = c.split(":", 1)[1].strip() if ":" in c else "sound"
            if tab not in ("sound", "eq", "health"):
                tab = "sound"
            window._open_full_gui(tab=tab)
        elif c == "quit":
            window._quit_app()

    ipc_bridge.command_received.connect(_dispatch)

    try:
        if _USE_UNIX_IPC and sock_path.suffix != ".port":
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
        else:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            port = srv.getsockname()[1]
            sock_path.write_text(str(port), encoding="utf-8")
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
        description="TuneDeck Lua-Customizable Quick Control Deck (Linux / Windows / macOS)",
    )
    parser.add_argument("--sim", action="store_true", default=False, help="Run in simulation mode")
    parser.add_argument("--model", type=str, default=None, help="Override JBL model profile")
    parser.add_argument("--address", "-b", type=str, default=None, help="Bluetooth MAC address")
    parser.add_argument("--daemon", action="store_true", default=False, help="Run persistently in system tray")
    parser.add_argument("--toggle", action="store_true", default=False, help="Toggle running deck visibility")
    parser.add_argument("--show", action="store_true", default=False, help="Show running deck")
    parser.add_argument("--hide", action="store_true", default=False, help="Hide running deck")
    parser.add_argument("--reload-lua", action="store_true", default=False, help="Reload init.lua in running deck")
    parser.add_argument("--quit", action="store_true", default=False, help="Gracefully stop a running deck daemon")
    parser.add_argument("--replace", action="store_true", default=False, help="Replace any existing deck daemon")
    parser.add_argument("--no-tray", action="store_true", default=False, help="Exit when closed instead of staying in system tray")
    parser.add_argument("--setup", action="store_true", default=False, help="Configure shortcuts, autostart, and activate SideDeck")
    parser.add_argument("--update", action="store_true", default=False, help="Check for and install TuneDeck updates")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    if args.setup:
        from jblpc.setup_cmd import run_setup
        setup_args = ["--sim"] if args.sim else []
        return run_setup(setup_args)
    if args.update:
        from jblpc.updater import run_update_cli
        return run_update_cli([])
    sock_path = get_ipc_socket_path()

    for flag, cmd in (
        (args.toggle, "toggle"),
        (args.show, "show"),
        (args.hide, "hide"),
        (args.reload_lua, "reload"),
        (args.quit, "quit"),
    ):
        if flag:
            if send_ipc_command(cmd, sock_path):
                return 0
            if cmd == "quit":
                return 0
            if cmd != "toggle":
                print("TuneDeck deck is not running. Start it with: tunedeck-sidebar --daemon", file=sys.stderr)
                return 1
            break

    # Prevent duplicate tray daemons when launching `tunedeck-sidebar` or `--daemon` twice
    if args.replace:
        if send_ipc_command("quit", sock_path):
            import time
            time.sleep(0.35)
    elif args.daemon:
        # Already running: just make sure it is connected. Exit 0 so a
        # Restart=on-failure unit does not relaunch us in a loop.
        if send_ipc_command("reconnect", sock_path):
            return 0
    elif send_ipc_command("show", sock_path):
        return 0

    hint = check_linux_display_libs(
        prefer_wayland=bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")),
    )
    if hint:
        print(hint, file=sys.stderr)
        return 1

    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)

    app = create_application()
    app.setDesktopFileName("io.github.tunedeck.tunedeck-sidebar")
    persist_tray = not bool(args.no_tray)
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
