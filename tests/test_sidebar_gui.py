"""
Headless tests for theme resolution (Caelestia, pywal, presets), the painted
icon set, GUI entry-point arguments, audio backends, display-platform
selection and daemon start-up. The QML windows themselves are covered in
test_qml_gui.py.
"""

import json
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtWidgets import QApplication

from tunedeck_gui.__main__ import parse_args as parse_gui_args
from tunedeck_gui.app import create_application
from tunedeck_gui.caelestia_theme import build_sidebar_stylesheet, resolve_sidebar_palette
from tunedeck_gui.icons import get_qicon, render_icon_pixmap, render_mini_eq_pixmap


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = create_application()
    return app


def test_caelestia_palette_resolution(tmp_path):
    """Caelestia scheme.json colors are parsed and overridden cleanly by Lua theme config."""
    scheme_file = tmp_path / "scheme.json"
    scheme_file.write_text(
        json.dumps(
            {
                "name": "catppuccin",
                "flavour": "macchiato",
                "colours": {
                    "base": "131317",
                    "surfaceContainer": "1f1f23",
                    "primary": "bac3ff",
                    "text": "e4e1e7",
                },
            }
        ),
        encoding="utf-8",
    )

    pal = resolve_sidebar_palette(
        caelestia_sync=True,
        lua_overrides={"accent": "#FF6600"},
        scheme_path=scheme_file,
    )
    assert pal.source == "caelestia+lua"
    assert pal.background == "#131317"
    assert pal.surface == "#1f1f23"
    assert pal.accent == "#FF6600"
    assert pal.text_primary == "#e4e1e7"

    qss = build_sidebar_stylesheet(pal, opacity=0.9)
    assert "#sidebarRoot" in qss
    assert "#FF6600" in qss


def test_caelestia_palette_fallback_when_missing(tmp_path):
    """Missing scheme.json falls back cleanly to TuneDeck default palette."""
    pal = resolve_sidebar_palette(
        caelestia_sync=True,
        scheme_path=tmp_path / "does_not_exist.json",
    )
    assert pal.source == "tunedeck-default"
    assert pal.accent == "#FF6600"


def test_vector_icon_engine_and_mini_eq_curve(qapp):
    """Crisp QPainter vector icons and mini EQ curve thumbnails render cleanly."""
    for key in ("anc", "ambient", "talkthru", "off", "bolt", "chat", "sliders", "health", "battery", "arrow_right", "arrow_left"):
        pm = render_icon_pixmap(key, size=24, color_hex="#BAC3FF")
        assert pm.isNull() is False
        assert get_qicon(key).isNull() is False

    eq_pm = render_mini_eq_pixmap([3, 2, 1, 0, -1, 0, 2, 3, 2, 1])
    assert eq_pm.isNull() is False


def test_gui_tab_cli_flag():
    """tunedeck-gui --tab accepts sound, eq, and health deep links."""
    args = parse_gui_args(["--sim", "--tab", "health"])
    assert args.sim is True
    assert args.tab == "health"


