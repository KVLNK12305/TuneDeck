"""Tests for zero-venv package installation metadata, built-in setup, and SideDeck activation."""

import sys
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest

from jblpc import setup_cmd
from tunedeck_gui.sidebar_main import parse_args as parse_sidebar_args


def test_pyproject_bundles_gui_and_assets():
    """Single-package install must pull PySide6 GUI + package assets without extra flags."""
    repo_root = Path(__file__).resolve().parent.parent
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))

    deps = "\n".join(data["project"]["dependencies"])
    assert "PySide6-Essentials" in deps
    assert "textual" in deps
    assert "dbus-fast" in deps

    scripts = data["project"]["scripts"]
    assert set(scripts) >= {"tunedeck", "jblpc", "tunedeck-gui", "tunedeck-sidebar"}

    pkg_data = data["tool"]["setuptools"]["package-data"]
    assert "*.lua" in pkg_data["jblpc.lua_runtime"]
    assert "assets/*.png" in pkg_data["tunedeck_gui"]
    assert "assets/devices/*.jpg" in pkg_data["tunedeck_gui"]


def test_ensure_platform_lua_config_preserves_existing(tmp_path, monkeypatch):
    """Creates starter init.lua once with OS-appropriate anchor and preserves edits."""
    cfg = tmp_path / "tunedeck" / "init.lua"
    monkeypatch.setattr(setup_cmd.sys, "platform", "linux")
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)

    path, created = setup_cmd.ensure_platform_lua_config(cfg)
    assert created is True
    assert path == cfg
    text = cfg.read_text(encoding="utf-8")
    assert 'anchor = "auto"' in text

    cfg.write_text("-- custom user lua\n", encoding="utf-8")
    path2, created2 = setup_cmd.ensure_platform_lua_config(cfg)
    assert created2 is False
    assert path2.read_text(encoding="utf-8") == "-- custom user lua\n"


def test_setup_linux_writes_and_uninstalls_launchers(tmp_path, monkeypatch):
    """tunedeck setup installs XDG desktop entries and tray autostart without needing a repo."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(setup_cmd.shutil, "which", lambda name: None)
    monkeypatch.setattr("tunedeck_gui.sidebar_main.send_ipc_command", lambda cmd, sock=None: False)

    msgs = setup_cmd._setup_linux(startup=True, uninstall=False)
    assert any("applications" in m for m in msgs)
    assert (tmp_path / "share" / "applications" / "tunedeck.desktop").exists()
    assert (tmp_path / "share" / "applications" / "tunedeck-deck.desktop").exists()
    assert (tmp_path / "config" / "autostart" / "tunedeck-sidebar.desktop").exists()

    rm_msgs = setup_cmd._setup_linux(startup=False, uninstall=True)
    assert any("Removed" in m for m in rm_msgs)
    assert not (tmp_path / "share" / "applications" / "tunedeck.desktop").exists()
    assert not (tmp_path / "config" / "autostart" / "tunedeck-sidebar.desktop").exists()


def test_setup_windows_creates_shortcuts(tmp_path, monkeypatch):
    """Windows setup writes Start Menu, Desktop, and Startup shortcuts via COM helper."""
    monkeypatch.setattr(setup_cmd.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setattr(setup_cmd, "detect_install_method", lambda: ("pip", None))
    created_lnks = []

    monkeypatch.setattr(setup_cmd, "generate_windows_ico", lambda png, ico: False)
    monkeypatch.setattr(
        setup_cmd,
        "_create_windows_shortcut",
        lambda path, target, arguments, workdir, desc, icon=None: created_lnks.append((path.name, arguments)),
    )

    msgs = setup_cmd._setup_windows(startup=True, desktop=True, uninstall=False)
    assert len(msgs) == 3
    names = [n for n, _ in created_lnks]
    assert names.count("TuneDeck.lnk") == 2
    assert names.count("TuneDeck Quick Deck.lnk") == 3
    assert any("--daemon" in arg for _, arg in created_lnks)


def test_activate_sidebar_now_spawns_detached_daemon(tmp_path, monkeypatch):
    """When no daemon is running, activate_sidebar_now launches --daemon and shows it."""
    sock_path = tmp_path / "tunedeck-sidebar.port"
    calls = []
    send_attempts = {"n": 0}

    def fake_send(cmd, sp=None):
        send_attempts["n"] += 1
        return send_attempts["n"] >= 2

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))

    monkeypatch.setattr("tunedeck_gui.sidebar_main.get_ipc_socket_path", lambda: sock_path)
    monkeypatch.setattr("tunedeck_gui.sidebar_main.send_ipc_command", fake_send)
    monkeypatch.setattr(setup_cmd.subprocess, "Popen", fake_popen)

    ok = setup_cmd.activate_sidebar_now(simulate=True)
    assert ok is True
    assert len(calls) == 1
    assert "--daemon" in calls[0][0]
    assert "--sim" in calls[0][0]


def test_sidebar_cli_flags_include_setup_and_no_tray():
    args = parse_sidebar_args(["--setup", "--no-tray", "--sim"])
    assert args.setup is True
    assert args.no_tray is True
    assert args.sim is True


def test_setup_leaves_launchers_to_the_arch_package(tmp_path, monkeypatch):
    """Per-user copies from an older pip install would hide the packaged ones, so they go."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(setup_cmd.shutil, "which", lambda name: None)
    old = tmp_path / "share" / "applications" / "tunedeck.desktop"
    old.parent.mkdir(parents=True)
    old.write_text("old")
    monkeypatch.setattr(setup_cmd, "detect_install_method", lambda: ("pacman", None))
    setup_cmd._setup_linux(startup=True, uninstall=False)
    assert not old.exists()
    assert (tmp_path / "config" / "autostart" / "tunedeck-sidebar.desktop").exists()


def test_setup_leaves_shortcuts_to_the_windows_installer(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(setup_cmd, "detect_install_method", lambda: ("windows_installer", None))
    monkeypatch.setattr(setup_cmd, "_create_windows_shortcut", lambda *a: pytest.fail("installer owns shortcuts"))
    monkeypatch.setattr("tunedeck_gui.sidebar_main.send_ipc_command", lambda cmd, sock=None: False)
    menu = tmp_path / "Microsoft/Windows/Start Menu/Programs/TuneDeck"
    menu.mkdir(parents=True)
    setup_cmd._setup_windows(startup=True, desktop=True, uninstall=False)
    setup_cmd._setup_windows(startup=False, desktop=False, uninstall=True)
    assert menu.exists()


def test_windowless_command_uses_the_built_programs_when_frozen(tmp_path, monkeypatch):
    exe = tmp_path / "tunedeck-sidebar"
    exe.touch()
    monkeypatch.setattr(setup_cmd.sys, "executable", str(tmp_path / "tunedeck"))
    monkeypatch.setattr(setup_cmd.sys, "frozen", True, raising=False)
    monkeypatch.setattr(setup_cmd.sys, "platform", "linux")
    assert setup_cmd.windowless_command("tunedeck-sidebar", "x") == [str(exe)]
