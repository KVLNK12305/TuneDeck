"""
QML-facing view model shared by the Studio and Quick Deck windows.

Both windows bind to one DeckBackend, so a change made in either (noise mode,
EQ, theme, Lua tile edits) shows up in the other without any widget-to-widget
wiring. That shared state is what the old widget GUI lacked: each window
built its own copies of the same controls and synced them by hand.

Threading: GuiControllerBridge runs every controller call on one worker
thread and reports through Qt signals. Those signals are delivered to this
object on the GUI thread (queued connection), where it snapshots the
controller state into plain Python values for QML. QML never touches the
controller directly.

Everything here is plain properties and slots so it can be unit tested
without loading any QML.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot

from jblpc.controller import (
    HeadsetState,
    eq_presets,
    experimental_commands_enabled,
    supported_noise_modes,
)
from jblpc.dsp import calculate_preamp_headroom
from jblpc.lua_engine import LuaConfigSnapshot, LuaEngine, ensure_default_lua_config
from jblpc.host_eq import unavailable_reason
from jblpc.models import SUPPORTED_MODELS, BatteryScheme, DeviceProfile, ProtocolFamily
from jblpc.protocol import EQ_PRESET_NAMES, MODE_NAMES, NoiseMode, edit_config
from jblpc.system_audio import (
    find_audio_mixer_cmd,
    get_system_volume,
    open_path_with_default_app,
    set_system_volume,
    toggle_system_mute,
)

from .bridge import GuiControllerBridge
from .caelestia_theme import BUILTIN_THEMES, SidebarPalette, resolve_sidebar_palette
from .device_art import get_device_image_path, headset_art
from .icons import ICON_CATALOG, resolve_icon_key

# QML refers to noise modes by these keys; they are also what Lua hooks receive.
NOISE_KEYS: dict[NoiseMode, str] = {
    NoiseMode.ANC: "anc",
    NoiseMode.AMBIENT_AWARE: "ambient",
    NoiseMode.TALKTHRU: "talkthru",
    NoiseMode.OFF: "off",
}


def mode_label(mode: NoiseMode, profile: DeviceProfile) -> str:
    """JBL calls it "Ambient Aware"; everyone else says transparency."""
    if mode is NoiseMode.AMBIENT_AWARE and profile.protocol_family is ProtocolFamily.OS_ONLY:
        return "Transparency"
    return MODE_NAMES[mode]


NOISE_BY_KEY = {v: k for k, v in NOISE_KEYS.items()}
NOISE_DESCRIPTIONS = {
    NoiseMode.ANC: "Blocks ambient noise",
    NoiseMode.AMBIENT_AWARE: "Lets surrounding sound in",
    NoiseMode.TALKTHRU: "Lowers music for conversation",
    NoiseMode.OFF: "No noise processing",
}

TOAST_DURATION_MS = 2800
MAX_TOASTS = 3
MAX_LOG_LINES = 200


def _palette_dict(pal: SidebarPalette) -> dict[str, str]:
    """Camel-cased palette for QML (`backend.palette.surfaceAlt`)."""
    return {
        "background": pal.background,
        "surface": pal.surface,
        "surfaceAlt": pal.surface_alt,
        "hover": pal.hover,
        "border": pal.border,
        "accent": pal.accent,
        "accentText": pal.accent_text,
        "secondary": pal.secondary,
        "textPrimary": pal.text_primary,
        "textSecondary": pal.text_secondary,
        "textMuted": pal.text_muted,
        "success": pal.success,
        "warning": pal.warning,
        "error": pal.error,
    }


class _BridgeHardwareProxy:
    """Lets Lua hardware actions go through the bridge's serialized worker."""

    def __init__(self, bridge: GuiControllerBridge):
        self._bridge = bridge

    @property
    def state(self) -> HeadsetState:
        return self._bridge.current_state

    def set_noise_mode(self, mode: NoiseMode) -> None:
        self._bridge.set_noise_mode(mode)

    def set_eq_preset(self, preset) -> None:
        self._bridge.set_eq_preset(preset)

    def set_eq_bands(self, bands: list[int]) -> None:
        self._bridge.set_all_eq_bands(bands)


