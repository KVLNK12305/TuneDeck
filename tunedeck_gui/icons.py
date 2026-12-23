"""
Crisp HiDPI QPainter Vector Icon Engine & Mini EQ Curve Renderer for TuneDeck.

Guarantees sharp, Caelestia-themed icons everywhere (popover chips, sliders,
customize picker, and StatusNotifier/DBusMenu tray menus) without depending on
Nerd Font PUA glyphs that may fail to render cleanly in headless or Qt menus.
"""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from .theme import COLOR_JBL_ORANGE

# Built-in icon keys shown in the inline Icon Customizer
ICON_CATALOG: list[tuple[str, str]] = [
    ("bolt", "Focus"),
    ("chat", "Chat"),
    ("volume", "Volume"),
    ("anc", "ANC"),
    ("ambient", "Ambient"),
    ("talkthru", "TalkThru"),
    ("headphones", "Headset"),
    ("music", "Music"),
    ("moon", "Night"),
    ("flame", "Bass"),
    ("sparkles", "Magic"),
    ("sliders", "EQ"),
    ("shield", "Shield"),
    ("health", "Health"),
    ("lua", "Lua"),
    ("mixer", "Mixer"),
]

_KNOWN_KEYS = {k for k, _ in ICON_CATALOG} | {
    "off", "mute", "customize", "drag", "refresh", "close",
    "settings", "log", "eye", "eye_off", "check", "power",
    "battery", "arrow_right", "arrow_left", "bluetooth",
}

# Heuristic fallback mapping for empty or legacy icons in older init.lua files
_ACTION_ICON_HINTS = {
    "focus": "bolt",
    "anc": "anc",
    "chat": "chat",
    "talk": "talkthru",
    "ambient": "ambient",
    "vol": "volume",
    "cap": "shield",
    "bass": "flame",
    "night": "moon",
    "music": "music",
}


def resolve_icon_key(raw_icon: str = "", action_id: str = "", label: str = "") -> str:
    """Resolve an icon specification to a built-in vector icon key or custom glyph."""
    clean = (raw_icon or "").strip()
    if clean and (clean.lower() in _KNOWN_KEYS or len(clean) <= 4):
        if clean.lower() in _KNOWN_KEYS:
            return clean.lower()
        return clean
    haystack = f"{action_id} {label}".lower()
    for substr, key in _ACTION_ICON_HINTS.items():
        if substr in haystack:
            return key
    return "sparkles"


