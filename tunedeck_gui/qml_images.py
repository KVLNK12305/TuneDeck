"""QML image provider for TuneDeck's painted vector icons.

QML asks for `image://icon/<key>/<RRGGBB>`; the icon is painted by
tunedeck_gui.icons at the requested size, so icons stay sharp at any DPI and
match the tray menu exactly.
"""

from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtQuick import QQuickImageProvider

from .icons import render_icon_pixmap


class IconImageProvider(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.ImageType.Pixmap)

    def requestPixmap(self, icon_id: str, size: QSize, requested: QSize) -> QPixmap:
        key, _, color = icon_id.partition("/")
        color = "#" + (color.split("?")[0] or "FFFFFF").lstrip("#")
        px = requested.width() if requested.width() > 0 else 24
        screen = QGuiApplication.primaryScreen()
        dpr = max(1.0, screen.devicePixelRatio()) if screen else 2.0
        pm = render_icon_pixmap(key, size=px, color_hex=color, dpr=dpr)
        size.setWidth(px)
        size.setHeight(px)
        return pm
