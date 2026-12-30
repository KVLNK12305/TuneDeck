"""
Cross-platform package setup and SideDeck activator for TuneDeck.

Works standalone from any global/tool install (``uv tool install``, ``pipx install``,
or ``pip install``) without requiring a git checkout or manual venv activation:
  1. Creates starter Lua config (``~/.config/tunedeck/init.lua`` or ``%APPDATA%\\tunedeck\\init.lua``)
  2. Installs desktop app launchers, shortcuts, and login autostart (unless ``--no-startup``)
  3. Launches & activates the Quick Control SideDeck daemon immediately (unless ``--no-start``)
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from .lua_engine import ensure_default_lua_config, get_user_lua_path
from .protocol import PS_UTF8
from .updater import detect_install_method


def _find_logo_png() -> Optional[Path]:
    """Locate bundled TuneDeck logo PNG inside package or repo fallback."""
    pkg_logo = Path(__file__).resolve().parent.parent / "tunedeck_gui" / "assets" / "logo.png"
    if pkg_logo.exists():
        return pkg_logo
    repo_logo = Path(__file__).resolve().parent.parent / "assets" / "logo.png"
    if repo_logo.exists():
        return repo_logo
    return None


def _resolve_python_windowless() -> Path:
    """Return pythonw.exe on Windows if present alongside sys.executable, else sys.executable."""
    exe = Path(sys.executable)
    if sys.platform.startswith("win") and exe.name.lower() == "python.exe":
        pyw = exe.with_name("pythonw.exe")
        if pyw.exists():
            return pyw
    return exe


def _resolve_entrypoint(name: str) -> list[str]:
    """Return command vector to run a TuneDeck entrypoint cleanly from the active install."""
    sibling_names = [f"{name}.exe", name] if sys.platform.startswith("win") else [name]
    bin_dir = Path(sys.executable).resolve().parent
    for cand in sibling_names:
        p = bin_dir / cand
        if p.exists():
            return [str(p)]
    which_path = shutil.which(name)
    if which_path:
        return [which_path]
    if name == "tunedeck-gui":
        return [str(_resolve_python_windowless()), "-m", "tunedeck_gui"]
    if name == "tunedeck-sidebar":
        return [str(_resolve_python_windowless()), "-m", "tunedeck_gui.sidebar_main"]
    return [sys.executable, "-m", "jblpc"]


def windowless_command(name: str, module: str) -> list[str]:
    """Command to start a desktop entrypoint without opening a console window."""
    if getattr(sys, "frozen", False):
        return _resolve_entrypoint(name)  # no interpreter to pass "-m" to
    return [str(_resolve_python_windowless()), "-m", module]


def ensure_platform_lua_config(target_path: Optional[Path] = None) -> tuple[Path, bool]:
    """Create starter init.lua if missing with OS-appropriate anchor defaults."""
    dest = target_path or get_user_lua_path()
    existed = dest.exists()
    ensure_default_lua_config(dest)
    created = (not existed) and dest.exists()
    if created:
        text = dest.read_text(encoding="utf-8")
        if sys.platform.startswith("win"):
            text = text.replace('anchor = "auto"', 'anchor = "bottom-right"', 1)
        dest.write_text(text, encoding="utf-8")
    return dest, created


def generate_windows_ico(logo_png: Path, dest_ico: Path) -> bool:
    """Generate a multi-size .ico from PNG using PySide6 (offscreen, no external deps)."""
    if not logo_png.exists():
        return False
    dest_ico.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "import os, struct\n"
        "os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
        "from PySide6.QtCore import QBuffer, QIODevice, Qt\n"
        "from PySide6.QtGui import QImage\n"
        f"img = QImage({str(logo_png)!r})\n"
        "if img.isNull(): raise SystemExit(1)\n"
        "blobs = []\n"
        "for s in (16, 32, 48, 64, 128, 256):\n"
        "    sc = img.scaled(s, s, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)\n"
        "    buf = QBuffer(); buf.open(QIODevice.OpenModeFlag.WriteOnly); sc.save(buf, 'PNG')\n"
        "    blobs.append((s, bytes(buf.data())))\n"
        "hdr = struct.pack('<HHH', 0, 1, len(blobs))\n"
        "off = 6 + 16 * len(blobs)\n"
        "ent = bytearray(); pay = bytearray()\n"
        "for s, d in blobs:\n"
        "    dim = 0 if s >= 256 else s\n"
        "    ent += struct.pack('<BBBBHHII', dim, dim, 0, 0, 1, 32, len(d), off)\n"
        "    pay += d; off += len(d)\n"
        f"with open({str(dest_ico)!r}, 'wb') as f: f.write(hdr + bytes(ent) + bytes(pay))\n"
    )
    res = subprocess.run([sys.executable, "-c", script], capture_output=True, encoding="utf-8", errors="replace", timeout=15)
    return res.returncode == 0 and dest_ico.exists()


def _create_windows_shortcut(
    shortcut_path: Path,
    target_path: Path,
    arguments: str,
    workdir: Path,
    description: str,
    icon_path: Optional[Path] = None,
) -> None:
    """Create a Windows .lnk shortcut via WScript.Shell COM without opening any window."""
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)

    def _ps_quote(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    icon_stmt = f"$s.IconLocation = {_ps_quote(str(icon_path))}\n" if (icon_path and icon_path.exists()) else ""
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell\n"
        f"$s = $ws.CreateShortcut({_ps_quote(str(shortcut_path))})\n"
        f"$s.TargetPath = {_ps_quote(str(target_path))}\n"
        f"$s.Arguments = {_ps_quote(arguments)}\n"
        f"$s.WorkingDirectory = {_ps_quote(str(workdir))}\n"
        f"$s.Description = {_ps_quote(description)}\n"
        "$s.WindowStyle = 7\n"
        f"{icon_stmt}"
        "$s.Save()\n"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        check=True,
        capture_output=True,
        encoding="utf-8", errors="replace",
        timeout=15,
    )


def _setup_windows(*, startup: bool, desktop: bool, uninstall: bool) -> list[str]:
    messages: list[str] = []
    appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    start_menu_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "TuneDeck"
    startup_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"

    # Resolve Desktop path accurately via Windows Shell Folders if needed
    desktop_dir = Path.home() / "Desktop"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", PS_UTF8 + "[Environment]::GetFolderPath('Desktop')"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            desktop_dir = Path(r.stdout.strip())
    except Exception:
        pass

    app_lnk = start_menu_dir / "TuneDeck.lnk"
    deck_lnk = start_menu_dir / "TuneDeck Quick Deck.lnk"
    desk_app_lnk = desktop_dir / "TuneDeck.lnk"
    desk_deck_lnk = desktop_dir / "TuneDeck Quick Deck.lnk"
    startup_lnk = startup_dir / "TuneDeck Quick Deck.lnk"
    config_ico = get_user_lua_path().parent / "logo.ico"

    packaged = detect_install_method()[0] == "windows_installer"
    if uninstall:
        from tunedeck_gui.sidebar_main import send_ipc_command
        send_ipc_command("quit")
        if packaged:
            return ["Stopped the Quick Deck. To remove TuneDeck, use Windows Settings > Apps > Installed apps."]
        for p in (app_lnk, deck_lnk, desk_app_lnk, desk_deck_lnk, startup_lnk, config_ico):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
        if start_menu_dir.exists():
            shutil.rmtree(start_menu_dir, ignore_errors=True)
        messages.append("Removed TuneDeck Start Menu, Desktop, and Startup shortcuts.")
        return messages

    if packaged:
        return ["Shortcuts and login startup are managed by the TuneDeck setup file."]

    logo_png = _find_logo_png()
    icon_target = config_ico if (logo_png and generate_windows_ico(logo_png, config_ico)) else logo_png
    pyw = _resolve_python_windowless()
    workdir = Path.home()

    _create_windows_shortcut(
        app_lnk, pyw, "-m tunedeck_gui", workdir,
        "TuneDeck Audio Studio for JBL Devices", icon_target,
    )
    _create_windows_shortcut(
        deck_lnk, pyw, "-m tunedeck_gui.sidebar_main --toggle", workdir,
        "Toggle TuneDeck Quick Control Deck (Ctrl+Alt+J)", icon_target,
    )
    messages.append(f"Created Start Menu shortcuts in {start_menu_dir}")

    if desktop:
        _create_windows_shortcut(
            desk_app_lnk, pyw, "-m tunedeck_gui", workdir,
            "TuneDeck Audio Studio for JBL Devices", icon_target,
        )
        _create_windows_shortcut(
            desk_deck_lnk, pyw, "-m tunedeck_gui.sidebar_main --toggle", workdir,
            "Toggle TuneDeck Quick Control Deck (Ctrl+Alt+J)", icon_target,
        )
        messages.append(f"Created Desktop shortcuts in {desktop_dir}")

    if startup:
        _create_windows_shortcut(
            startup_lnk, pyw, "-m tunedeck_gui.sidebar_main --daemon", workdir,
            "TuneDeck Quick Control Deck Tray Daemon", icon_target,
        )
        messages.append(f"Enabled login startup shortcut ({startup_lnk.name})")

    return messages


def _write_linux_launchers(app_desktop: Path, deck_desktop: Path, gui_cmd: str, sidebar_cmd: str, icon_line: str) -> None:
    app_desktop.parent.mkdir(parents=True, exist_ok=True)
    app_desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=TuneDeck\n"
        "GenericName=Headphone Controller\n"
        "Comment=Control JBL headphones, earbuds and speakers\n"
        f"Exec={gui_cmd}\n"
        f"{icon_line}"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;\n"
        "Keywords=JBL;headphones;bluetooth;ANC;equalizer;\n"
        "Actions=Simulator;Deck;\n\n"
        "[Desktop Action Simulator]\n"
        "Name=Open in Demo Mode\n"
        f"Exec={gui_cmd} --sim\n\n"
        "[Desktop Action Deck]\n"
        "Name=Toggle Quick Control Deck\n"
        f"Exec={sidebar_cmd} --toggle\n",
        encoding="utf-8",
    )
    deck_desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=TuneDeck Quick Deck\n"
        "GenericName=Headphone Quick Controls\n"
        "Comment=Compact tray icon and customizable audio control deck\n"
        f"Exec={sidebar_cmd} --toggle\n"
        f"{icon_line}"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;\n"
        "Keywords=JBL;ANC;volume;tray;deck;\n",
        encoding="utf-8",
    )


def _setup_linux(*, startup: bool, uninstall: bool) -> list[str]:
    messages: list[str] = []
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    apps_dir = xdg_data / "applications"
    autostart_dir = xdg_cfg / "autostart"
    systemd_dir = xdg_cfg / "systemd" / "user"

    app_desktop = apps_dir / "tunedeck.desktop"
    deck_desktop = apps_dir / "tunedeck-deck.desktop"
    autostart_file = autostart_dir / "tunedeck-sidebar.desktop"
    service_file = systemd_dir / "tunedeck-sidebar.service"

    if uninstall:
        if shutil.which("systemctl"):
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", "tunedeck-sidebar.service"],
                capture_output=True,
            )
        from tunedeck_gui.sidebar_main import send_ipc_command
        send_ipc_command("quit")
        for p in (app_desktop, deck_desktop, autostart_file, service_file):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
        messages.append("Removed Linux desktop entries, autostart, and systemd user unit.")
        return messages

    gui_cmd = " ".join(_resolve_entrypoint("tunedeck-gui"))
    sidebar_cmd = " ".join(_resolve_entrypoint("tunedeck-sidebar"))
    logo_png = _find_logo_png()
    icon_line = f"Icon={logo_png}\n" if logo_png else "Icon=audio-headphones\n"

    # The Arch package ships the launchers and the unit; per-user copies would hide them.
    packaged = detect_install_method()[0] == "pacman"
    if packaged:
        for p in (app_desktop, deck_desktop, service_file):
            p.unlink(missing_ok=True)
        messages.append("Using the application entries from the Arch package")
    else:
        _write_linux_launchers(app_desktop, deck_desktop, gui_cmd, sidebar_cmd, icon_line)
        messages.append(f"Installed Linux application entries in {apps_dir}")
        if shutil.which("update-desktop-database"):
            subprocess.run(["update-desktop-database", str(apps_dir)], capture_output=True)

    if startup:
        autostart_dir.mkdir(parents=True, exist_ok=True)
        autostart_file.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=TuneDeck Tray Daemon\n"
            "Comment=Keep TuneDeck Quick Deck running in system tray\n"
            f"Exec={sidebar_cmd} --daemon\n"
            f"{icon_line}"
            "Terminal=false\n"
            "Hidden=false\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )
        messages.append(f"Enabled XDG tray autostart at {autostart_file}")

        if shutil.which("systemctl"):
            chk = subprocess.run(["systemctl", "--user", "status"], capture_output=True)
            if chk.returncode in (0, 3):  # systemd user manager active
                if not packaged:
                    systemd_dir.mkdir(parents=True, exist_ok=True)
                    service_file.write_text(
                        "[Unit]\n"
                        "Description=TuneDeck JBL Quick Deck & Tray Daemon\n"
                        "After=graphical-session.target bluetooth.service\n"
                        "PartOf=graphical-session.target\n\n"
                        "[Service]\n"
                        "Type=simple\n"
                        f"ExecStart={sidebar_cmd} --daemon\n"
                        "Restart=on-failure\n"
                        "RestartSec=2\n"
                        "KillMode=process\n\n"
                        "[Install]\n"
                        "WantedBy=graphical-session.target\n",
                        encoding="utf-8",
                    )
                subprocess.run(
                    ["systemctl", "--user", "import-environment", "WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"],
                    capture_output=True,
                )
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
                subprocess.run(["systemctl", "--user", "enable", "--now", "tunedeck-sidebar.service"], capture_output=True)
                messages.append("Enabled systemd --user unit tunedeck-sidebar.service")

    return messages


def _setup_macos(*, startup: bool, uninstall: bool) -> list[str]:
    messages: list[str] = []
    agents_dir = Path.home() / "Library" / "LaunchAgents"
    plist_path = agents_dir / "com.tunedeck.sidebar.plist"

    if uninstall:
        if plist_path.exists():
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            plist_path.unlink(missing_ok=True)
        from tunedeck_gui.sidebar_main import send_ipc_command
        send_ipc_command("quit")
        messages.append("Removed macOS LaunchAgent.")
        return messages

    if startup:
        cmd = _resolve_entrypoint("tunedeck-sidebar") + ["--daemon"]
        args_xml = "\n        ".join(f"<string>{a}</string>" for a in cmd)
        agents_dir.mkdir(parents=True, exist_ok=True)
        plist_path.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n<dict>\n'
            "  <key>Label</key><string>com.tunedeck.sidebar</string>\n"
            f"  <key>ProgramArguments</key>\n  <array>\n        {args_xml}\n  </array>\n"
            "  <key>RunAtLoad</key><true/>\n"
            "</dict>\n</plist>\n",
            encoding="utf-8",
        )
        subprocess.run(["launchctl", "load", "-w", str(plist_path)], capture_output=True)
        messages.append(f"Enabled macOS LaunchAgent at {plist_path}")
    return messages


def activate_sidebar_now(simulate: bool = False) -> bool:
    """Ensure the Quick Control SideDeck daemon is running in background and show it."""
    from tunedeck_gui.sidebar_main import get_ipc_socket_path, send_ipc_command

    sock_path = get_ipc_socket_path()
    if send_ipc_command("show", sock_path):
        return True

    cmd = [*windowless_command("tunedeck-sidebar", "tunedeck_gui.sidebar_main"), "--daemon"]
    if simulate:
        cmd.append("--sim")

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform.startswith("win"):
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        )
        kwargs["creationflags"] = creationflags
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
        kwargs["close_fds"] = True

    subprocess.Popen(cmd, **kwargs)

    # Wait briefly for daemon IPC socket/port and pop the SideDeck into view
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if send_ipc_command("show", sock_path):
            return True
        time.sleep(0.2)
    return sock_path.exists()


def run_setup(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tunedeck setup",
        description="Configure TuneDeck shortcuts, starter init.lua, autostart, and activate the Quick SideDeck.",
    )
    parser.add_argument("--no-startup", action="store_true", help="Skip registering login startup / tray autostart")
    parser.add_argument("--no-desktop", action="store_true", help="Skip creating Desktop shortcuts (Windows)")
    parser.add_argument("--no-start", action="store_true", help="Skip launching Quick SideDeck immediately")
    parser.add_argument("--sim", action="store_true", help="Launch Quick SideDeck in demo mode (no real headset)")
    parser.add_argument("--uninstall", action="store_true", help="Remove TuneDeck shortcuts, autostart, and stop daemon")
    args = parser.parse_args(argv)

    print("=== TuneDeck Package Setup & SideDeck Activation ===")

    if args.uninstall:
        if sys.platform.startswith("win"):
            msgs = _setup_windows(startup=False, desktop=False, uninstall=True)
        elif sys.platform == "darwin":
            msgs = _setup_macos(startup=False, uninstall=True)
        else:
            msgs = _setup_linux(startup=False, uninstall=True)
        for m in msgs:
            print(f"  [ok] {m}")
        return 0

    lua_path, created = ensure_platform_lua_config()
    print(f"  [ok] {'Created' if created else 'Kept existing'} Lua config: {lua_path}")

    if sys.platform.startswith("win"):
        msgs = _setup_windows(startup=not args.no_startup, desktop=not args.no_desktop, uninstall=False)
    elif sys.platform == "darwin":
        msgs = _setup_macos(startup=not args.no_startup, uninstall=False)
    else:
        msgs = _setup_linux(startup=not args.no_startup, uninstall=False)

    for m in msgs:
        print(f"  [ok] {m}")

    if not args.no_start:
        shown = activate_sidebar_now(simulate=args.sim)
        hotkey_hint = "Ctrl+Alt+J" if sys.platform.startswith("win") else "tray icon / --toggle"
        if shown:
            print(f"  [ok] Quick Control SideDeck is ACTIVE ({hotkey_hint})")
        else:
            print("  [ok] Quick Control SideDeck daemon started in background")

    print("\nReady! No virtualenv activation needed:")
    print("  • Audio Studio GUI : tunedeck-gui")
    print("  • Quick SideDeck   : tunedeck-sidebar --toggle")
    print("  • Terminal UI / CLI: tunedeck   /   tunedeck cli status")
    return 0
