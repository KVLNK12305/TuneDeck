"""
Cross-platform OS desktop helpers for TuneDeck.

Supports:
- Volume get / set / mute-toggle across:
  * Linux PipeWire (wpctl)
  * Linux PulseAudio / PipeWire-pulse (pactl)
  * Linux ALSA fallback (amixer)
  * macOS (osascript)
  * Windows 10/11 (pycaw if installed, or zero-dep CoreAudio COM via PowerShell)
- Audio mixer launching (pwvucontrol, pavucontrol, pavucontrol-qt, kmix, sndvol)
- File opening & native desktop notifications
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

_WIN_AUDIO_PS_HELPERS = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
    int _f0(); int _f1(); int _f2(); int _f3();
    int SetMasterVolumeLevelScalar(float fLevel, ref Guid pguidEventContext);
    int _f5();
    int GetMasterVolumeLevelScalar(out float pfLevel);
    int _f7(); int _f8(); int _f9(); int _f10();
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, ref Guid pguidEventContext);
    int GetMute([MarshalAs(UnmanagedType.Bool)] out bool pbMute);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice {
    int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, out IAudioEndpointVolume ppInterface);
}
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator {
    int _f0();
    int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
}
[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
class MMDeviceEnumerator {}
public class WinVol {
    static IAudioEndpointVolume GetEp() {
        var enumr = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
        IMMDevice dev;
        enumr.GetDefaultAudioEndpoint(0, 1, out dev);
        var iid = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A");
        IAudioEndpointVolume ep;
        dev.Activate(ref iid, 1, IntPtr.Zero, out ep);
        return ep;
    }
    public static string Get() {
        float lvl; bool muted;
        var ep = GetEp();
        ep.GetMasterVolumeLevelScalar(out lvl);
        ep.GetMute(out muted);
        return Math.Round(lvl * 100) + "|" + (muted ? "1" : "0");
    }
    public static void Set(int pct) {
        var g = Guid.Empty;
        GetEp().SetMasterVolumeLevelScalar(Math.Max(0, Math.Min(100, pct)) / 100.0f, ref g);
    }
    public static void ToggleMute() {
        bool m; var g = Guid.Empty;
        var ep = GetEp();
        ep.GetMute(out m);
        ep.SetMute(!m, ref g);
    }
}
'@
"""