def test_pywal_theme_resolution(isolated_env, tmp_path, monkeypatch):
    """Pywal colors.json resolves to a palette (TCP .port IPC: test_qml_gui.py)."""
    cache_home = tmp_path / "cache"
    wal_dir = cache_home / "wal"
    wal_dir.mkdir(parents=True)
    (wal_dir / "colors.json").write_text(
        json.dumps(
            {
                "special": {"background": "#101218", "foreground": "#eceff4"},
                "colors": {"color1": "#bf616a", "color4": "#88c0d0"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "empty_state"))
    pal = resolve_sidebar_palette(caelestia_sync=True)
    assert pal.source == "pywal"
    assert pal.accent == "#88c0d0"
    assert pal.accent_text == "#131317"


def test_cross_platform_system_audio_backends(monkeypatch):
    """System audio helper supports wpctl, pactl (PulseAudio/Ubuntu/Fedora), and amixer gracefully."""
    import jblpc.system_audio as sa
    from types import SimpleNamespace

    monkeypatch.setattr(sa.sys, "platform", "linux")
    monkeypatch.setattr(sa.shutil, "which", lambda name: "/usr/bin/pactl" if name == "pactl" else None)

    calls = []
    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if "get-sink-volume" in cmd:
            return SimpleNamespace(returncode=0, stdout="Volume: front-left: 49152 /  75% / -7.50 dB")
        if "get-sink-mute" in cmd:
            return SimpleNamespace(returncode=0, stdout="Mute: yes")
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(sa.subprocess, "run", fake_run)
    vol, muted = sa.get_system_volume()
    assert vol == 75
    assert muted is True
    assert sa.set_system_volume(55) is True
    assert ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "55%"] in calls


def test_builtin_themes_unified_with_web():
    """Built-in desktop presets match web themes with deliberate orange/lavender pairing."""
    from tunedeck_gui.caelestia_theme import BUILTIN_THEMES

    assert set(BUILTIN_THEMES) == {"onyx", "caelestia", "catppuccin", "nord", "amber"}

    onyx = resolve_sidebar_palette(caelestia_sync=False, lua_overrides={"preset": "onyx"})
    assert onyx.accent == "#FF6600"
    assert onyx.secondary == "#B8C1FF"

    mocha = resolve_sidebar_palette(caelestia_sync=True, lua_overrides={"preset": "catppuccin"})
    assert mocha.scheme_name == "Catppuccin Mocha"
    assert mocha.accent == "#CBA6F7"

    nord = resolve_sidebar_palette(preset_override="nord")
    assert nord.scheme_name == "Nordic Studio"
    assert nord.accent == "#88C0D0"


def test_run_gui_delegates_to_running_sidebar_ipc(monkeypatch):
    """tunedeck-gui delegates to a running Quick Deck daemon over IPC so both share RFCOMM/state."""
    import tunedeck_gui.app as app_mod
    import tunedeck_gui.sidebar_main as sm

    sent = []
    monkeypatch.setattr(sm, "send_ipc_command", lambda cmd, sock=None: sent.append(cmd) or True)

    def fail_bridge(*_a, **_kw):
        raise AssertionError("GuiControllerBridge should not be spawned when delegating via IPC")

    monkeypatch.setattr(app_mod, "GuiControllerBridge", fail_bridge)
    assert app_mod.run_gui(simulate=False, initial_tab="eq") == 0
    assert sent == ["studio:eq"]


def test_linux_display_platform_selection(monkeypatch):
    """Hyprland prefers native Wayland; other Linux desktops prefer X11/XWayland when xcb-cursor exists."""
    import ctypes.util
    import tunedeck_gui.app as app_mod

    monkeypatch.setattr(app_mod.sys, "platform", "linux")

    # 1. Hyprland Wayland -> native wayland
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(ctypes.util, "find_library", lambda _name: "libxcb-cursor.so.0")
    assert app_mod.check_linux_display_libs(prefer_wayland=True) is None
    assert app_mod.os.environ["QT_QPA_PLATFORM"] == "wayland"

    # 2. Non-Hyprland Linux with DISPLAY + xcb-cursor -> keep xcb (QT_QPA_PLATFORM unset)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    assert app_mod.check_linux_display_libs(prefer_wayland=False) is None
    assert "QT_QPA_PLATFORM" not in app_mod.os.environ

    # 3. Non-Hyprland pure Wayland (no xcb-cursor) -> fallback to wayland
    monkeypatch.setattr(ctypes.util, "find_library", lambda _name: None)
    assert app_mod.check_linux_display_libs(prefer_wayland=False) is None
    assert app_mod.os.environ["QT_QPA_PLATFORM"] == "wayland"


# ── Duplicate daemon launches (systemd restart loop regression) ─────────────
#
# A second `tunedeck-sidebar --daemon` used to send "reclaim", which reloads
# init.lua and rebuilds every tile; the shipped unit's Restart=always relaunched
# that duplicate every 2 s, so a running deck was rebuilt mid-interaction.


def test_duplicate_daemon_sends_cheap_reconnect_and_exits_zero(monkeypatch):
    import tunedeck_gui.sidebar_main as sm

    sent = []
    monkeypatch.setattr(sm, "send_ipc_command", lambda cmd, sock=None: sent.append(cmd) or True)
    monkeypatch.setattr(sm, "create_application", lambda: pytest.fail("duplicate daemon must not start a GUI"))
    assert sm.main(["--daemon"]) == 0  # 0 => Restart=on-failure does not relaunch
    assert sent == ["reconnect"]

