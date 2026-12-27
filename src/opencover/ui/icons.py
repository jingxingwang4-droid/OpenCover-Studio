"""Stroke icons for the desktop controls. Render at high DPI and preserve a single stroke weight."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

INK = "#202941"
ACCENT = "#385ADD"
MUTED = "#64728B"
ICONS = {
    "brand": "M2 10v4 M6 6v12 M10 3v18 M14 7v10 M18 5v14 M22 10v4",
    "home": "M3 10 12 3l9 7v9q0 2-2 2h-5v-7h-4v7H5q-2 0-2-2z",
    "mic": "M9 5a3 3 0 1 1 6 0v7a3 3 0 0 1-6 0z M5 10v2a7 7 0 0 0 14 0v-2 M12 19v3 M9 22h6",
    "lyrics": "M13 5 17 1l5 5-4 4M13 5l-9 9-2 7 7-2 9-9z M3 15l5 5 M14 21h8",
    "voices": "M2 9v6M6 5v14M10 2v20M14 7v10M18 4v16M22 9v6",
    "training": "M12 2l10 5.5-10 5.6L2 7.5z M2 12l10 5.5L22 12M2 16.5l10 5.5 10-5.5",
    "history": "M3 5v5h5 M3 10a9.3 9.3 0 1 1 1.1 7 M12 6v6l4 2",
    "boxes": "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "settings": "M3 6h5M14 6h7M3 18h10M19 18h2M3 12h1M10 12h11 M8 6a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M4 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M13 18a3 3 0 1 0 6 0 3 3 0 1 0-6 0",
    "chip": "M4 5q0-1 1-1h14q1 0 1 1v14q0 1-1 1H5q-1 0-1-1zM9 9h6v6H9zM9 1v3M15 1v3M20 9h3M20 15h3M9 20v3M15 20v3M1 9h3M1 15h3",
    "arrow": "M4 12h16M14 6l6 6-6 6",
    "chevron": "M9 6l6 6-6 6",
    "down": "M6 9l6 6 6-6",
    "minus": "M5 12h14",
    "plus": "M5 12h14M12 5v14",
    "close": "M5 5l14 14M19 5 5 19",
    "play": "M7 4 20 12 7 20z",
    "pause": "M8 5v14M16 5v14",
    "volume": "M3 9h4l5-5v16l-5-5H3z M15 9q3 3 0 6M18 6q6 6 0 12",
    "upload": "M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4 M12 3v12 M6.5 8.5 12 3l5.5 5.5",
    "save": "M3 15v4q0 2 2 2h14q2 0 2-2v-4 M12 3v13 M7 11l5 5 5-5",
    "track": "M10 18V5l11-2v13 M10 8l11-2 M10 18a3.6 3.2 0 1 1-7.2 0 3.6 3.2 0 1 1 7.2 0 M21 16a3.6 3.2 0 1 1-7.2 0 3.6 3.2 0 1 1 7.2 0",
    "folder": "M2 6q0-2 2-2h5l2 3h9q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20",
    "file": "M5 2h9l5 5v15H5zM13 2v6h6M9 12h6M9 16h5",
    "disc": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0 M5.5 12q.4-5 6.5-6.5M18.5 12q-.4 5-6.5 6.5",
    "check": "M4 12l5 5L20 6",
    "repeat": "M20 9V4m0 5h-5m5 0A9 9 0 1 0 21 15",
    "swap": "M3 7h17l-4-4M21 17H4l4 4",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
    "stop": "M5 5h14v14H5z",
    "copy": "M8 8h12v13H8z M4 16H3V3h12v1",
    "clock": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 6v6l4 3",
    "headphones": "M3 16v-5a9 9 0 0 1 18 0v5 M3 13h4v8H5q-2 0-2-2z M21 13h-4v8h2q2 0 2-2z",
    "dots": "M4 12h.3 M12 12h.3 M20 12h.3",
    "info": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v6M12 7h.05",
}


@lru_cache(maxsize=240)
def glyph(name: str, color: str = MUTED, size: int = 18) -> QPixmap:
    width = {"brand": 2.6, "dots": 3.4, "pause": 3.6}.get(name, 1.8)
    fill = color if name in {"play", "stop"} else "none"
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" '
        f'fill="{fill}" d="{ICONS[name]}"/></svg>'
    )
    pixmap = QPixmap(size * 3, size * 3)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(3.0)
    return pixmap


def icon(name: str, color: str = MUTED, size: int = 18) -> QIcon:
    return QIcon(glyph(name, color, size))
