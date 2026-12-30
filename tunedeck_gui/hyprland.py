"""Small Hyprland IPC helpers for the Quick Deck.

Hyprland window rules such as ``move = "72 (monitor_h-window_h-14)"`` only
run when a window is mapped. When the deck grows while it is open (reload,
customize bar, a toast) its top edge stays put and the new rows run off the
bottom of the screen. These helpers nudge the window by the height delta so a
bottom-anchored deck keeps its bottom edge where the rule placed it.

Hyprland >= 0.57 with a Lua config evaluates ``hyprctl dispatch`` arguments
as Lua (``hl.dsp.window.move{...}``); older releases take the classic
``movewindowpixel`` dispatcher. Both are tried, newest first.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading


def _title_selector(title: str) -> str:
    # Hyprland selectors are regexes; escape so titles with dots/parens match literally.
    escaped = "".join("\\" + ch if ch in r".^$*+?()[]{}|\\" else ch for ch in title)
    return f"title:^({escaped})$"


def build_move_commands(dx: int, dy: int, title: str) -> list[list[str]]:
    """Return the hyprctl invocations (newest syntax first) for a relative move."""
    sel = _title_selector(title)
    lua_sel = sel.replace("\\", "\\\\").replace('"', '\\"')
    return [
        ["hyprctl", "dispatch",
         f'hl.dsp.window.move({{ x = {int(dx)}, y = {int(dy)}, relative = true, window = "{lua_sel}" }})'],
        ["hyprctl", "dispatch", "movewindowpixel", f"{int(dx)} {int(dy)},{sel}"],
    ]


def _run_first_ok(commands: list[list[str]]) -> bool:
    for cmd in commands:
        try:
            res = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            return False
        out = (res.stdout + res.stderr).strip().lower()
        if res.returncode == 0 and not out.startswith("error") and "invalid dispatcher" not in out:
            return True
    return False


def move_window_relative(dx: int, dy: int, title: str, *, background: bool = True) -> bool:
    """Move the window titled ``title`` by (dx, dy) pixels via hyprctl.

    Returns False immediately when not running under Hyprland, hyprctl is
    missing, or there is nothing to move. With ``background`` (default) the
    IPC call runs on a daemon thread so the UI never blocks on the compositor.
    """
    if (dx == 0 and dy == 0) or not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return False
    if shutil.which("hyprctl") is None:
        return False
    commands = build_move_commands(dx, dy, title)
    if background:
        threading.Thread(target=_run_first_ok, args=(commands,), daemon=True).start()
        return True
    return _run_first_ok(commands)