class DeckBackend(QObject):
    """View model for both TuneDeck windows."""

    # Change notifications, grouped by what QML re-reads.
    stateChanged = Signal()
    luaChanged = Signal()
    themeChanged = Signal()
    volumeChanged = Signal()
    healthChanged = Signal()
    toastsChanged = Signal()
    logChanged = Signal()
    uiChanged = Signal()

    # Window-level requests the host (qml_app.TuneDeckUi) acts on.
    studioRequested = Signal(str)
    deckToggleRequested = Signal()
    deckShowRequested = Signal()
    deckHideRequested = Signal()
    quitRequested = Signal()
    trayNotifyRequested = Signal(str, str)
    trayAccentChanged = Signal()
    updateOffered = Signal(str, str)  # message, button label ("" when TuneDeck cannot act on it)

    # Cross-thread delivery of background results onto the GUI thread.
    _volumeRead = Signal(object, bool)
    _luaHookDone = Signal(str, object, object)
    _luaUiCommand = Signal(str)
    _updateChecked = Signal(object)
    _updateApplied = Signal(object)

    def __init__(
        self,
        bridge: GuiControllerBridge,
        lua_engine: Optional[LuaEngine] = None,
        daemon_mode: bool = False,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.bridge = bridge
        self.daemon_mode = daemon_mode
        if lua_engine is None:
            ensure_default_lua_config()
            lua_engine = LuaEngine()
        self.lua = lua_engine
        self.snapshot: LuaConfigSnapshot = self.lua.reload()

        self._theme_preset: Optional[str] = None
        self._palette = self._resolve_palette()
        self._tray_accent: Optional[str] = None
        self._badge = ""
        self._customize = False
        self._active_preset_id: Optional[str] = None
        self._action_states: dict[str, Any] = {}
        self._toasts: list[dict] = []
        self._toast_ids = itertools.count(1)
        self._log: list[str] = []
        self._volume: Optional[int] = None
        self._muted = False
        self._connection_message = "Starting…"
        self._health: dict = {"available": False}
        self._health_points: list[dict] = []
        self._was_connected = False
        self._last_battery = -1
        self._closing = False
        self._pending_update = None
        self._published = ""
        self._dev: dict = {}

        self._hw_proxy = _BridgeHardwareProxy(bridge)
        self._lua_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-lua")
        self._audio_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-audio")
        # Volume drags fire many values; only the newest pending one is written.
        self._vol_lock = threading.Lock()
        self._pending_volume: Optional[int] = None
        self._vol_writer_busy = False

        sig = bridge.signals
        sig.state_updated.connect(self._on_state)
        sig.connection_changed.connect(self._on_connection)
        sig.error_occurred.connect(self._on_error)
        sig.health_updated.connect(self._on_health)
        sig.power_off_completed.connect(lambda: self.toast("Power off", "Device powered off"))
        self._volumeRead.connect(self._apply_volume)
        self._luaHookDone.connect(self._on_lua_hook_done)
        self._luaUiCommand.connect(self.handleLuaUiCommand)
        self._updateChecked.connect(self._on_update_checked)
        self._updateApplied.connect(self._on_update_applied)

        self._refresh_device(bridge.current_state)
        self.syncVolume()

    # ── Device snapshot ─────────────────────────────────────────────────────

    def _refresh_device(self, state: HeadsetState) -> None:
        p = state.profile
        modes = supported_noise_modes(p)
        n_bands = p.eq_type.band_count
        chips = [mode_label(m, p) for m in modes if m is not NoiseMode.OFF]
        if n_bands:
            chips.append(f"{n_bands}-Band EQ")
        if p.has_spatial_audio:
            chips.append("Spatial")
        if p.battery_scheme is BatteryScheme.TWS_TRIO:
            chips.append("L/R/Case")
        self._dev = {
            "connected": bool(state.connected),
            "deviceName": state.device_name,
            "modelId": p.model_id,
            "displayName": p.display_name,
            "category": p.category.value,
            "protocol": p.protocol_family.value,
            "supportLabel": p.support_label,
            "hardwareSupported": p.is_hardware_supported,
            "battery": int(state.battery_level),
            "batteryLeft": int(state.battery_left),
            "batteryRight": int(state.battery_right),
            "batteryCase": int(state.battery_case),
            "showsTrio": bool(state.shows_tws_trio),
            "noiseMode": NOISE_KEYS.get(state.noise_mode, "off"),
            "noiseModes": [
                {
                    "key": NOISE_KEYS[m],
                    "label": mode_label(m, p),
                    "icon": NOISE_KEYS[m],
                    "description": NOISE_DESCRIPTIONS[m],
                    "shortcut": str(i + 1),
                }
                for i, m in enumerate(
                    [m for m in (NoiseMode.ANC, NoiseMode.AMBIENT_AWARE, NoiseMode.TALKTHRU, NoiseMode.OFF) if m in modes]
                )
            ],
            "supportsEq": p.supports_eq,
            "eqBands": [int(b) for b in state.eq_bands],
            "eqLabels": list(p.eq_band_frequencies),
            "eqPreset": state.eq_preset_name,
            "headroomDb": float(calculate_preamp_headroom(state.eq_bands)),
            "canPowerOff": p.has_power_off_command,
            "protocolWarning": state.protocol_warning or "",
            "protocolVerified": bool(state.protocol_verified),
            "chips": chips,
            "image": QUrl.fromLocalFile(str(get_device_image_path(p))).toString(),
            "builtinPresets": [
                {
                    "name": EQ_PRESET_NAMES[pre],
                    "bands": curve,
                    "headroom": float(calculate_preamp_headroom(curve)),
                }
                for pre, curve in eq_presets(p).items()
            ],
        }

    # QML reads these through backend.<name>; all change together on stateChanged.
    # (A class-body helper cannot see stateChanged, so it is passed in.)
    def _dp(type_, key, notify):  # noqa: N805 - class-body helper, not a method
        return Property(type_, lambda self: self._dev[key], notify=notify)

    connected = _dp(bool, "connected", stateChanged)
    deviceName = _dp(str, "deviceName", stateChanged)
    modelId = _dp(str, "modelId", stateChanged)
    displayName = _dp(str, "displayName", stateChanged)
    category = _dp(str, "category", stateChanged)
    protocol = _dp(str, "protocol", stateChanged)
    supportLabel = _dp(str, "supportLabel", stateChanged)
    hardwareSupported = _dp(bool, "hardwareSupported", stateChanged)
    battery = _dp(int, "battery", stateChanged)
    batteryLeft = _dp(int, "batteryLeft", stateChanged)
    batteryRight = _dp(int, "batteryRight", stateChanged)
    batteryCase = _dp(int, "batteryCase", stateChanged)
    showsTrio = _dp(bool, "showsTrio", stateChanged)
    noiseMode = _dp(str, "noiseMode", stateChanged)
    noiseModes = _dp("QVariantList", "noiseModes", stateChanged)
    supportsEq = _dp(bool, "supportsEq", stateChanged)
    eqBands = _dp("QVariantList", "eqBands", stateChanged)
    eqLabels = _dp("QVariantList", "eqLabels", stateChanged)
    eqPreset = _dp(str, "eqPreset", stateChanged)
    headroomDb = _dp(float, "headroomDb", stateChanged)
    canPowerOff = _dp(bool, "canPowerOff", stateChanged)
    protocolWarning = _dp(str, "protocolWarning", stateChanged)
    protocolVerified = _dp(bool, "protocolVerified", stateChanged)
    chips = _dp("QVariantList", "chips", stateChanged)
    deviceImage = _dp(str, "image", stateChanged)
    builtinPresets = _dp("QVariantList", "builtinPresets", stateChanged)
    del _dp

    simulate = Property(bool, lambda self: bool(self.bridge.simulate), notify=stateChanged)
    eqOnDevice = Property(bool, lambda self: self.bridge.controller.eq_on_device, notify=stateChanged)
    # Why the EQ can't be heard on this system; empty when it can (or in the simulator).
    eqNote = Property(str, lambda self: "" if self.bridge.simulate or self.eqOnDevice else unavailable_reason() or "", notify=stateChanged)
    connectionMessage = Property(str, lambda self: self._connection_message, notify=stateChanged)
    experimental = Property(bool, lambda self: experimental_commands_enabled(), constant=True)

    @Property("QVariantList", constant=True)
    def models(self):
        return [
            {"id": m.model_id, "name": m.display_name, "category": m.category.value, "support": m.support_label}
            for m in SUPPORTED_MODELS
        ]

    # ── Lua / deck ──────────────────────────────────────────────────────────

    def _action_dict(self, a) -> dict:
        default = a.default
        if a.kind == "slider":
            value = self._action_states.get(a.id, default if default is not None else a.min_val)
            checked = False
        else:
            value = None
            checked = bool(self._action_states.get(a.id, bool(default)))
        return {
            "id": a.id,
            "label": a.label,
            "subtitle": a.subtitle,
            "icon": resolve_icon_key(a.icon, a.id, a.label),
            "description": a.description or a.label,
            "kind": a.kind,
            "checked": checked,
            "value": value if value is not None else 0,
            "min": a.min_val,
            "max": a.max_val,
            "unit": a.unit,
            "hidden": bool(a.hidden),
        }

    @Property("QVariantList", notify=luaChanged)
    def actions(self):
        return [
            self._action_dict(a)
            for a in self.snapshot.actions
            if self._customize or not a.hidden
        ]

    @Property("QVariantList", notify=luaChanged)
    def presets(self):
        return [
            {"id": p.id, "name": p.name, "bands": list(p.bands), "headroom": float(p.headroom_db)}
            for p in self.snapshot.presets
        ]

    luaOk = Property(bool, lambda self: bool(self.snapshot.ok), notify=luaChanged)
    luaError = Property(str, lambda self: self.snapshot.error or "", notify=luaChanged)
    activePresetId = Property(str, lambda self: self._active_preset_id or "", notify=luaChanged)
    badge = Property(str, lambda self: self._badge, notify=uiChanged)
    customizeMode = Property(bool, lambda self: self._customize, notify=uiChanged)
    deckWidth = Property(int, lambda self: int(self.snapshot.sidebar.width), notify=luaChanged)
    deckOpacity = Property(float, lambda self: float(self.snapshot.sidebar.opacity), notify=luaChanged)
    mixerAvailable = Property(bool, lambda self: find_audio_mixer_cmd() is not None, constant=True)

    @Property(str, notify=luaChanged)
    def activePresetName(self):
        for p in self.snapshot.presets:
            if p.id == self._active_preset_id:
                return p.name
        return self._dev.get("eqPreset", "Custom")

    @Property("QVariantList", constant=True)
    def iconCatalog(self):
        return [{"key": k, "label": label} for k, label in ICON_CATALOG]

    # ── Theme ───────────────────────────────────────────────────────────────

    def _resolve_palette(self) -> SidebarPalette:
        return resolve_sidebar_palette(
            caelestia_sync=self.snapshot.sidebar.caelestia_sync,
            lua_overrides=self.snapshot.theme,
            preset_override=self._theme_preset,
        )

    palette = Property("QVariantMap", lambda self: _palette_dict(self._palette), notify=themeChanged)
    schemeName = Property(str, lambda self: self._palette.scheme_name, notify=themeChanged)
    themePreset = Property(str, lambda self: self._theme_preset or "", notify=themeChanged)

    @property
    def palette_obj(self) -> SidebarPalette:
        return self._palette

    @property
    def tray_accent(self) -> str:
        return self._tray_accent or self._palette.accent

    @Property("QVariantList", constant=True)
    def themes(self):
        return [{"id": k, "label": v["label"]} for k, v in BUILTIN_THEMES.items()]

    @Slot(str)
    def setThemePreset(self, preset_id: str) -> None:
        self._theme_preset = preset_id or None
        self._apply_theme()
        self.toast("Theme", self._palette.scheme_name)

    def _apply_theme(self) -> None:
        prev = self._palette.scheme_name
        self._palette = self._resolve_palette()
        self.themeChanged.emit()
        self.trayAccentChanged.emit()
        if prev != self._palette.scheme_name:
            self._run_hook("on_theme_change", {"scheme": self._palette.scheme_name, "accent": self._palette.accent})

    # ── Volume ──────────────────────────────────────────────────────────────

    volume = Property(int, lambda self: self._volume if self._volume is not None else 0, notify=volumeChanged)
    volumeAvailable = Property(bool, lambda self: self._volume is not None, notify=volumeChanged)
    muted = Property(bool, lambda self: self._muted, notify=volumeChanged)

    @Slot()
    def syncVolume(self) -> None:
        """Read the OS output volume off the GUI thread."""
        if self._closing:
            return

        def _read():
            try:
                vol, muted = get_system_volume()
            except Exception:
                vol, muted = None, False
            if not self._closing:
                self._volumeRead.emit(vol, bool(muted))

        self._audio_pool.submit(_read)

    def _apply_volume(self, vol, muted: bool) -> None:
        self._volume = int(vol) if vol is not None else None
        self._muted = muted
        self.volumeChanged.emit()

    @Slot(int)
    def setVolume(self, percent: int) -> None:
        percent = max(0, min(100, int(percent)))
        self._volume = percent
        self.volumeChanged.emit()
        with self._vol_lock:
            self._pending_volume = percent
            if self._vol_writer_busy:
                return
            self._vol_writer_busy = True
        self._audio_pool.submit(self._drain_volume)

    def _drain_volume(self) -> None:
        while True:
            with self._vol_lock:
                target, self._pending_volume = self._pending_volume, None
                if target is None or self._closing:
                    self._vol_writer_busy = False
                    return
            try:
                set_system_volume(target)
            except Exception as e:  # audio backend missing: report once per write, keep UI alive
                self._luaUiCommand.emit(f"log:Volume write failed: {e}")

    @Slot(int)
    def commitVolume(self, percent: int) -> None:
        self._run_hook("on_volume_change", {"volume": int(percent)})

    @Slot(int)
    def nudgeVolume(self, delta: int) -> None:
        self.setVolume((self._volume or 0) + int(delta))

    @Slot()
    def toggleMute(self) -> None:
        def _toggle():
            try:
                toggle_system_mute()
                vol, muted = get_system_volume()
                self._volumeRead.emit(vol, bool(muted))
            except Exception:
                pass

        self._audio_pool.submit(_toggle)

    # ── Health ──────────────────────────────────────────────────────────────

    health = Property("QVariantMap", lambda self: self._health, notify=healthChanged)
    healthPoints = Property("QVariantList", lambda self: self._health_points, notify=healthChanged)

    def _on_health(self, report) -> None:
        if not report or not report.components:
            self._health = {"available": False}
            self._health_points = []
            self.healthChanged.emit()
            return
        comp_key = "single" if "single" in report.components else next(iter(report.components))
        c = report.components[comp_key]
        self._health = {
            "available": True,
            "component": comp_key,
            "confidence": c.confidence,
            "cycles": float(c.estimated_cycles),
            "dischargeRate": -1.0 if c.discharge_rate_pct_per_hr is None else float(c.discharge_rate_pct_per_hr),
            "retention": -1.0 if c.retention_trend_pct is None else float(c.retention_trend_pct),
            "samples": int(c.readings_count),
            "spanDays": float(c.data_span_days),
            "note": c.note,
            "level": int(c.current_level),
        }
        try:
            readings = self.bridge.health_tracker.get_readings(report.device_id, comp_key, limit=300)
        except Exception:
            readings = []
        self._health_points = [{"t": float(r["timestamp"]), "pct": int(r["percent"])} for r in readings]
        self.healthChanged.emit()

    # ── Toasts & log ────────────────────────────────────────────────────────

    toasts = Property("QVariantList", lambda self: list(self._toasts), notify=toastsChanged)
    log = Property("QVariantList", lambda self: list(self._log), notify=logChanged)

    @Slot(str, str)
    @Slot(str, str, str)
    def toast(self, title: str, body: str = "", kind: str = "info") -> None:
        tid = next(self._toast_ids)
        self._toasts.append({"id": tid, "title": title, "body": body, "kind": kind})
        del self._toasts[:-MAX_TOASTS]
        self.toastsChanged.emit()
        QTimer.singleShot(TOAST_DURATION_MS, self, lambda: self.dismissToast(tid))

    @Slot(int)
    def dismissToast(self, toast_id: int) -> None:
        before = len(self._toasts)
        self._toasts = [t for t in self._toasts if t["id"] != toast_id]
        if len(self._toasts) != before:
            self.toastsChanged.emit()

    def _append_log(self, line: str) -> None:
        self._log.append(f"{time.strftime('%H:%M:%S')}  {line}")
        del self._log[:-MAX_LOG_LINES]
        self.logChanged.emit()

    # ── Bridge signal handlers ──────────────────────────────────────────────

    def _on_state(self, state: HeadsetState) -> None:
        self._refresh_device(state)
        self._publish_status(state)
        self.stateChanged.emit()
        self.luaChanged.emit()  # activePresetName falls back to the device preset
        if state.connected and not self._was_connected:
            self._was_connected = True
            self._run_hook("on_connect", {"device": self._device_dict(state)})
            if state.protocol_warning:
                self.toast("Protocol warning", state.protocol_warning, "warning")
            if self.snapshot.sidebar.auto_show:
                self.deckShowRequested.emit()
        elif not state.connected and self._was_connected:
            self._was_connected = False
            self._run_hook("on_disconnect", {"device": self._device_dict(state)})
            if self.daemon_mode and self.snapshot.sidebar.auto_hide:
                self.deckHideRequested.emit()
        if state.battery_level >= 0 and state.battery_level != self._last_battery:
            self._last_battery = state.battery_level
            self._run_hook("on_battery", {"battery": state.battery_level, "device": self._device_dict(state)})

    def _publish_status(self, state: Optional[HeadsetState]) -> None:
        """Tell desktop widgets (integrations/caelestia) about a connected real headset.

        $XDG_RUNTIME_DIR/tunedeck-status.json exists only while there is one.
        """
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        if not runtime_dir:
            return
        text = ""
        if state is not None and state.connected and not self.bridge.simulate and not self._closing:
            # Without a verified control link the mode is a guess, so it is left out.
            modes = [{"key": m["key"], "label": m["label"]} for m in self._dev["noiseModes"]]
            controllable = len(modes) > 1 and (
                state.protocol_verified or state.profile.protocol_family is ProtocolFamily.OS_ONLY
            )
            known = state.noise_mode_reported or (state.protocol_verified and len(modes) > 1)
            text = json.dumps({
                "name": state.device_name,
                "address": state.bt_address,
                "battery": state.battery_level,
                "battery_left": state.battery_left,
                "battery_right": state.battery_right,
                "battery_case": state.battery_case,
                "charging": state.charging,
                "wear_left": state.wear_left,
                "wear_right": state.wear_right,
                "art": headset_art(state.device_name, self.snapshot.headsets),
                "noise_mode": self._dev["noiseMode"] if known else None,
                "noise_label": mode_label(state.noise_mode, state.profile) if known else None,
                "noise_modes": modes if controllable else [],
            })
        if text == self._published:
            return
        path = Path(runtime_dir) / "tunedeck-status.json"
        try:
            if text:
                tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, path)
            else:
                path.unlink(missing_ok=True)
            self._published = text
        except OSError as e:
            self._append_log(f"✗ Could not publish headset status: {e}")

    def _on_connection(self, connected: bool, message: str) -> None:
        self._connection_message = message
        self._append_log(f"{'✓' if connected else '·'} {message}")
        self.stateChanged.emit()

    def _on_error(self, message: str) -> None:
        self._append_log(f"✗ {message}")
        self.toast("Notice", message, "error")

    # ── Device commands ─────────────────────────────────────────────────────

    @Slot()
    def connectDevice(self) -> None:
        self._connection_message = "Connecting…"
        self.stateChanged.emit()
        self.bridge.connect_device()

    @Slot()
    def disconnectDevice(self) -> None:
        self.bridge.disconnect_device()

    @Slot(str)
    def switchModel(self, name: str) -> None:
        if name and name != self._dev.get("displayName"):
            self._active_preset_id = None
            self.bridge.switch_model(name)

    @Slot(str)
    def setNoiseMode(self, key: str) -> None:
        mode = NOISE_BY_KEY.get((key or "").strip().lower())
        if mode is None:
            self._append_log(f"✗ Unknown noise mode '{key}'")
            return
        self.bridge.set_noise_mode(mode)
        self._run_hook("on_noise_mode", {"mode": mode.name.lower()})

    @Slot()
    def cycleNoise(self) -> None:
        modes = [m["key"] for m in self._dev["noiseModes"]]
        if not modes:
            return
        cur = self._dev["noiseMode"]
        nxt = modes[(modes.index(cur) + 1) % len(modes)] if cur in modes else modes[0]
        self.setNoiseMode(nxt)

    @Slot(int, int)
    def setEqBand(self, index: int, gain: int) -> None:
        bands = list(self._dev["eqBands"])
        if 0 <= index < len(bands) and bands[index] != gain:
            bands[index] = max(-12, min(12, int(gain)))
            # Show the new curve immediately; the bridge confirms on its worker.
            self._dev["eqBands"] = bands
            self._dev["headroomDb"] = float(calculate_preamp_headroom(bands))
            self.stateChanged.emit()
            self.bridge.set_eq_band(index, bands[index])

    @Slot("QVariantList")
    def setEqBands(self, bands) -> None:
        self.bridge.set_all_eq_bands([int(b) for b in bands])

    @Slot()
    def flattenEq(self) -> None:
        self.setEqBands([0] * len(self._dev["eqBands"]))

    @Slot(str)
    def applyBuiltinPreset(self, name: str) -> None:
        for preset, label in EQ_PRESET_NAMES.items():
            curve = eq_presets(self.bridge.current_state.profile).get(preset)
            if label == name and curve is not None:
                self._active_preset_id = None
                self.bridge.set_eq_preset(preset)
                self._run_hook("on_eq_change", {"preset": label, "bands": curve})
                return

    @Slot(str)
    def applyLuaPreset(self, preset_id: str) -> None:
        preset = next((p for p in self.snapshot.presets if p.id == preset_id), None)
        if preset is None:
            return
        n = len(self._dev["eqBands"])
        bands = (list(preset.bands) + [0] * n)[:n]
        self._active_preset_id = preset.id
        self.bridge.set_all_eq_bands(bands)
        try:
            with edit_config() as cfg:
                cfg["eq_preset"] = preset.name
                cfg["eq_bands"] = bands
        except Exception as e:
            self._append_log(f"✗ Could not save preset: {e}")
        self.luaChanged.emit()
        if self.eqNote == "":  # otherwise the bridge reports why it was not applied
            self.toast(preset.name, f"Trim {preset.headroom_db:.1f} dB")
        self._run_hook("on_eq_change", {"preset": preset.name, "bands": bands})

    @Slot()
    def cyclePreset(self) -> None:
        ids = [p.id for p in self.snapshot.presets]
        if ids:
            i = ids.index(self._active_preset_id) if self._active_preset_id in ids else -1
            self.applyLuaPreset(ids[(i + 1) % len(ids)])
        elif self._dev["supportsEq"]:
            names = [p["name"] for p in self._dev["builtinPresets"]]
            cur = self._dev["eqPreset"]
            self.applyBuiltinPreset(names[(names.index(cur) + 1) % len(names)] if cur in names else names[0])

    @Slot()
    def saveEq(self) -> None:
        self.bridge.save_eq_to_config(list(self._dev["eqBands"]))
        self.toast("Saved EQ", "Curve written to config.json", "success")

    @Slot()
    def powerOff(self) -> None:
        self.bridge.power_off()

    # ── Lua actions & customization ─────────────────────────────────────────

    def _device_dict(self, state: HeadsetState) -> dict:
        return {
            "name": state.device_name,
            "address": state.bt_address,
            "model_id": state.profile.model_id,
            "protocol_family": state.profile.protocol_family.name.lower(),
            "connected": state.connected,
            "battery": state.battery_level,
            "noise_mode": state.noise_mode_name,
            "eq_preset": state.eq_preset_name,
            "eq_bands": list(state.eq_bands),
            "has_anc": state.profile.has_anc,
            "has_ambient_aware": state.profile.has_ambient_aware,
            "has_talkthru": state.profile.has_talkthru,
            "experimental_enabled": experimental_commands_enabled(),
            # Current OS output volume (or None when no mixer answered), so
            # Lua can compare against limits instead of blindly writing it.
            "system_volume": self._volume,
        }

    @Slot(str, "QVariant")
    def triggerAction(self, action_id: str, value=None) -> None:
        act = next((a for a in self.snapshot.actions if a.id == action_id), None)
        if act is None:
            return
        if act.kind == "toggle":
            value = (not self._action_states.get(action_id, bool(act.default))) if value is None else bool(value)
            self._action_states[action_id] = value
        elif act.kind == "slider" and value is not None:
            value = max(act.min_val, min(act.max_val, int(value)))
            self._action_states[action_id] = value
        self.luaChanged.emit()
        payload = {"action_id": action_id, "device": self._device_dict(self.bridge.current_state)}
        if value is not None:
            payload["value"] = value
        self._run_hook("on_action", payload)

    @Slot(bool)
    def setCustomizeMode(self, enabled: bool) -> None:
        self._customize = bool(enabled)
        self.uiChanged.emit()
        self.luaChanged.emit()  # hidden actions appear while customizing

    @Slot(str, str, str, str, bool)
    def saveActionCustomization(self, action_id: str, icon: str, label: str, subtitle: str, hidden: bool) -> None:
        self.lua.update_ui_override(action_id=action_id, icon=icon, label=label, subtitle=subtitle, hidden=hidden)
        self.reloadLua()
        self.toast(f"Saved '{label}'", "Updated", "success")

    @Slot(str, str)
    def moveAction(self, dragged_id: str, target_id: str) -> None:
        order = [a.id for a in self.snapshot.actions]
        if dragged_id == target_id or dragged_id not in order or target_id not in order:
            return
        order.insert(order.index(target_id), order.pop(order.index(dragged_id)))
        self.lua.update_ui_override(action_order=order)
        self.reloadLua()

    @Slot()
    def resetCustomizations(self) -> None:
        self.lua.update_ui_override(reset=True)
        self.reloadLua()
        self.toast("Deck reset", "Defaults restored")

    @Slot()
    def reloadLua(self) -> None:
        self.snapshot = self.lua.reload()
        self._publish_status(self.bridge.current_state)
        self._apply_theme()
        self.luaChanged.emit()
        self._append_log("Reloaded init.lua and theme")

    @Slot()
    def openLuaConfig(self) -> None:
        open_path_with_default_app(self.lua.script_path)

    @Slot()
    def openMixer(self) -> None:
        cmd = find_audio_mixer_cmd()
        if cmd:
            subprocess.Popen(cmd, start_new_session=True)

    def _run_hook(self, name: str, data: dict) -> None:
        if self._closing:
            return

        def _work():
            try:
                actions, err = self.lua.trigger_hook(name, data)
            except Exception as exc:
                actions, err = [], str(exc)
            if not self._closing:
                self._luaHookDone.emit(name, actions, err)

        self._lua_pool.submit(_work)

    def _on_lua_hook_done(self, name: str, actions, err) -> None:
        if self._closing:
            return
        if err:
            self._append_log(f"Lua {name} error: {err}")
        if actions:
            self.lua.apply_actions(actions, self._hw_proxy, log_fn=self._append_log, ui_callback=self._luaUiCommand.emit)

    @Slot(str)
    def handleLuaUiCommand(self, cmd: str) -> None:
        """Apply a UI request from a Lua action (badge, toast, show/hide, tray)."""
        head, _, rest = cmd.partition(":")
        if cmd == "show":
            self.deckShowRequested.emit()
        elif cmd == "hide":
            self.deckHideRequested.emit()
        elif head == "badge":
            self._badge = rest.strip()
            self.uiChanged.emit()
        elif head == "toast":
            title, _, body = rest.partition("|")
            self.toast(title, body)
        elif head == "tray_notify":
            title, _, body = rest.partition("|")
            self.trayNotifyRequested.emit(title or "TuneDeck", body)
        elif head == "tray_accent":
            self._tray_accent = rest.strip() or None
            self.trayAccentChanged.emit()
        elif head == "log":
            self._append_log(rest)

    # ── Window requests ─────────────────────────────────────────────────────

    @Slot(str)
    def openStudio(self, tab: str = "sound") -> None:
        self.studioRequested.emit(tab or "sound")

    @Slot()
    def toggleDeck(self) -> None:
        self.deckToggleRequested.emit()

    @Slot()
    def hideDeck(self) -> None:
        self.deckHideRequested.emit()

    @Slot()
    def quit(self) -> None:
        self.quitRequested.emit()

    # ── Updates ─────────────────────────────────────────────────────────────

    @Slot()
    def checkForUpdates(self) -> None:
        from jblpc.updater import check_for_updates

        self.toast("Updates", "Checking for updates…")
        threading.Thread(target=lambda: self._updateChecked.emit(check_for_updates(timeout=6.0)), daemon=True).start()

    def _on_update_checked(self, status) -> None:
        if not status.ok:
            self.toast("Updates", status.message, "warning")
        elif not status.available:
            self.toast("Up to date", status.message, "success")
        else:
            self._pending_update = status
            action = {"pacman": "", "windows_installer": "Open download page"}.get(status.method, "Install")
            self.updateOffered.emit(status.message, action)

    @Slot()
    def installUpdate(self) -> None:
        from jblpc.updater import run_update

        if self._pending_update is None:
            return
        if self._pending_update.method != "windows_installer":  # that one only opens a web page
            self.toast("Updating", "Installing the latest TuneDeck…")
        self._pending_update = None
        threading.Thread(
            target=lambda: self._updateApplied.emit(run_update(check_only=False, restart_daemon=True)),
            daemon=True,
        ).start()

    def _on_update_applied(self, res) -> None:
        title = "Update failed" if not res.ok else "Update complete" if res.updated else "Updates"
        self.toast(title, res.message, "success" if res.ok else "error")
        if res.ok and res.restarted_daemon:
            self.quitRequested.emit()

    # ── Command palette ─────────────────────────────────────────────────────

    @Slot(result="QVariantList")
    def commands(self) -> list:
        """Entries for the Ctrl+K palette: {id, title, group, hint, icon}."""
        items = [
            {"id": "tab:sound", "title": "Sound & EQ", "group": "Navigate", "hint": "Noise control and equalizer", "icon": "sliders"},
            {"id": "tab:health", "title": "Battery Health", "group": "Navigate", "hint": "Cycles and discharge history", "icon": "health"},
            {"id": "deck", "title": "Toggle Quick Deck", "group": "Navigate", "hint": "Compact tray deck", "icon": "sparkles"},
        ]
        for m in self._dev["noiseModes"]:
            items.append({"id": f"noise:{m['key']}", "title": f"Noise: {m['label']}", "group": "Noise", "hint": m["description"], "icon": m["icon"]})
        for p in self._dev["builtinPresets"]:
            items.append({"id": f"eq:{p['name']}", "title": f"EQ: {p['name']}", "group": "Equalizer", "hint": "Built-in curve", "icon": "music"})
        for p in self.snapshot.presets:
            items.append({"id": f"lua_eq:{p.id}", "title": f"EQ: {p.name}", "group": "Equalizer", "hint": f"Lua preset · trim {p.headroom_db:.1f} dB", "icon": "lua"})
        if self._dev["supportsEq"]:
            items.append({"id": "save_eq", "title": "Save EQ curve", "group": "Equalizer", "hint": "Ctrl+S", "icon": "check"})
        for a in self.snapshot.actions:
            if not a.hidden and a.kind != "slider":
                items.append({"id": f"action:{a.id}", "title": a.label, "group": "Actions", "hint": a.subtitle, "icon": resolve_icon_key(a.icon, a.id, a.label)})
        for tid, spec in BUILTIN_THEMES.items():
            items.append({"id": f"theme:{tid}", "title": f"Theme: {spec['label']}", "group": "Theme", "hint": "", "icon": "sparkles"})
        items += [
            {"id": "reload", "title": "Reload init.lua", "group": "Config", "hint": "Ctrl+R", "icon": "refresh"},
            {"id": "update", "title": "Check for updates", "group": "App", "hint": "", "icon": "refresh"},
        ]
        for m in SUPPORTED_MODELS:
            items.append({"id": f"model:{m.display_name}", "title": m.display_name, "group": "Models", "hint": m.support_label, "icon": "headphones"})
        return items

    @Slot(str)
    def runCommand(self, command_id: str) -> None:
        head, _, arg = command_id.partition(":")
        handlers: dict[str, Callable[[], None]] = {
            "tab": lambda: self.openStudio(arg),
            "deck": self.toggleDeck,
            "noise": lambda: self.setNoiseMode(arg),
            "eq": lambda: self.applyBuiltinPreset(arg),
            "lua_eq": lambda: self.applyLuaPreset(arg),
            "save_eq": self.saveEq,
            "action": lambda: self.triggerAction(arg, None),
            "theme": lambda: self.setThemePreset(arg),
            "reload": self.reloadLua,
            "update": self.checkForUpdates,
            "model": lambda: self.switchModel(arg),
        }
        fn = handlers.get(head)
        if fn is not None:
            fn()

    def execute_mapped_command(self, command: str) -> None:
        """Run a hotkey target from init.lua (`hotkeys = { ["Ctrl+Alt+N"] = "cycle_noise" }`)."""
        cmd = (command or "").strip().lower()
        simple: dict[str, Callable[[], None]] = {
            "toggle": self.toggleDeck,
            "toggle_sidebar": self.toggleDeck,
            "show": self.deckShowRequested.emit,
            "hide": self.deckHideRequested.emit,
            "cycle_noise": self.cycleNoise,
            "cycle_eq": self.cyclePreset,
            "toggle_mute": self.toggleMute,
            "anc": lambda: self.setNoiseMode("anc"),
            "ambient": lambda: self.setNoiseMode("ambient"),
            "ambient_aware": lambda: self.setNoiseMode("ambient"),
            "talkthru": lambda: self.setNoiseMode("talkthru"),
            "noise_off": lambda: self.setNoiseMode("off"),
            "off": lambda: self.setNoiseMode("off"),
            "studio": lambda: self.openStudio("eq"),
            "eq": lambda: self.openStudio("eq"),
            "health": lambda: self.openStudio("health"),
            "reload": self.reloadLua,
        }
        if cmd in simple:
            simple[cmd]()
        elif cmd.startswith("action:"):
            self.triggerAction(command.split(":", 1)[1].strip(), None)

    # ── Lifecycle ───────────────────────────────────────────────────────────

    def shutdown(self) -> None:
        self._closing = True
        self._publish_status(None)
        self._lua_pool.shutdown(wait=True)
        self._audio_pool.shutdown(wait=True)