def _win_run_vol(action_expr: str) -> Optional[str]:
    pwsh = shutil.which("powershell") or shutil.which("pwsh")
    if not pwsh:
        return None
    script = f"{_WIN_AUDIO_PS_HELPERS}\n{action_expr}"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(
            [pwsh, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=flags,
        )
        return (res.stdout or "").strip() if res.returncode == 0 else None
    except Exception:
        return None


def _win_pycaw_endpoint():
    try:
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        devices = AudioUtilities.GetSpeakers()
        iface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return iface.QueryInterface(IAudioEndpointVolume)
    except Exception:
        return None


def get_system_volume() -> tuple[Optional[int], bool]:
    """Return (volume_percent_0_100, is_muted), or (None, False) if unsupported."""
    if sys.platform.startswith("win"):
        ep = _win_pycaw_endpoint()
        if ep is not None:
            try:
                pct = int(round(float(ep.GetMasterVolumeLevelScalar()) * 100))
                return max(0, min(100, pct)), bool(ep.GetMute())
            except Exception:
                pass
        out = _win_run_vol("[WinVol]::Get()")
        if out and "|" in out:
            p_str, m_str = out.split("|", 1)
            try:
                return max(0, min(100, int(p_str))), m_str.strip() == "1"
            except ValueError:
                pass
        return None, False

    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            res = subprocess.run(
                ["osascript", "-e", "get volume settings"],
                capture_output=True, text=True, timeout=1.5,
            )
            out = res.stdout or ""
            m_vol = re.search(r"output volume:(\d+)", out)
            m_mute = re.search(r"output muted:(true|false)", out)
            if m_vol:
                return max(0, min(100, int(m_vol.group(1)))), bool(m_mute and m_mute.group(1) == "true")
        except Exception:
            pass
        return None, False

    # Linux / BSD backends: PipeWire wpctl -> PulseAudio pactl -> ALSA amixer
    if shutil.which("wpctl"):
        try:
            res = subprocess.run(
                ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
                capture_output=True, text=True, timeout=1,
            )
            out = res.stdout or ""
            m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", out)
            if m:
                return max(0, min(100, int(round(float(m.group(1)) * 100)))), "[MUTED]" in out.upper()
        except Exception:
            pass

    if shutil.which("pactl"):
        try:
            v_res = subprocess.run(
                ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                capture_output=True, text=True, timeout=1,
            )
            m_res = subprocess.run(
                ["pactl", "get-sink-mute", "@DEFAULT_SINK@"],
                capture_output=True, text=True, timeout=1,
            )
            m = re.search(r"(\d+)%", v_res.stdout or "")
            if m:
                muted = "yes" in (m_res.stdout or "").lower()
                return max(0, min(100, int(m.group(1)))), muted
        except Exception:
            pass

    if shutil.which("amixer"):
        try:
            res = subprocess.run(["amixer", "sget", "Master"], capture_output=True, text=True, timeout=1)
            m = re.search(r"\[(\d+)%\]", res.stdout or "")
            if m:
                muted = "[off]" in (res.stdout or "").lower()
                return max(0, min(100, int(m.group(1)))), muted
        except Exception:
            pass

    return None, False


def set_system_volume(percent: int) -> bool:
    """Set default OS audio output volume (0..100). Returns True if dispatched."""
    pct = max(0, min(100, int(percent)))

    if sys.platform.startswith("win"):
        ep = _win_pycaw_endpoint()
        if ep is not None:
            try:
                ep.SetMasterVolumeLevelScalar(pct / 100.0, None)
                return True
            except Exception:
                pass
        return _win_run_vol(f"[WinVol]::Set({pct})") is not None

    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            subprocess.run(["osascript", "-e", f"set volume output volume {pct}"], timeout=1.5)
            return True
        except Exception:
            return False

    if shutil.which("wpctl"):
        try:
            res = subprocess.run(
                ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct}%"], timeout=1,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    if shutil.which("pactl"):
        try:
            res = subprocess.run(
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], timeout=1,
            )
            if res.returncode == 0:
                return True
        except Exception:
            pass

    if shutil.which("amixer"):
        try:
            res = subprocess.run(["amixer", "-q", "sset", "Master", f"{pct}%"], timeout=1)
            return res.returncode == 0
        except Exception:
            pass

    return False


def toggle_system_mute() -> bool:
    """Toggle default OS output mute state."""
    if sys.platform.startswith("win"):
        ep = _win_pycaw_endpoint()
        if ep is not None:
            try:
                ep.SetMute(not bool(ep.GetMute()), None)
                return True
            except Exception:
                pass
        return _win_run_vol("[WinVol]::ToggleMute()") is not None

    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            subprocess.run(
                ["osascript", "-e", "set volume output muted not (output muted of (get volume settings))"],
                timeout=1.5,
            )
            return True
        except Exception:
            return False

    if shutil.which("wpctl"):
        try:
            res = subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], timeout=1)
            if res.returncode == 0:
                return True
        except Exception:
            pass

    if shutil.which("pactl"):
        try:
            res = subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"], timeout=1)
            if res.returncode == 0:
                return True
        except Exception:
            pass

    if shutil.which("amixer"):
        try:
            res = subprocess.run(["amixer", "-q", "sset", "Master", "toggle"], timeout=1)
            return res.returncode == 0
        except Exception:
            pass

    return False


def find_audio_mixer_cmd() -> Optional[list[str]]:
    """Return command list to launch an OS audio mixer GUI, if available."""
    if sys.platform.startswith("win"):
        return ["sndvol.exe"] if shutil.which("sndvol.exe") else None
    if sys.platform == "darwin":
        return ["open", "/System/Applications/Utilities/Audio MIDI Setup.app"]
    for exe in ("pwvucontrol", "pavucontrol", "pavucontrol-qt", "kmix"):
        if shutil.which(exe):
            return [exe]
    return None


def open_path_with_default_app(path: Path | str) -> bool:
    """Open a config file (e.g. init.lua) in the OS's default editor cleanly."""
    target = str(path)
    try:
        if sys.platform.startswith("win"):
            os.startfile(target)  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin" and shutil.which("open"):
            subprocess.Popen(["open", target], start_new_session=True)
            return True
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", target], start_new_session=True)
            return True
    except Exception:
        pass
    return False
