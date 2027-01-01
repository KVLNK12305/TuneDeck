"""
Sandboxed Lua Scripting Engine for TuneDeck.

Executes user Lua configurations (~/.config/tunedeck/init.lua) via LuaJIT or Lua
in an isolated subprocess with strict timeouts, sandboxed globals, persistent state,
rate-limiting, and hardware-safe action validation so scripts cannot damage or brick headsets.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from platformdirs import user_state_dir

from .dsp import calculate_preamp_headroom
from .protocol import EQPreset, NoiseMode, get_config_dir
from .system_audio import set_system_volume as os_set_system_volume

RUNNER_PATH = Path(__file__).resolve().parent / "lua_runtime" / "runner.lua"
DEFAULT_INIT_PATH = Path(__file__).resolve().parent / "lua_runtime" / "default_init.lua"

# Hardware command rate-limit (seconds) to prevent RFCOMM flooding
MIN_HARDWARE_CMD_INTERVAL = 0.25
LUA_EXEC_TIMEOUT_S = 1.5

NOISE_MODE_MAP = {
    "off": NoiseMode.OFF,
    "anc": NoiseMode.ANC,
    "ambient": NoiseMode.AMBIENT_AWARE,
    "ambient_aware": NoiseMode.AMBIENT_AWARE,
    "talkthru": NoiseMode.TALKTHRU,
}

EQ_PRESET_MAP = {
    "flat": EQPreset.FLAT,
    "jazz": EQPreset.JAZZ,
    "vocal": EQPreset.VOCAL,
    "bass": EQPreset.BASS,
    "bass boost": EQPreset.BASS,
    "club": EQPreset.CLUB,
    "chill": EQPreset.CHILL,
    "energetic": EQPreset.ENERGETIC,
}

ALLOWED_HYPR_DISPATCHES = {
    "notify",
    "togglespecialworkspace",
    "workspace",
    "focuswindow",
}


def _as_int(value: Any) -> Optional[int]:
    """int(value) for numbers and numeric strings from Lua JSON, else None.

    Lua scripts are user code: a bad value must skip that one action, not
    raise out of apply_actions and drop every action queued after it.
    """
    if isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _applescript_quote(text: str) -> str:
    """Quote text as an AppleScript string literal (backslash first, then quotes)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def find_lua_binary() -> Optional[str]:
    """Locate LuaJIT (preferred) or standard Lua interpreter."""
    for candidate in ("luajit", "lua", "lua5.4", "lua5.3", "lua5.1"):
        path = shutil.which(candidate)
        if path:
            return path
    return None


