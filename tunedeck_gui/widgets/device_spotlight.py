"""
Device Spotlight Hero Card — Product Imagery, Capability Chips, & Live OS Audio Slider.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jblpc.models import DeviceCategory, DeviceProfile, ProtocolFamily
from jblpc.system_audio import get_system_volume, set_system_volume, toggle_system_mute
from ..caelestia_theme import SidebarPalette
from ..theme import (
    COLOR_BG_CARD_ALT,
    COLOR_BG_DARK,
    COLOR_BORDER,
    COLOR_JBL_ORANGE,
    COLOR_TEXT_MUTED,
    COLOR_TEXT_PRIMARY,
    COLOR_TEXT_SECONDARY,
)
from .fancy_controls import DeckTrackSlider
from .motion_ui import SpotlightCardFrame

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "devices"
IMG_W, IMG_H = 250, 156


def get_device_image_path(profile: DeviceProfile) -> Path:
    """Return the product image path matching the model or category."""
    model_img = ASSETS_DIR / f"{profile.model_id}.jpg"
    if model_img.exists():
        return model_img

    mid = profile.model_id.lower()
    name = profile.display_name.lower()

    if profile.category == DeviceCategory.PARTYBOX or "partybox" in mid or "partybox" in name:
        return ASSETS_DIR / "partybox.jpg"
    elif profile.category == DeviceCategory.SPEAKER or any(
        k in mid for k in ("flip", "charge", "xtreme", "boombox", "pulse")
    ):
        return ASSETS_DIR / "speaker.jpg"
    elif profile.category == DeviceCategory.TWS or any(
        k in mid for k in ("tws", "buds", "beam", "flex")
    ):
        return ASSETS_DIR / "tws.jpg"
    return ASSETS_DIR / "headphones.jpg"


class DeviceSpotlightWidget(SpotlightCardFrame):
    """Hero card showcasing hardware photo, capability badges, and live OS output volume slider."""

    _volume_synced = Signal(object, bool)

    def __init__(self, parent=None):
        super().__init__(radius=18, parent=parent)
        self.setObjectName("cardFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(286)
        self._pal = SidebarPalette()
        self._vol_lock = threading.Lock()
        self._pending_vol: Optional[int] = None
        self._vol_worker_running = False
        self._vol_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-vol")
        self._volume_synced.connect(self._apply_synced_volume)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        title_box = QHBoxLayout()
        self.header_lbl = QLabel("HARDWARE")
        self.header_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px;"
        )
        title_box.addWidget(self.header_lbl)
        title_box.addStretch()

        self.protocol_tag = QLabel("AIROHA RACE")
        title_box.addWidget(self.protocol_tag)
        layout.addLayout(title_box)

        # Product Image Frame
        self.img_frame = QLabel()
        self.img_frame.setFixedHeight(IMG_H + 2)
        self.img_frame.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.img_frame)

        # Model Title + Category
        self.name_lbl = QLabel("JBL Tune 770NC")
        self.name_lbl.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {COLOR_TEXT_PRIMARY};")
        self.name_lbl.setWordWrap(True)
        layout.addWidget(self.name_lbl)

        self.cat_lbl = QLabel("Over-Ear Headphones")
        self.cat_lbl.setStyleSheet(f"font-size: 11px; color: {COLOR_TEXT_SECONDARY};")
        layout.addWidget(self.cat_lbl)

        # Feature chips (2 rows x 3)
        self.features_layout = QVBoxLayout()
        self.features_layout.setSpacing(5)
        layout.addLayout(self.features_layout)
        tag_rows = []
        for _ in range(2):
            row = QHBoxLayout()
            row.setSpacing(5)
            self.features_layout.addLayout(row)
            tag_rows.append(row)

        self.tag_labels: list[QLabel] = []
        for i in range(6):
            lbl = QLabel()
            lbl.hide()
            tag_rows[i // 3].addWidget(lbl)
            self.tag_labels.append(lbl)

        for row in tag_rows:
            row.addStretch()

        # Live OS Audio Output Volume Slider (cross-platform)
        vol_hdr = QLabel("OUTPUT VOLUME")
        vol_hdr.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {COLOR_TEXT_MUTED}; letter-spacing: 1px; margin-top: 6px;"
        )
        layout.addWidget(vol_hdr)
        self._vol_hdr = vol_hdr

        self.volume_slider = DeckTrackSlider(
            label="Output", icon="volume", min_val=0, max_val=100, value=60, unit="%"
        )
        self.volume_slider.value_changed.connect(self._on_volume_changed)
        self.volume_slider.icon_clicked.connect(self._on_mute_toggle)
        layout.addWidget(self.volume_slider)
        self.sync_volume()

        layout.addStretch()
        self.apply_palette(self._pal)

    def _on_volume_changed(self, value: int) -> None:
        with self._vol_lock:
            self._pending_vol = int(value)
            if self._vol_worker_running:
                return
            self._vol_worker_running = True
        self._vol_executor.submit(self._drain_volume_writes)

    def _drain_volume_writes(self) -> None:
        while True:
            with self._vol_lock:
                target = self._pending_vol
                self._pending_vol = None
                if target is None:
                    self._vol_worker_running = False
                    return
            try:
                set_system_volume(target)
            except Exception:
                pass

    def _apply_synced_volume(self, vol, muted: bool) -> None:
        self.volume_slider.set_muted(muted)
        if vol is not None:
            self.volume_slider.set_value(vol, emit=False)

    def sync_volume(self) -> None:
        def _read():
            try:
                vol, muted = get_system_volume()
                self._volume_synced.emit(vol, muted)
            except Exception:
                pass
        self._vol_executor.submit(_read)

    def _on_mute_toggle(self) -> None:
        def _toggle():
            try:
                toggle_system_mute()
                vol, muted = get_system_volume()
                self._volume_synced.emit(vol, muted)
            except Exception:
                pass
        self._vol_executor.submit(_toggle)

    def shutdown(self) -> None:
        self._vol_executor.shutdown(wait=True)

    def apply_palette(self, pal: SidebarPalette) -> None:
        self._pal = pal
        self.apply_spotlight_palette(pal)
        self.header_lbl.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {pal.text_muted}; letter-spacing: 1px;"
        )
        self._vol_hdr.setStyleSheet(
            f"font-size: 10px; font-weight: 700; color: {pal.text_muted}; letter-spacing: 1px; margin-top: 6px;"
        )
        ac = QColor(pal.accent)
        self.protocol_tag.setStyleSheet(
            f"font-size: 9px; font-weight: 700; color: {pal.accent}; "
            f"background-color: rgba({ac.red()}, {ac.green()}, {ac.blue()}, 34); "
            "padding: 3px 8px; border-radius: 6px;"
        )
        self.img_frame.setStyleSheet(
            f"QLabel {{ background-color: {pal.background}; border: 1px solid {pal.border}; border-radius: 12px; }}"
        )
        self.name_lbl.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {pal.text_primary};")
        self.cat_lbl.setStyleSheet(f"font-size: 11px; color: {pal.text_secondary};")
        for lbl in self.tag_labels:
            lbl.setStyleSheet(
                f"font-size: 10px; font-weight: 600; color: {pal.text_secondary}; "
                f"background-color: {pal.surface_alt}; padding: 3px 8px; border-radius: 8px;"
            )
        self.volume_slider.set_palette(pal)

    def update_from_state(self, state):
        """Update product image, model details, and hardware feature tags."""
        profile = state.profile
        self.name_lbl.setText(profile.display_name)
        self.cat_lbl.setText(profile.category.value)
        if profile.protocol_family == ProtocolFamily.AIROHA_RACE:
            self.protocol_tag.setText("AIROHA RACE")
            self.protocol_tag.setToolTip(profile.protocol_family.value)
        else:
            self.protocol_tag.setText("SIM ONLY")
            self.protocol_tag.setToolTip(
                f"{profile.protocol_family.value}: hardware control is not implemented yet"
            )

        img_path = get_device_image_path(profile)
        if img_path.exists():
            pix = QPixmap(str(img_path))
            scaled = pix.scaled(
                IMG_W,
                IMG_H,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            rounded = QPixmap(IMG_W, IMG_H)
            rounded.fill(Qt.GlobalColor.transparent)
            painter = QPainter(rounded)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(0, 0, IMG_W, IMG_H, 12, 12)
            painter.setClipPath(path)
            offset_x = (scaled.width() - IMG_W) // 2
            offset_y = (scaled.height() - IMG_H) // 2
            painter.drawPixmap(0, 0, scaled, offset_x, offset_y, IMG_W, IMG_H)
            painter.end()
            self.img_frame.setPixmap(rounded)
        else:
            self.img_frame.clear()
            self.img_frame.setText("No Image Available")

        tags = []
        if profile.has_anc:
            tags.append("ANC")
        if profile.has_ambient_aware:
            tags.append("Ambient")
        if profile.has_talkthru:
            tags.append("TalkThru")
        if len(profile.eq_band_frequencies) > 0:
            tags.append(f"{len(profile.eq_band_frequencies)}-Band EQ")
        if profile.has_partyboost:
            tags.append("PartyBoost")
        if profile.has_auracast:
            tags.append("Auracast")

        for i, lbl in enumerate(self.tag_labels):
            if i < len(tags):
                lbl.setText(tags[i])
                lbl.show()
            else:
                lbl.hide()