def _draw_vector_icon(p: QPainter, key: str, s: float, col: QColor) -> None:
    """Paint a clean geometric vector icon inside [0..s, 0..s]."""
    pen = QPen(col, max(1.4, s * 0.088), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if key in ("anc", "shield"):
        path = QPainterPath()
        path.moveTo(s * 0.5, s * 0.14)
        path.lineTo(s * 0.80, s * 0.27)
        path.quadTo(s * 0.80, s * 0.62, s * 0.50, s * 0.86)
        path.quadTo(s * 0.20, s * 0.62, s * 0.20, s * 0.27)
        path.closeSubpath()
        p.drawPath(path)
        if key == "anc":
            # Inner quiet check / arc
            p.drawArc(QRectF(s * 0.36, s * 0.36, s * 0.28, s * 0.28), 30 * 16, 120 * 16)
            p.drawPoint(QPointF(s * 0.50, s * 0.57))
        else:
            p.drawLine(QPointF(s * 0.38, s * 0.51), QPointF(s * 0.47, s * 0.61))
            p.drawLine(QPointF(s * 0.47, s * 0.61), QPointF(s * 0.64, s * 0.40))

    elif key == "ambient":
        # Center ripple dot + expanding acoustic rings
        p.setBrush(QBrush(col))
        p.drawEllipse(QPointF(s * 0.50, s * 0.50), s * 0.09, s * 0.09)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(s * 0.28, s * 0.28, s * 0.44, s * 0.44), 35 * 16, 110 * 16)
        p.drawArc(QRectF(s * 0.28, s * 0.28, s * 0.44, s * 0.44), 215 * 16, 110 * 16)
        p.drawArc(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72), 40 * 16, 100 * 16)
        p.drawArc(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72), 220 * 16, 100 * 16)

    elif key in ("talkthru", "chat"):
        # Speech bubble + voice wave lines inside
        path = QPainterPath()
        path.addRoundedRect(QRectF(s * 0.16, s * 0.20, s * 0.68, s * 0.48), s * 0.14, s * 0.14)
        p.drawPath(path)
        # Bubble tail
        p.drawLine(QPointF(s * 0.32, s * 0.68), QPointF(s * 0.24, s * 0.82))
        p.drawLine(QPointF(s * 0.24, s * 0.82), QPointF(s * 0.44, s * 0.68))
        # Voice bars
        p.drawLine(QPointF(s * 0.36, s * 0.40), QPointF(s * 0.36, s * 0.48))
        p.drawLine(QPointF(s * 0.50, s * 0.34), QPointF(s * 0.50, s * 0.54))
        p.drawLine(QPointF(s * 0.64, s * 0.39), QPointF(s * 0.64, s * 0.49))

    elif key in ("off", "mute"):
        # Circle with subtle diagonal slash
        p.drawEllipse(QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60))
        p.drawLine(QPointF(s * 0.31, s * 0.69), QPointF(s * 0.69, s * 0.31))

    elif key == "bolt":
        path = QPainterPath()
        path.moveTo(s * 0.56, s * 0.14)
        path.lineTo(s * 0.28, s * 0.53)
        path.lineTo(s * 0.50, s * 0.53)
        path.lineTo(s * 0.43, s * 0.86)
        path.lineTo(s * 0.73, s * 0.46)
        path.lineTo(s * 0.51, s * 0.46)
        path.closeSubpath()
        fill_col = QColor(col)
        fill_col.setAlpha(60)
        p.setBrush(QBrush(fill_col))
        p.drawPath(path)

    elif key == "volume":
        # Speaker cone + 2 arcs
        cone = QPainterPath()
        cone.moveTo(s * 0.18, s * 0.40)
        cone.lineTo(s * 0.32, s * 0.40)
        cone.lineTo(s * 0.50, s * 0.24)
        cone.lineTo(s * 0.50, s * 0.76)
        cone.lineTo(s * 0.32, s * 0.60)
        cone.lineTo(s * 0.18, s * 0.60)
        cone.closeSubpath()
        p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 65)))
        p.drawPath(cone)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(s * 0.50, s * 0.34, s * 0.20, s * 0.32), -55 * 16, 110 * 16)
        p.drawArc(QRectF(s * 0.52, s * 0.22, s * 0.32, s * 0.56), -55 * 16, 110 * 16)

    elif key in ("eq", "sliders", "mixer"):
        xs = (s * 0.26, s * 0.50, s * 0.74)
        knobs = (0.34, 0.64, 0.42)
        for x, ky in zip(xs, knobs):
            p.drawLine(QPointF(x, s * 0.20), QPointF(x, s * 0.80))
            p.setBrush(QBrush(col))
            p.drawEllipse(QPointF(x, s * ky), s * 0.08, s * 0.08)
            p.setBrush(Qt.BrushStyle.NoBrush)

    elif key == "headphones":
        p.drawArc(QRectF(s * 0.20, s * 0.18, s * 0.60, s * 0.56), 0, 180 * 16)
        p.setBrush(QBrush(col))
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.46, s * 0.16, s * 0.30), s * 0.06, s * 0.06)
        p.drawRoundedRect(QRectF(s * 0.68, s * 0.46, s * 0.16, s * 0.30), s * 0.06, s * 0.06)

    elif key == "health":
        # Rounded battery outline + pulse ECG wave
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.30, s * 0.62, s * 0.42), s * 0.08, s * 0.08)
        p.drawLine(QPointF(s * 0.82, s * 0.43), QPointF(s * 0.82, s * 0.59))
        pulse = QPainterPath()
        pulse.moveTo(s * 0.24, s * 0.52)
        pulse.lineTo(s * 0.36, s * 0.52)
        pulse.lineTo(s * 0.43, s * 0.38)
        pulse.lineTo(s * 0.51, s * 0.64)
        pulse.lineTo(s * 0.58, s * 0.52)
        pulse.lineTo(s * 0.70, s * 0.52)
        p.drawPath(pulse)

    elif key == "lua":
        # Iconic Lua planet + orbiting moon dot
        p.drawEllipse(QRectF(s * 0.22, s * 0.24, s * 0.54, s * 0.54))
        p.setBrush(QBrush(col))
        p.drawEllipse(QPointF(s * 0.56, s * 0.40), s * 0.09, s * 0.09)
        p.drawEllipse(QPointF(s * 0.77, s * 0.23), s * 0.075, s * 0.075)

    elif key == "customize":
        # Pencil / stylus diagonal edit glyph
        p.drawLine(QPointF(s * 0.24, s * 0.76), QPointF(s * 0.68, s * 0.32))
        p.drawLine(QPointF(s * 0.58, s * 0.22), QPointF(s * 0.78, s * 0.42))
        p.drawLine(QPointF(s * 0.20, s * 0.80), QPointF(s * 0.32, s * 0.77))
        p.drawLine(QPointF(s * 0.20, s * 0.80), QPointF(s * 0.23, s * 0.68))

    elif key == "drag":
        # Six-dot grip handle
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(col))
        r = max(1.3, s * 0.065)
        for row in (0.28, 0.50, 0.72):
            p.drawEllipse(QPointF(s * 0.37, s * row), r, r)
            p.drawEllipse(QPointF(s * 0.63, s * row), r, r)

    elif key == "refresh":
        p.drawArc(QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60), 35 * 16, 285 * 16)
        p.drawLine(QPointF(s * 0.74, s * 0.22), QPointF(s * 0.77, s * 0.38))
        p.drawLine(QPointF(s * 0.77, s * 0.38), QPointF(s * 0.61, s * 0.35))

    elif key == "close":
        p.drawLine(QPointF(s * 0.28, s * 0.28), QPointF(s * 0.72, s * 0.72))
        p.drawLine(QPointF(s * 0.72, s * 0.28), QPointF(s * 0.28, s * 0.72))

    elif key == "moon":
        path = QPainterPath()
        path.moveTo(s * 0.60, s * 0.18)
        path.cubicTo(s * 0.26, s * 0.20, s * 0.18, s * 0.66, s * 0.52, s * 0.80)
        path.cubicTo(s * 0.70, s * 0.84, s * 0.82, s * 0.68, s * 0.80, s * 0.62)
        path.cubicTo(s * 0.56, s * 0.68, s * 0.44, s * 0.46, s * 0.60, s * 0.18)
        p.drawPath(path)

    elif key == "music":
        p.drawLine(QPointF(s * 0.36, s * 0.68), QPointF(s * 0.36, s * 0.26))
        p.drawLine(QPointF(s * 0.70, s * 0.62), QPointF(s * 0.70, s * 0.20))
        p.drawLine(QPointF(s * 0.36, s * 0.26), QPointF(s * 0.70, s * 0.20))
        p.setBrush(QBrush(col))
        p.drawEllipse(QPointF(s * 0.28, s * 0.70), s * 0.09, s * 0.07)
        p.drawEllipse(QPointF(s * 0.62, s * 0.64), s * 0.09, s * 0.07)

    elif key == "flame":
        path = QPainterPath()
        path.moveTo(s * 0.52, s * 0.14)
        path.cubicTo(s * 0.82, s * 0.42, s * 0.78, s * 0.84, s * 0.50, s * 0.84)
        path.cubicTo(s * 0.22, s * 0.84, s * 0.18, s * 0.46, s * 0.42, s * 0.32)
        path.cubicTo(s * 0.44, s * 0.44, s * 0.54, s * 0.42, s * 0.52, s * 0.14)
        p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 55)))
        p.drawPath(path)

    elif key == "sparkles":
        star = QPainterPath()
        cx, cy, r1, r2 = s * 0.50, s * 0.50, s * 0.32, s * 0.09
        for i in range(8):
            ang = i * math.pi / 4.0
            r = r1 if i % 2 == 0 else r2
            pt = QPointF(cx + math.cos(ang) * r, cy + math.sin(ang) * r)
            if i == 0:
                star.moveTo(pt)
            else:
                star.lineTo(pt)
        star.closeSubpath()
        p.setBrush(QBrush(QColor(col.red(), col.green(), col.blue(), 60)))
        p.drawPath(star)

    elif key == "log":
        for y in (0.28, 0.48, 0.68):
            p.drawLine(QPointF(s * 0.22, s * y), QPointF(s * 0.78, s * y))

    elif key in ("eye", "eye_off"):
        p.drawArc(QRectF(s * 0.18, s * 0.26, s * 0.64, s * 0.48), 0, 360 * 16)
        p.setBrush(QBrush(col))
        p.drawEllipse(QPointF(s * 0.50, s * 0.50), s * 0.10, s * 0.10)
        if key == "eye_off":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(QPointF(s * 0.22, s * 0.76), QPointF(s * 0.78, s * 0.24))

    elif key == "check":
        p.drawLine(QPointF(s * 0.24, s * 0.52), QPointF(s * 0.44, s * 0.72))
        p.drawLine(QPointF(s * 0.44, s * 0.72), QPointF(s * 0.78, s * 0.30))

    elif key == "power":
        p.drawArc(QRectF(s * 0.22, s * 0.24, s * 0.56, s * 0.56), 125 * 16, 290 * 16)
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.50, s * 0.48))

    elif key == "settings":
        p.drawEllipse(QRectF(s * 0.34, s * 0.34, s * 0.32, s * 0.32))
        for i in range(6):
            ang = i * math.pi / 3.0
            p.drawLine(
                QPointF(s * 0.5 + math.cos(ang) * s * 0.22, s * 0.5 + math.sin(ang) * s * 0.22),
                QPointF(s * 0.5 + math.cos(ang) * s * 0.34, s * 0.5 + math.sin(ang) * s * 0.34),
            )

    elif key == "battery":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.28, s * 0.62, s * 0.44), s * 0.08, s * 0.08)
        p.drawLine(QPointF(s * 0.83, s * 0.42), QPointF(s * 0.83, s * 0.58))
        p.setBrush(QBrush(col))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s * 0.23, s * 0.35, s * 0.42, s * 0.30), s * 0.04, s * 0.04)

    elif key == "arrow_right":
        p.drawLine(QPointF(s * 0.24, s * 0.50), QPointF(s * 0.74, s * 0.50))
        p.drawLine(QPointF(s * 0.54, s * 0.30), QPointF(s * 0.76, s * 0.50))
        p.drawLine(QPointF(s * 0.54, s * 0.70), QPointF(s * 0.76, s * 0.50))

    elif key == "arrow_left":
        p.drawLine(QPointF(s * 0.76, s * 0.50), QPointF(s * 0.26, s * 0.50))
        p.drawLine(QPointF(s * 0.46, s * 0.30), QPointF(s * 0.24, s * 0.50))
        p.drawLine(QPointF(s * 0.46, s * 0.70), QPointF(s * 0.24, s * 0.50))

    elif key == "bluetooth":
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.70, s * 0.34))
        p.drawLine(QPointF(s * 0.70, s * 0.34), QPointF(s * 0.32, s * 0.64))
        p.drawLine(QPointF(s * 0.32, s * 0.36), QPointF(s * 0.70, s * 0.66))
        p.drawLine(QPointF(s * 0.70, s * 0.66), QPointF(s * 0.50, s * 0.84))

    else:
        # Custom Unicode glyph / emoji fallback
        font = QFont()
        font.setPixelSize(int(s * 0.62))
        p.setFont(font)
        p.drawText(QRectF(0, 0, s, s), Qt.AlignmentFlag.AlignCenter, key)


