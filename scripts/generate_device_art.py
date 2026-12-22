#!/usr/bin/env python3
"""Generate the unbranded device illustrations in tunedeck_gui/assets/devices/.

The GUI's hardware card shows one picture per device category. These are
drawn from simple shapes so the project ships only original artwork: no
product photos, no manufacturer logos, no copied product designs.

Requires Pillow (dev-only; not a runtime dependency):

    python3 scripts/generate_device_art.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

# 16:10 matches the 250x156 card the images are cropped into.
W, H = 1000, 624
SS = 2  # supersampling factor for anti-aliased edges

BG_TOP = (24, 24, 30)
BG_BOTTOM = (10, 10, 13)
BODY = (38, 38, 44)
BODY_LIGHT = (58, 58, 66)
BODY_DARK = (22, 22, 26)
ACCENT = (255, 102, 0)  # TuneDeck orange (theme COLOR_JBL_ORANGE)

OUT_DIR = Path(__file__).resolve().parent.parent / "tunedeck_gui" / "assets" / "devices"


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """Vertical gradient background with a soft accent glow behind the subject."""
    img = Image.new("RGB", (W * SS, H * SS))
    px = ImageDraw.Draw(img)
    for y in range(H * SS):
        t = y / (H * SS - 1)
        col = tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM))
        px.line([(0, y), (W * SS, y)], fill=col)

    glow = Image.new("RGB", img.size, (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx, cy, r = W * SS // 2, int(H * SS * 0.52), int(H * SS * 0.42)
    gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(70, 30, 6))
    glow = glow.filter(ImageFilter.GaussianBlur(120 * SS // 2))
    img = Image.blend(img, Image.composite(glow, img, glow.convert("L")), 0.55)
    return img, ImageDraw.Draw(img)


def _s(*vals: float) -> list[int]:
    """Scale design-space coordinates (1000x624) to the supersampled canvas."""
    return [int(v * SS) for v in vals]


def _shadow(img: Image.Image, box: tuple[float, float, float, float]) -> Image.Image:
    """Blurred floor shadow ellipse under a subject."""
    sh = Image.new("L", img.size, 0)
    ImageDraw.Draw(sh).ellipse(_s(*box), fill=150)
    sh = sh.filter(ImageFilter.GaussianBlur(18 * SS))
    black = Image.new("RGB", img.size, (0, 0, 0))
    return Image.composite(black, img, sh)


def _finish(img: Image.Image, name: str) -> None:
    out = img.resize((W, H), Image.LANCZOS)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.save(OUT_DIR / name, "JPEG", quality=90, optimize=True)
    print(f"wrote {OUT_DIR / name}")


def draw_headphones() -> None:
    img, _ = _canvas()
    img = _shadow(img, (330, 520, 670, 570))
    d = ImageDraw.Draw(img)
    cx = 500
    # Headband: thick arc with an accent inner stripe.
    d.arc(_s(cx - 205, 70, cx + 205, 480), 190, 350, fill=BODY_LIGHT, width=46 * SS)
    d.arc(_s(cx - 186, 92, cx + 186, 460), 196, 344, fill=ACCENT, width=6 * SS)
    for side in (-1, 1):
        x = cx + side * 205
        # Yoke
        d.rounded_rectangle(_s(x - 16, 240, x + 16, 330), radius=10 * SS, fill=BODY_DARK)
        # Earcup shell + cushion + accent ring
        d.rounded_rectangle(_s(x - 78, 290, x + 78, 520), radius=70 * SS, fill=BODY)
        d.rounded_rectangle(_s(x - 60, 308, x + 60, 502), radius=56 * SS, outline=ACCENT, width=4 * SS)
        d.rounded_rectangle(_s(x - 40, 330, x + 40, 480), radius=38 * SS, fill=BODY_DARK)
    _finish(img, "headphones.jpg")


def draw_tws() -> None:
    img, _ = _canvas()
    img = _shadow(img, (300, 500, 720, 560))
    d = ImageDraw.Draw(img)
    # Charging case with open lid.
    d.rounded_rectangle(_s(340, 150, 660, 290), radius=60 * SS, fill=BODY_LIGHT)
    d.rounded_rectangle(_s(340, 300, 660, 500), radius=60 * SS, fill=BODY)
    d.line(_s(360, 300, 640, 300), fill=BODY_DARK, width=8 * SS)
    for i in range(3):  # charge LEDs
        x = 470 + i * 30
        d.ellipse(_s(x - 6, 455, x + 6, 467), fill=ACCENT if i < 2 else BODY_DARK)
    # Two earbuds in front of the case.
    # Tips point down-and-out so the buds read clearly against the case.
    for cx, flip in ((235, -1), (765, 1)):
        tip_x = cx + flip * 52
        d.ellipse(_s(tip_x - 30, 450, tip_x + 30, 506), fill=BODY_DARK)
        d.ellipse(_s(cx - 66, 370, cx + 66, 500), fill=BODY)
        d.ellipse(_s(cx - 44, 392, cx + 44, 478), outline=ACCENT, width=4 * SS)
    _finish(img, "tws.jpg")


def draw_speaker() -> None:
    img, _ = _canvas()
    img = _shadow(img, (220, 470, 780, 530))
    d = ImageDraw.Draw(img)
    # Horizontal capsule body.
    d.rounded_rectangle(_s(200, 210, 800, 470), radius=130 * SS, fill=BODY)
    # Grille: staggered dot pattern clipped to the body's flat section.
    for row in range(9):
        y = 238 + row * 26
        offset = 13 if row % 2 else 0
        for col in range(19):
            x = 300 + offset + col * 22
            if 300 <= x <= 700:
                d.ellipse(_s(x - 4, y - 4, x + 4, y + 4), fill=BODY_DARK)
    # End caps (passive radiators) with accent rim.
    for x in (250, 750):
        d.ellipse(_s(x - 34, 250, x + 34, 430), fill=BODY_DARK, outline=ACCENT, width=5 * SS)
    # Top control strip.
    d.rounded_rectangle(_s(440, 200, 560, 222), radius=10 * SS, fill=BODY_LIGHT)
    _finish(img, "speaker.jpg")


def draw_partybox() -> None:
    img, _ = _canvas()
    img = _shadow(img, (370, 560, 630, 610))
    d = ImageDraw.Draw(img)
    # Tall cabinet with handle.
    d.rounded_rectangle(_s(440, 30, 560, 70), radius=16 * SS, outline=BODY_LIGHT, width=12 * SS)
    d.rounded_rectangle(_s(370, 60, 630, 580), radius=34 * SS, fill=BODY)
    d.rounded_rectangle(_s(390, 80, 610, 120), radius=12 * SS, fill=BODY_LIGHT)
    for cy in (220, 440):
        # Glowing ring around each woofer.
        ring = Image.new("L", img.size, 0)
        ImageDraw.Draw(ring).ellipse(_s(400, cy - 100, 600, cy + 100), outline=255, width=22 * SS)
        ring = ring.filter(ImageFilter.GaussianBlur(10 * SS))
        img = Image.composite(Image.new("RGB", img.size, ACCENT), img, ring)
        d = ImageDraw.Draw(img)
        d.ellipse(_s(412, cy - 88, 588, cy + 88), outline=ACCENT, width=6 * SS)
        d.ellipse(_s(430, cy - 70, 570, cy + 70), fill=BODY_DARK)
        d.ellipse(_s(478, cy - 22, 522, cy + 22), fill=BODY_LIGHT)
    # Light bars at the sides.
    for x in (382, 618):
        for i in range(12):
            y = 150 + i * 30
            a = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(i * 0.8))
            col = tuple(int(c * a) for c in ACCENT)
            d.rounded_rectangle(_s(x - 3, y, x + 3, y + 16), radius=3 * SS, fill=col)
    _finish(img, "partybox.jpg")


def main() -> None:
    draw_headphones()
    draw_tws()
    draw_speaker()
    draw_partybox()


if __name__ == "__main__":
    main()
