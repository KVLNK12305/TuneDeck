"""
Equalizer applied on this computer, for any Bluetooth headset (Linux, PipeWire).

No safe EQ command is known for any JBL headset, so TuneDeck shapes the sound
before it is sent (the Go 4 and Clip 5 speakers use their own, see harman_ble). A small `pipewire` child process hosts a filter that
WirePlumber (0.5+) inserts in front of one headset only ("smart filter"): the
default output and its volume stay as they are, and if the filter goes away the
audio simply flows to the headset directly.
"""

import atexit
import functools
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional, Sequence

from .exceptions import InstanceLockError
from .lock import SingleInstanceLock

_START_TIMEOUT = 4.0
_SAMPLE_RATE = 48000


@functools.lru_cache(maxsize=1)
def unavailable_reason() -> Optional[str]:
    """Why the equalizer can't work on this system, or None if it can."""
    needs = "The equalizer needs Linux with PipeWire and WirePlumber 0.5 or newer."
    if not sys.platform.startswith("linux") or not all(map(shutil.which, ("pipewire", "pw-cli", "pw-dump", "wireplumber"))):
        return needs
    try:
        out = subprocess.run(["wireplumber", "--version"], capture_output=True, encoding="utf-8", errors="replace", timeout=3).stdout
        major, minor = map(int, re.search(r"libwireplumber (\d+)\.(\d+)", out).groups())
    except (OSError, subprocess.SubprocessError, AttributeError):
        return needs
    return None if (major, minor) >= (0, 5) else needs


def band_frequencies(labels: Sequence[str]) -> list[float]:
    """Centre frequencies of a profile's band labels ("125Hz", "1kHz", "Bass")."""
    named = {"bass": 100.0, "mid": 1000.0, "treble": 10000.0}
    out = []
    for label in labels:
        text = label.lower()
        out.append(named.get(text) or float(text.removesuffix("hz").removesuffix("k")) * (1000 if "k" in text else 1))
    return out


def band_q(freqs: Sequence[float]) -> float:
    """Q that makes neighbouring bands meet: fewer bands, wider bells."""
    octaves = math.log2(freqs[-1] / freqs[0]) / (len(freqs) - 1)
    return round(2 ** (octaves / 2) / (2 ** octaves - 1), 3)


def peak_gain_db(freqs: Sequence[float], gains: Sequence[float]) -> float:
    """Highest boost of the whole curve; neighbouring boosts add up beyond any one slider."""
    q, peak = band_q(freqs), 0.0
    for step in range(121):  # 20 Hz to 20 kHz
        w = 2 * math.pi * 20 * 1000 ** (step / 120) / _SAMPLE_RATE
        total = 0.0
        for freq, gain in zip(freqs, gains):
            w0, a = 2 * math.pi * freq / _SAMPLE_RATE, 10 ** (gain / 40)
            alpha = math.sin(w0) / (2 * q)
            z = complex(math.cos(w), -math.sin(w))
            mid = -2 * math.cos(w0) * z
            num = (1 + alpha * a) + mid + (1 - alpha * a) * z * z
            den = (1 + alpha / a) + mid + (1 - alpha / a) * z * z
            total += 20 * math.log10(abs(num / den))
        peak = max(peak, total)
    return peak


def _controls(freqs: Sequence[float], gains: Sequence[float]) -> dict[str, float]:
    # Lower everything by the curve's peak, so a boost can never clip.
    out = {"preamp:Mult": round(10 ** (-peak_gain_db(freqs, gains) / 20), 5)}
    out.update({f"band{i}:Gain": float(g) for i, g in enumerate(gains)})
    return out