def render_icon_pixmap(
    name_or_glyph: str,
    size: int = 24,
    color_hex: str = "#FFFFFF",
    dpr: float = 2.0,
) -> QPixmap:
    """Render a crisp HiDPI vector QPixmap tinted to color_hex."""
    px = int(round(size * dpr))
    pm = QPixmap(px, px)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    key = resolve_icon_key(name_or_glyph)
    _draw_vector_icon(p, key, float(size), QColor(color_hex))
    p.end()
    return pm


def get_qicon(name_or_glyph: str, size: int = 22, color_hex: str = "#E4E1E7") -> QIcon:
    """Return a crisp QIcon (ideal for tray context menus & buttons)."""
    return QIcon(render_icon_pixmap(name_or_glyph, size=size, color_hex=color_hex))


def render_mini_eq_pixmap(
    bands: list[int],
    width: int = 54,
    height: int = 20,
    accent_hex: str = "#BAC3FF",
    dpr: float = 2.0,
) -> QPixmap:
    """Paint a smooth mini Catmull-Rom spline curve preview for an EQ preset."""
    pm = QPixmap(int(width * dpr), int(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    if len(bands) < 2:
        return pm

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    accent = QColor(accent_hex)

    # Zero-dB center guide
    guide_col = QColor(accent)
    guide_col.setAlpha(45)
    p.setPen(QPen(guide_col, 1.0, Qt.PenStyle.DotLine))
    p.drawLine(2, int(height / 2), width - 2, int(height / 2))

    margin_x = 3.0
    step_x = (width - margin_x * 2) / (len(bands) - 1)
    pts: list[QPointF] = []
    for i, g in enumerate(bands):
        x = margin_x + i * step_x
        norm = max(0.0, min(1.0, (g + 12.0) / 24.0))
        y = (height - 3.0) - norm * (height - 6.0)
        pts.append(QPointF(x, y))

    path = QPainterPath()
    path.moveTo(pts[0])
    for i in range(len(pts) - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(len(pts) - 1, i + 2)]
        c1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6.0, p1.y() + (p2.y() - p0.y()) / 6.0)
        c2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6.0, p2.y() - (p3.y() - p1.y()) / 6.0)
        path.cubicTo(c1, c2, p2)

    pen = QPen(accent, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.strokePath(path, pen)
    p.end()
    return pm


def render_mini_eq_icon(bands: list[int], accent_hex: str = "#BAC3FF") -> QIcon:
    """Return a QIcon rendering the EQ preset spline thumbnail."""
    return QIcon(render_mini_eq_pixmap(bands, width=28, height=18, accent_hex=accent_hex))


def create_app_icon() -> QIcon:
    """TuneDeck's window/taskbar icon: the bundled logo, or a painted fallback."""
    logo_path = Path(__file__).resolve().parent / "assets" / "logo.png"
    if logo_path.is_file():
        icon = QIcon(str(logo_path))
        if not icon.isNull():
            return icon

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(COLOR_JBL_ORANGE))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 16, 16)
    painter.setPen(QPen(QColor("#FFFFFF"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawArc(16, 14, 32, 32, 0, 180 * 16)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(14, 28, 8, 16, 4, 4)
    painter.drawRoundedRect(42, 28, 8, 16, 4, 4)
    painter.end()
    return QIcon(pix)