def get_user_lua_path() -> Path:
    """Return ~/.config/tunedeck/init.lua (respecting XDG_CONFIG_HOME)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else get_config_dir().parent
    return base / "tunedeck" / "init.lua"


def get_lua_state_path() -> Path:
    """Return per-OS persistent state path (~/.local/state/tunedeck or Windows LocalAppData)."""
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state) / "tunedeck" / "lua-state.json"
    if sys.platform.startswith(("win", "darwin")):
        return Path(user_state_dir("tunedeck", appauthor=False)) / "lua-state.json"
    return Path.home() / ".local" / "state" / "tunedeck" / "lua-state.json"


def ensure_default_lua_config(target_path: Optional[Path] = None) -> Path:
    """Copy the starter init.lua if the user does not have one yet.

    The starter file is desktop-neutral; Hyprland keeps its bottom-left tray layout.
    """
    dest = target_path or get_user_lua_path()
    if not dest.exists() and DEFAULT_INIT_PATH.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        text = DEFAULT_INIT_PATH.read_text(encoding="utf-8")
        if sys.platform.startswith("linux") and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            text = text.replace('anchor = "auto", ', 'anchor = "bottom-left", ', 1)
        dest.write_text(text, encoding="utf-8")
    return dest


@dataclass
class LuaSidebarConfig:
    anchor: str = "auto"
    side: str = "left"
    width: int = 350
    height: int = 340
    margin: int = 14
    margin_left: int = 72
    margin_bottom: int = 14
    opacity: float = 0.95
    auto_show: bool = False
    auto_hide: bool = True
    auto_hide_on_blur: bool = True
    caelestia_sync: bool = True
    hotkey: str = "Ctrl+Alt+J"
    hotkeys: dict[str, str] = field(default_factory=dict)


@dataclass
class LuaActionButton:
    id: str
    label: str
    subtitle: str = ""
    icon: str = ""
    description: str = ""
    kind: str = "button"  # "button", "toggle", "slider"
    default: Any = None
    min_val: int = 0
    max_val: int = 100
    unit: str = ""
    hidden: bool = False


@dataclass
class LuaCustomPreset:
    id: str
    name: str
    bands: list[int] = field(default_factory=lambda: [0] * 10)
    headroom_db: float = 0.0


@dataclass
class LuaConfigSnapshot:
    ok: bool = True
    error: Optional[str] = None
    lua_binary: Optional[str] = None
    script_path: str = ""
    sidebar: LuaSidebarConfig = field(default_factory=LuaSidebarConfig)
    theme: dict[str, str] = field(default_factory=dict)
    headsets: list[dict[str, str]] = field(default_factory=list)
    presets: list[LuaCustomPreset] = field(default_factory=list)
    actions: list[LuaActionButton] = field(default_factory=list)
    hooks: list[str] = field(default_factory=list)


HEADSET_STYLES = ("nord", "stem", "bean")


def _parse_headsets(raw: Any) -> list[dict[str, str]]:
    """How headsets are drawn on the desktop: keep the valid fields of each entry that has a `match`."""
    entries = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("match"), str) or not item["match"].strip():
            continue
        entry = {"match": item["match"].strip()}
        if item.get("style") in HEADSET_STYLES:
            entry["style"] = item["style"]
        if re.fullmatch(r"#[0-9a-fA-F]{6}", str(item.get("color"))):
            entry["color"] = item["color"]
        for part in ("left", "right", "case"):
            if isinstance(item.get(part), str) and item[part].strip():
                entry[part] = os.path.expanduser(item[part].strip())
        entries.append(entry)
    return entries


class LuaEngine:
    """Manages loading user Lua configs, persistent state, lifecycle hooks, and safe action dispatch."""

    def __init__(
        self,
        script_path: Optional[Path] = None,
        lua_binary: Optional[str] = None,
        timeout_s: float = LUA_EXEC_TIMEOUT_S,
        min_hw_interval_s: float = MIN_HARDWARE_CMD_INTERVAL,
        state_path: Optional[Path] = None,
    ):
        self.script_path = Path(script_path) if script_path else get_user_lua_path()
        self.state_path = Path(state_path) if state_path else (
            self.script_path.parent / "lua-state.json"
            if script_path is not None
            else get_lua_state_path()
        )
        self.lua_binary = lua_binary or find_lua_binary()
        self.timeout_s = timeout_s
        self.min_hw_interval_s = min_hw_interval_s
        self._last_hw_cmd_ts: float = 0.0
        self._state_lock = threading.RLock()
        self.snapshot = LuaConfigSnapshot(
            lua_binary=self.lua_binary,
            script_path=str(self.script_path),
        )

    # ── Persistent Lua & UI State ────────────────────────────────────────────

    def load_state(self) -> dict[str, Any]:
        """Read persistent Lua/UI state JSON cleanly."""
        with self._state_lock:
            if not self.state_path.exists():
                return {}
            try:
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}

    def save_state(self, state: dict[str, Any]) -> None:
        """Persist state dictionary atomically."""
        with self._state_lock:
            try:
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                # Write to temp file and atomically replace to prevent truncated JSON on concurrent hooks.
                tmp_path = self.state_path.with_name(
                    f".{self.state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                tmp_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
                os.replace(tmp_path, self.state_path)
            except OSError:
                pass

    def update_ui_override(
        self,
        *,
        action_order: Optional[list[str]] = None,
        action_id: Optional[str] = None,
        icon: Optional[str] = None,
        label: Optional[str] = None,
        subtitle: Optional[str] = None,
        hidden: Optional[bool] = None,
        reset: bool = False,
    ) -> None:
        """Save sidebar drag-order & icon/label/subtitle overrides cleanly without mangling init.lua."""
        with self._state_lock:
            state = self.load_state()
            if reset:
                state.pop("_ui", None)
                self.save_state(state)
                return

            ui = state.setdefault("_ui", {})
            if not isinstance(ui, dict):
                ui = {}
                state["_ui"] = ui

            if action_order is not None:
                ui["order"] = list(action_order)

            if action_id:
                actions_meta = ui.setdefault("actions", {})
                entry = actions_meta.setdefault(action_id, {})
                if icon is not None:
                    entry["icon"] = icon
                if label is not None:
                    entry["label"] = label
                if subtitle is not None:
                    entry["subtitle"] = subtitle
                if hidden is not None:
                    entry["hidden"] = bool(hidden)

            self.save_state(state)

    # ── Runner invocation ────────────────────────────────────────────────────

    def _run_runner(self, mode: str, event_json: Optional[str] = None) -> dict[str, Any]:
        if not self.lua_binary:
            return {"ok": False, "error": "No Lua/LuaJIT interpreter found in PATH."}
        if not self.script_path.exists():
            return {"ok": False, "error": f"Lua script not found: {self.script_path}"}
        if not RUNNER_PATH.exists():
            return {"ok": False, "error": f"Lua runner harness missing: {RUNNER_PATH}"}

        # Pass JSON via stdin (--stdin) and force UTF-8 stdout decoding so Windows
        # ANSI argv / cp1252 defaults do not produce mojibake (e.g. 'Â·').
        state_json = json.dumps(self.load_state(), ensure_ascii=False)
        cmd = [self.lua_binary, str(RUNNER_PATH), mode, str(self.script_path), "--stdin"]
        if mode == "inspect":
            stdin_payload = state_json
        else:
            stdin_payload = f"{event_json or '{}'}\n{state_json}"

        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                cmd,
                input=stdin_payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                creationflags=flags,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"Lua script timed out after {self.timeout_s}s (infinite loop protection)."}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to execute Lua: {exc}"}

        stdout = (res.stdout or "").strip()
        if not stdout:
            err_msg = (res.stderr or "").strip() or f"Lua exited with code {res.returncode}"
            return {"ok": False, "error": err_msg}

        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"Invalid JSON from Lua runner: {exc}"}

    def _builtin_fallback_snapshot(self) -> LuaConfigSnapshot:
        """Provide functional default deck controls when LuaJIT/Lua isn't installed yet."""
        return LuaConfigSnapshot(
            ok=True,
            lua_binary=None,
            script_path=str(self.script_path),
            sidebar=LuaSidebarConfig(anchor="auto"),
            presets=[
                LuaCustomPreset(
                    id="warm_tilt", name="Warm Tilt",
                    bands=[3, 2, 1, 0, 0, 0, 1, 2, 1, 0], headroom_db=-3.0,
                ),
                LuaCustomPreset(
                    id="late_night", name="Late Night",
                    bands=[-2, -1, 0, 1, 2, 2, 1, 0, -1, -2], headroom_db=-2.0,
                ),
                LuaCustomPreset(
                    id="deep_focus", name="Deep Focus",
                    bands=[1, 1, 0, 0, 2, 3, 2, 0, -1, -1], headroom_db=-3.0,
                ),
            ],
            actions=[
                LuaActionButton(
                    id="focus_anc", kind="toggle", icon="bolt", default=False,
                    label="Focus Mode", subtitle="ANC · 60%",
                    description="ANC active + comfortable 60% OS volume",
                ),
                LuaActionButton(
                    id="quick_chat", kind="button", icon="chat",
                    label="Quick Chat", subtitle="TalkThru · 25%",
                    description="Boost nearby voices (TalkThru) + 25% volume",
                ),
                LuaActionButton(
                    id="safe_cap", kind="slider", icon="shield",
                    min_val=20, max_val=85, default=65, unit="%",
                    label="Safe Volume Cap",
                    description="Upper limit for the OS volume; only lowers it when above",
                ),
            ],
            hooks=[],
        )

    def _apply_ui_overrides(self, actions: list[LuaActionButton]) -> list[LuaActionButton]:
        """Merge persisted drag-reorder and icon/label overrides onto actions."""
        ui_state = self.load_state().get("_ui") or {}
        ui_actions = ui_state.get("actions") if isinstance(ui_state, dict) else {}
        if not isinstance(ui_actions, dict):
            ui_actions = {}

        merged: list[LuaActionButton] = []
        for a in actions:
            ovr = ui_actions.get(a.id) or {}
            merged.append(
                LuaActionButton(
                    id=a.id,
                    label=str(ovr.get("label") or a.label),
                    subtitle=str(ovr["subtitle"] if "subtitle" in ovr else a.subtitle),
                    icon=str(ovr.get("icon") or a.icon),
                    description=a.description,
                    kind=a.kind,
                    default=a.default,
                    min_val=a.min_val,
                    max_val=a.max_val,
                    unit=a.unit,
                    hidden=bool(ovr.get("hidden", a.hidden)),
                )
            )
        saved_order = ui_state.get("order") if isinstance(ui_state, dict) else None
        if isinstance(saved_order, list) and saved_order:
            pos_map = {aid: i for i, aid in enumerate(saved_order)}
            merged.sort(key=lambda act: pos_map.get(act.id, len(saved_order) + 100))
        return merged

    def reload(self) -> LuaConfigSnapshot:
        """Load and validate user init.lua configuration + UI customization overrides."""
        if not self.lua_binary:
            snap = self._builtin_fallback_snapshot()
            snap.actions = self._apply_ui_overrides(snap.actions)
            self.snapshot = snap
            return self.snapshot

        if not self.script_path.exists():
            self.snapshot = LuaConfigSnapshot(
                ok=True,
                lua_binary=self.lua_binary,
                script_path=str(self.script_path),
            )
            return self.snapshot

        raw = self._run_runner("inspect")
        if not raw.get("ok"):
            self.snapshot = LuaConfigSnapshot(
                ok=False,
                error=raw.get("error", "Unknown Lua error"),
                lua_binary=self.lua_binary,
                script_path=str(self.script_path),
            )
            return self.snapshot

        sb_raw = raw.get("sidebar") or {}
        anchor = str(sb_raw.get("anchor", "auto")).lower()
        if anchor not in ("auto", "bottom-left", "bottom-right", "top-right", "left", "right"):
            anchor = "auto"
        side = str(sb_raw.get("side", "left" if "left" in anchor else "right")).lower()
        if side not in ("left", "right"):
            side = "left"
        raw_hotkey = sb_raw.get("hotkey", "Ctrl+Alt+J")
        hotkey = "" if raw_hotkey is False else str(raw_hotkey or "").strip()
        hotkeys_map: dict[str, str] = {}
        raw_hotkeys = sb_raw.get("hotkeys")
        if isinstance(raw_hotkeys, dict):
            for k, v in raw_hotkeys.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    hotkeys_map[k.strip()] = v.strip()
        sidebar = LuaSidebarConfig(
            anchor=anchor,
            side=side,
            width=max(280, min(520, int(sb_raw.get("width", 350)))),
            height=max(240, min(900, int(sb_raw.get("height", 340)))),
            margin=max(0, min(64, int(sb_raw.get("margin", 14)))),
            margin_left=max(0, min(200, int(sb_raw.get("margin_left", 72)))),
            margin_bottom=max(0, min(200, int(sb_raw.get("margin_bottom", 14)))),
            opacity=max(0.5, min(1.0, float(sb_raw.get("opacity", 0.95)))),
            auto_show=bool(sb_raw.get("auto_show", False)),
            auto_hide=bool(sb_raw.get("auto_hide", True)),
            auto_hide_on_blur=bool(sb_raw.get("auto_hide_on_blur", True)),
            caelestia_sync=bool(sb_raw.get("caelestia_sync", True)),
            hotkey=hotkey,
            hotkeys=hotkeys_map,
        )

        theme = {}
        raw_theme = raw.get("theme") or {}
        if isinstance(raw_theme, dict):
            for k, v in raw_theme.items():
                if isinstance(v, str):
                    theme[str(k)] = v

        headsets = _parse_headsets(raw.get("headsets"))

        presets: list[LuaCustomPreset] = []
        for idx, p in enumerate(raw.get("presets") or []):
            if not isinstance(p, dict):
                continue
            raw_bands = p.get("bands") or []
            if not isinstance(raw_bands, list) or not raw_bands:
                continue
            clamped = [max(-12, min(12, int(b))) for b in raw_bands]
            headroom = calculate_preamp_headroom(clamped)
            presets.append(
                LuaCustomPreset(
                    id=str(p.get("id") or f"preset_{idx}"),
                    name=str(p.get("name") or f"Preset {idx + 1}"),
                    bands=clamped,
                    headroom_db=headroom,
                )
            )

        actions: list[LuaActionButton] = []
        for idx, a in enumerate(raw.get("actions") or []):
            if not isinstance(a, dict):
                continue
            aid = str(a.get("id") or f"action_{idx}")
            kind = str(a.get("kind") or "button").lower()
            if kind not in ("button", "toggle", "slider"):
                kind = "button"
            actions.append(
                LuaActionButton(
                    id=aid,
                    label=str(a.get("label") or f"Action {idx + 1}"),
                    subtitle=str(a.get("subtitle") or ""),
                    icon=str(a.get("icon") or ""),
                    description=str(a.get("description") or ""),
                    kind=kind,
                    default=a.get("default"),
                    min_val=int(a.get("min", 0)),
                    max_val=int(a.get("max", 100)),
                    unit=str(a.get("unit") or ""),
                    hidden=bool(a.get("hidden", False)),
                )
            )
        actions = self._apply_ui_overrides(actions)

        hooks = [str(h) for h in (raw.get("hooks") or [])]

        self.snapshot = LuaConfigSnapshot(
            ok=True,
            lua_binary=self.lua_binary,
            script_path=str(self.script_path),
            sidebar=sidebar,
            theme=theme,
            headsets=headsets,
            presets=presets,
            actions=actions,
            hooks=hooks,
        )
        return self.snapshot

    def trigger_hook(
        self, hook_name: str, data: Optional[dict[str, Any]] = None
    ) -> tuple[list[dict[str, Any]], Optional[str]]:
        """Invoke a Lua lifecycle hook or custom action and return validated action dicts."""
        if not self.lua_binary:
            if hook_name == "on_action" and data:
                return self._builtin_fallback_action(data), None
            return [], None

        if not self.script_path.exists():
            return [], None

        if hook_name != "on_action" and hook_name not in self.snapshot.hooks:
            return [], None

        payload = json.dumps({"hook": hook_name, "data": data or {}})
        res = self._run_runner("hook", event_json=payload)

        # Persist any api.set_state updates cleanly under lock
        patch = res.get("state_patch")
        if isinstance(patch, dict) and patch:
            with self._state_lock:
                st = self.load_state()
                for k, v in patch.items():
                    if k != "_ui":
                        st[k] = v
                self.save_state(st)

        actions = res.get("actions") or []
        err = None if res.get("ok") else res.get("error")
        return [a for a in actions if isinstance(a, dict)], err

    @staticmethod
    def _builtin_fallback_action(data: dict[str, Any]) -> list[dict[str, Any]]:
        aid = str(data.get("action_id") or "")
        val = data.get("value")
        dev = data.get("device") or {}
        if aid == "focus_anc":
            if val:
                out = [{"type": "set_system_volume", "percent": 60}, {"type": "set_badge", "text": "FOCUS"}, {"type": "toast", "title": "Focus Mode", "body": "ANC · 60%"}]
                if dev.get("has_anc"):
                    out.insert(0, {"type": "set_noise_mode", "mode": "anc"})
                return out
            out = [{"type": "set_badge", "text": ""}, {"type": "toast", "title": "Focus Off", "body": "Ambient"}]
            if dev.get("has_ambient_aware"):
                out.insert(0, {"type": "set_noise_mode", "mode": "ambient"})
            return out
        if aid == "quick_chat":
            out = [{"type": "set_system_volume", "percent": 25}, {"type": "set_badge", "text": "CHAT"}, {"type": "toast", "title": "Quick Chat", "body": "TalkThru · 25%"}]
            if dev.get("has_talkthru"):
                out.insert(0, {"type": "set_noise_mode", "mode": "talkthru"})
            elif dev.get("has_ambient_aware"):
                out.insert(0, {"type": "set_noise_mode", "mode": "ambient"})
            return out
        if aid == "safe_cap" and val is not None:
            # Ceiling semantics: only lower the OS volume when it exceeds the cap.
            vol = dev.get("system_volume")
            if isinstance(vol, (int, float)) and not isinstance(vol, bool) and vol > int(val):
                return [{"type": "set_system_volume", "percent": int(val)}]
            return []
        return []

    def apply_actions(
        self,
        actions: list[dict[str, Any]],
        controller: Any,
        log_fn: Optional[Callable[[str], None]] = None,
        ui_callback: Optional[Callable[[str], None]] = None,
    ) -> list[str]:
        """Validate, rate-limit, and safely execute Lua-requested actions."""
        executed: list[str] = []

        def _log(msg: str):
            if log_fn:
                log_fn(msg)

        for act in actions:
            atype = str(act.get("type", "")).lower()

            if atype == "log":
                _log(f"[Lua] {act.get('message', '')}")
                executed.append("log")

            elif atype == "show_sidebar":
                if ui_callback:
                    ui_callback("show")
                executed.append("show_sidebar")

            elif atype == "hide_sidebar":
                if ui_callback:
                    ui_callback("hide")
                executed.append("hide_sidebar")

            elif atype == "set_badge":
                badge_txt = str(act.get("text", ""))[:32]
                if ui_callback:
                    ui_callback(f"badge:{badge_txt}")
                executed.append(f"set_badge:{badge_txt}")

            elif atype == "set_tray_accent":
                col = str(act.get("color", ""))[:16]
                if ui_callback:
                    ui_callback(f"tray_accent:{col}")
                executed.append(f"set_tray_accent:{col}")

            elif atype == "toast":
                title = str(act.get("title", ""))[:60]
                body = str(act.get("body", ""))[:120]
                if ui_callback:
                    ui_callback(f"toast:{title}|{body}")
                executed.append("toast")

            elif atype == "notify":
                title = str(act.get("title", "TuneDeck"))[:120]
                body = str(act.get("body", ""))[:250]
                sent_native = False
                if shutil.which("notify-send"):
                    try:
                        res = subprocess.run(["notify-send", "-a", "TuneDeck", title, body], timeout=2)
                        sent_native = res.returncode == 0
                    except Exception:
                        pass
                elif sys.platform == "darwin" and shutil.which("osascript"):
                    try:
                        script = (
                            f"display notification {_applescript_quote(body)} "
                            f"with title {_applescript_quote(title)}"
                        )
                        subprocess.run(["osascript", "-e", script], timeout=2)
                        sent_native = True
                    except Exception:
                        pass
                if not sent_native and ui_callback:
                    ui_callback(f"tray_notify:{title}|{body}")
                executed.append("notify")

            elif atype == "set_system_volume":
                raw_pct = _as_int(act.get("percent", 50))
                if raw_pct is None:
                    _log(f"Invalid system volume from Lua: {act.get('percent')!r}")
                    continue
                pct = max(0, min(100, raw_pct))
                if os_set_system_volume(pct):
                    _log(f"System volume -> {pct}%")
                executed.append(f"set_system_volume:{pct}")

            elif atype == "hypr_dispatch":
                raw_cmd = str(act.get("cmd", "")).strip()
                parts = raw_cmd.split(None, 1)
                if parts and parts[0] in ALLOWED_HYPR_DISPATCHES and shutil.which("hyprctl"):
                    try:
                        subprocess.run(["hyprctl", "dispatch", *parts], timeout=2)
                    except Exception:
                        pass
                    executed.append(f"hypr_dispatch:{parts[0]}")
                else:
                    _log(f"Blocked disallowed hypr_dispatch: {raw_cmd}")

            elif atype in ("set_noise_mode", "set_eq_preset", "set_eq_bands"):
                now = time.monotonic()
                if now - self._last_hw_cmd_ts < self.min_hw_interval_s:
                    _log(f"Rate-limited hardware action '{atype}' to protect headset")
                    continue
                self._last_hw_cmd_ts = now

                if atype == "set_noise_mode":
                    mode_key = str(act.get("mode", "")).lower().strip()
                    mode = NOISE_MODE_MAP.get(mode_key)
                    if mode is not None and controller is not None:
                        controller.set_noise_mode(mode)
                        executed.append(f"set_noise_mode:{mode_key}")
                    else:
                        _log(f"Invalid noise mode from Lua: {mode_key}")

                elif atype == "set_eq_preset":
                    preset_key = str(act.get("preset", "")).lower().strip()
                    preset = EQ_PRESET_MAP.get(preset_key)
                    if preset is not None and controller is not None:
                        controller.set_eq_preset(preset)
                        executed.append(f"set_eq_preset:{preset_key}")

                elif atype == "set_eq_bands":
                    raw_bands = act.get("bands") or []
                    if isinstance(raw_bands, list) and controller is not None:
                        expected = len(controller.state.profile.eq_band_frequencies)
                        gains = [_as_int(b) for b in raw_bands]
                        if None in gains:
                            _log(f"Invalid EQ band values from Lua: {raw_bands!r}")
                        elif len(gains) != expected:
                            _log(f"Lua EQ needs {expected} bands, got {len(gains)}")
                        else:
                            clamped = [max(-12, min(12, g)) for g in gains]
                            headroom = calculate_preamp_headroom(clamped)
                            _log(f"Lua EQ bands (headroom trim: {headroom:.1f} dB)")
                            controller.set_eq_bands(clamped)
                            executed.append("set_eq_bands")
            else:
                _log(f"Ignored unknown/unsafe Lua action: {atype}")

        return executed
