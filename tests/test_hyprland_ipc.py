"""Hyprland IPC helper: keep a bottom-anchored deck's bottom edge fixed.

The window rule ``move = "72 (monitor_h-window_h-14)"`` is applied only at map
time, so a deck that grows while open must be shifted up by the same amount or
its new rows run off-screen.
"""

import subprocess
from types import SimpleNamespace

import pytest

from tunedeck_gui import hyprland


@pytest.fixture
def on_hyprland(monkeypatch):
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test")
    monkeypatch.setattr(hyprland.shutil, "which", lambda name: "/usr/bin/hyprctl")


def _recorder(monkeypatch, replies):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        out, rc = replies[len(calls) - 1]
        return SimpleNamespace(stdout=out, stderr="", returncode=rc)

    monkeypatch.setattr(hyprland.subprocess, "run", fake_run)
    return calls


def test_commands_newest_syntax_first_with_escaped_title():
    lua, classic = hyprland.build_move_commands(0, -40, "TuneDeck Sidebar")
    assert lua[:2] == ["hyprctl", "dispatch"]
    assert lua[2] == 'hl.dsp.window.move({ x = 0, y = -40, relative = true, window = "title:^(TuneDeck Sidebar)$" })'
    assert classic == ["hyprctl", "dispatch", "movewindowpixel", "0 -40,title:^(TuneDeck Sidebar)$"]


def test_regex_metacharacters_in_title_are_escaped():
    _, classic = hyprland.build_move_commands(0, 5, "Deck (v1.2)")
    assert classic[-1] == r"0 5,title:^(Deck \(v1\.2\))$"
    lua, _ = hyprland.build_move_commands(0, 5, 'Say "hi"')
    assert 'window = "title:^(Say \\"hi\\")$"' in lua[2]


def test_lua_syntax_accepted_stops_there(on_hyprland, monkeypatch):
    calls = _recorder(monkeypatch, [("ok", 0)])
    assert hyprland.move_window_relative(0, -40, "TuneDeck Sidebar", background=False) is True
    assert len(calls) == 1 and calls[0][2].startswith("hl.dsp.window.move")


@pytest.mark.parametrize("reply", [("error: 3 [string ...]: ')' expected", 0), ("", 1), ("Invalid dispatcher", 0)])
def test_falls_back_to_classic_dispatcher(on_hyprland, monkeypatch, reply):
    calls = _recorder(monkeypatch, [reply, ("ok", 0)])
    assert hyprland.move_window_relative(0, 40, "TuneDeck Sidebar", background=False) is True
    assert calls[1][2] == "movewindowpixel"


def test_both_syntaxes_rejected_reports_failure(on_hyprland, monkeypatch):
    _recorder(monkeypatch, [("error: x", 0), ("error: y", 0)])
    assert hyprland.move_window_relative(0, 40, "T", background=False) is False


def test_hyprctl_timeout_is_swallowed(on_hyprland, monkeypatch):
    def boom(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 2.0)

    monkeypatch.setattr(hyprland.subprocess, "run", boom)
    assert hyprland.move_window_relative(0, 40, "T", background=False) is False


def test_noop_outside_hyprland_or_without_delta(monkeypatch):
    calls = _recorder(monkeypatch, [])
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    assert hyprland.move_window_relative(0, 40, "T", background=False) is False
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "x")
    assert hyprland.move_window_relative(0, 0, "T", background=False) is False
    monkeypatch.setattr(hyprland.shutil, "which", lambda name: None)
    assert hyprland.move_window_relative(0, 40, "T", background=False) is False
    assert calls == []
