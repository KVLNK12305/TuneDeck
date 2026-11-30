"""
Sandboxed Lua Scripting Engine for TuneDeck.

Executes user Lua configurations (~/.config/tunedeck/init.lua) via LuaJIT or Lua
in an isolated subprocess with strict timeouts, sandboxed globals, persistent state,
rate-limiting, and hardware-safe action validation so scripts cannot damage or brick headsets.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .dsp import calculate_preamp_headroom
from .protocol import EQPreset, NoiseMode, get_config_dir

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
}

ALLOWED_HYPR_DISPATCHES = {
    "notify",
    "togglespecialworkspace",
    "workspace",
    "focuswindow",
}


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
    """Return ~/.local/state/tunedeck/lua-state.json (respecting XDG_STATE_HOME)."""
    xdg_state = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state) if xdg_state else (Path.home() / ".local" / "state")
    return base / "tunedeck" / "lua-state.json"


def ensure_default_lua_config(target_path: Optional[Path] = None) -> Path:
    """Copy the starter init.lua if the user does not have one yet."""
    dest = target_path or get_user_lua_path()
    if not dest.exists() and DEFAULT_INIT_PATH.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(DEFAULT_INIT_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    return dest


@dataclass
class LuaSidebarConfig:
    anchor: str = "bottom-left"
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
    presets: list[LuaCustomPreset] = field(default_factory=list)
    actions: list[LuaActionButton] = field(default_factory=list)
    hooks: list[str] = field(default_factory=list)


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
        self.snapshot = LuaConfigSnapshot(
            lua_binary=self.lua_binary,
            script_path=str(self.script_path),
        )

    # ── Persistent Lua & UI State ────────────────────────────────────────────

    def load_state(self) -> dict[str, Any]:
        """Read persistent Lua/UI state JSON cleanly."""
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_state(self, state: dict[str, Any]) -> None:
        """Persist state dictionary safely."""
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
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

        state_json = json.dumps(self.load_state())
        cmd = [self.lua_binary, str(RUNNER_PATH), mode, str(self.script_path)]
        if mode == "inspect":
            cmd.append(state_json)
        else:
            cmd.append(event_json or "{}")
            cmd.append(state_json)

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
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

    def reload(self) -> LuaConfigSnapshot:
        """Load and validate user init.lua configuration + UI customization overrides."""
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
        anchor = str(sb_raw.get("anchor", "bottom-left")).lower()
        if anchor not in ("bottom-left", "bottom-right", "left", "right"):
            anchor = "bottom-left"
        side = str(sb_raw.get("side", "left" if "left" in anchor else "right")).lower()
        if side not in ("left", "right"):
            side = "left"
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
        )

        theme = {}
        raw_theme = raw.get("theme") or {}
        if isinstance(raw_theme, dict):
            for k, v in raw_theme.items():
                if isinstance(v, str):
                    theme[str(k)] = v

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

        # Merge UI overrides (drag order, icon picker overrides, hidden flags)
        ui_state = self.load_state().get("_ui") or {}
        ui_actions = ui_state.get("actions") if isinstance(ui_state, dict) else {}
        if not isinstance(ui_actions, dict):
            ui_actions = {}

        actions: list[LuaActionButton] = []
        for idx, a in enumerate(raw.get("actions") or []):
            if not isinstance(a, dict):
                continue
            aid = str(a.get("id") or f"action_{idx}")
            kind = str(a.get("kind") or "button").lower()
            if kind not in ("button", "toggle", "slider"):
                kind = "button"
            ovr = ui_actions.get(aid) or {}
            actions.append(
                LuaActionButton(
                    id=aid,
                    label=str(ovr.get("label") or a.get("label") or f"Action {idx + 1}"),
                    subtitle=str(ovr["subtitle"] if "subtitle" in ovr else (a.get("subtitle") or "")),
                    icon=str(ovr.get("icon") or a.get("icon") or ""),
                    description=str(a.get("description") or ""),
                    kind=kind,
                    default=a.get("default"),
                    min_val=int(a.get("min", 0)),
                    max_val=int(a.get("max", 100)),
                    unit=str(a.get("unit") or ""),
                    hidden=bool(ovr.get("hidden", a.get("hidden", False))),
                )
            )

        # Apply saved drag-reorder sequence
        saved_order = ui_state.get("order") if isinstance(ui_state, dict) else None
        if isinstance(saved_order, list) and saved_order:
            pos_map = {aid: i for i, aid in enumerate(saved_order)}
            actions.sort(key=lambda act: pos_map.get(act.id, len(saved_order) + 100))

        hooks = [str(h) for h in (raw.get("hooks") or [])]

        self.snapshot = LuaConfigSnapshot(
            ok=True,
            lua_binary=self.lua_binary,
            script_path=str(self.script_path),
            sidebar=sidebar,
            theme=theme,
            presets=presets,
            actions=actions,
            hooks=hooks,
        )
        return self.snapshot

    def trigger_hook(
        self, hook_name: str, data: Optional[dict[str, Any]] = None
    ) -> tuple[list[dict[str, Any]], Optional[str]]:
        """Invoke a Lua lifecycle hook or custom action and return validated action dicts."""
        if not self.script_path.exists() or not self.lua_binary:
            return [], None

        if hook_name != "on_action" and hook_name not in self.snapshot.hooks:
            return [], None

        payload = json.dumps({"hook": hook_name, "data": data or {}})
        res = self._run_runner("hook", event_json=payload)

        # Persist any api.set_state updates cleanly
        patch = res.get("state_patch")
        if isinstance(patch, dict) and patch:
            st = self.load_state()
            for k, v in patch.items():
                if k != "_ui":
                    st[k] = v
            self.save_state(st)

        actions = res.get("actions") or []
        err = None if res.get("ok") else res.get("error")
        return [a for a in actions if isinstance(a, dict)], err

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
                if shutil.which("notify-send"):
                    try:
                        subprocess.run(["notify-send", "-a", "TuneDeck", title, body], timeout=2)
                    except Exception:
                        pass
                executed.append("notify")

            elif atype == "set_system_volume":
                pct = max(0, min(100, int(act.get("percent", 50))))
                if shutil.which("wpctl"):
                    try:
                        subprocess.run(
                            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct}%"],
                            timeout=2,
                        )
                        _log(f"PipeWire volume -> {pct}%")
                    except Exception:
                        pass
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
                        if len(raw_bands) == expected:
                            clamped = [max(-12, min(12, int(b))) for b in raw_bands]
                            headroom = calculate_preamp_headroom(clamped)
                            _log(f"Lua EQ bands (headroom trim: {headroom:.1f} dB)")
                            controller.set_eq_bands(clamped)
                            executed.append("set_eq_bands")
            else:
                _log(f"Ignored unknown/unsafe Lua action: {atype}")

        return executed
