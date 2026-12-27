"""Pick the illustration shown for a device (see scripts/generate_device_art.py)."""

import re
from pathlib import Path

from jblpc.models import DeviceCategory, DeviceProfile

ASSETS_DIR = Path(__file__).resolve().parent / "assets" / "devices"

_CATEGORY_ART = {
    DeviceCategory.PARTYBOX: "partybox.jpg",
    DeviceCategory.SPEAKER: "speaker.jpg",
    DeviceCategory.TWS: "tws.jpg",
}


def get_device_image_path(profile: DeviceProfile) -> Path:
    """Per-model art if present (`<model_id>.jpg`), else the category illustration."""
    model_img = ASSETS_DIR / f"{profile.model_id}.jpg"
    if model_img.exists():
        return model_img
    return ASSETS_DIR / _CATEGORY_ART.get(profile.category, "headphones.jpg")


# Drawings in integrations/caelestia/tunedeck; the first match wins.
_BUD_STYLES = (
    (re.compile(r"nord buds", re.I), "nord", "#4a4d55"),
    (re.compile(r"beam|flex|\bpro\b|airpods|stem", re.I), "stem", "#eeece6"),
)


def headset_art(name: str, overrides: list[dict[str, str]]) -> dict[str, str]:
    """Earbud style, colour and optional picture URLs for `name`; init.lua's `headsets` win."""
    style, color = next(((s, c) for rx, s, c in _BUD_STYLES if rx.search(name)), ("bean", "#4a4d55"))
    mine = next((o for o in overrides if o["match"].lower() in name.lower()), {})
    art = {"style": mine.get("style", style), "color": mine.get("color", color)}
    for part in ("left", "right", "case"):
        path = Path(mine.get(part, ""))
        if path.is_absolute() and path.is_file():
            art[part] = path.as_uri()
    return art