def _config(node: str, address: str, freqs: Sequence[float], gains: Sequence[float]) -> str:
    values, q = _controls(freqs, gains), band_q(freqs)
    nodes = [{"type": "builtin", "name": "preamp", "label": "linear", "control": {"Mult": values["preamp:Mult"], "Add": 0.0}}]
    nodes += [
        {"type": "builtin", "name": f"band{i}", "label": "bq_peaking", "control": {"Freq": f, "Q": q, "Gain": values[f"band{i}:Gain"]}}
        for i, f in enumerate(freqs)
    ]
    links = [{"output": f"{a['name']}:Out", "input": f"{b['name']}:In"} for a, b in zip(nodes, nodes[1:])]
    chain = {
        "node.description": "TuneDeck Equalizer",
        "filter.graph": {"nodes": nodes, "links": links},
        "audio.channels": 2,
        "audio.position": ["FL", "FR"],
        "capture.props": {
            "node.name": node,
            "media.class": "Audio/Sink",
            "filter.smart": True,
            "filter.smart.name": node,
            "filter.smart.target": {"api.bluez5.address": address, "media.class": "Audio/Sink"},
        },
        "playback.props": {"node.name": f"{node}.out", "node.passive": True},
    }
    return json.dumps({
        "context.properties": {"log.level": 1},
        "context.spa-libs": {"audio.convert.*": "audioconvert/libspa-audioconvert", "support.*": "support/libspa-support"},
        "context.modules": [
            {"name": "libpipewire-module-rt", "args": {}, "flags": ["ifexists", "nofail"]},
            {"name": "libpipewire-module-protocol-native"},
            {"name": "libpipewire-module-client-node"},
            {"name": "libpipewire-module-adapter"},
            {"name": "libpipewire-module-filter-chain", "args": chain},
        ],
    }, indent=1)  # PipeWire 1.6 silently ignores this same config on a single line


def _find_node(name: str) -> Optional[int]:
    dump = subprocess.run(["pw-dump"], capture_output=True, timeout=5, check=True).stdout
    for obj in json.loads(dump):
        if ((obj.get("info") or {}).get("props") or {}).get("node.name") == name:
            return obj["id"]
    return None


class HostEq:
    """The equalizer of one headset.

    With `own`, apply() starts the filter when needed and it lives as long as
    this process. Without, it only adjusts one that another TuneDeck process
    runs; two filters on the same headset would apply the curve twice.
    """

    def __init__(self, address: str, labels: Sequence[str], own: bool):
        self.address, self.own = address.upper(), own
        self.freqs = band_frequencies(labels)
        self.node = "tunedeck_eq." + self.address.replace(":", "_")
        self._proc: Optional[subprocess.Popen] = None
        self._node_id: Optional[int] = None
        self._lock = SingleInstanceLock(name=f"{self.node}.lock")

    def apply(self, gains: Sequence[float]) -> Optional[str]:
        """Make the headset sound like `gains`. Returns None on success, else the reason."""
        reason = unavailable_reason()
        if reason:
            return reason
        try:
            if self._proc is None or self._proc.poll() is not None:
                self._release()
                self._node_id = _find_node(self.node)
            if self._node_id is not None:
                values = [v for pair in _controls(self.freqs, gains).items() for v in pair]
                subprocess.run(
                    ["pw-cli", "set-param", str(self._node_id), "Props", json.dumps({"params": values})],
                    capture_output=True, timeout=5, check=True,
                )
                return None
            if not self.own:
                return "The equalizer runs inside the deck, Studio or terminal UI: open one, pick a curve there, then retry."
            return self._start(gains) if any(gains) else None  # flat needs no filter
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return f"The equalizer could not be applied: {e}"

    def _start(self, gains: Sequence[float]) -> Optional[str]:
        try:
            self._lock.acquire()
        except InstanceLockError:
            return "Another TuneDeck window is starting the equalizer; try again."
        atexit.register(self.stop)
        with tempfile.TemporaryDirectory(prefix="tunedeck-eq-") as tmp:
            conf = Path(tmp) / "eq.conf"
            conf.write_text(_config(self.node, self.address, self.freqs, gains), encoding="utf-8")
            self._proc = subprocess.Popen(
                ["pipewire", "-c", str(conf)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            deadline = time.monotonic() + _START_TIMEOUT
            while time.monotonic() < deadline and self._proc.poll() is None:
                self._node_id = _find_node(self.node)
                if self._node_id is not None:
                    return None
                time.sleep(0.05)
        self.stop()
        return "PipeWire did not start the equalizer."

    def _release(self) -> None:
        self._proc = self._node_id = None
        self._lock.release()

    def stop(self) -> None:
        """Remove the filter this process started; sound continues without EQ."""
        atexit.unregister(self.stop)
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self._release()
