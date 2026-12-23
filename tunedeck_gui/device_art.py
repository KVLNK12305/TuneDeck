"""Pick the illustration shown for a device (see scripts/generate_device_art.py)."""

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
