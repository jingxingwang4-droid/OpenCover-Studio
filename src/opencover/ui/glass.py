"""Frost only the scene layer. All controls remain native and fully opaque."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame

from .motion import motion_enabled


def frost(source: QPixmap) -> QPixmap:
    """Make one downsampled, Gaussian-filtered copy when a page receives its artwork."""
    if source.isNull():
        return QPixmap()
    from PIL import Image, ImageFilter

    image = source.scaledToWidth(560, Qt.TransformationMode.SmoothTransformation).toImage()
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    size = image.width(), image.height()
    small = Image.frombytes("RGBA", size, bytes(image.constBits()))
    pixels = small.filter(ImageFilter.GaussianBlur(6.5)).tobytes()
    return QPixmap.fromImage(
        QImage(pixels, *size, 4 * size[0], QImage.Format.Format_RGBA8888).copy()
    )


class GlassPanel(QFrame):
    """A refractive edge over the diffused artwork with a cursor-following glint."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._light = None

    def event(self, event):
        if event.type() in (QEvent.Type.HoverMove, QEvent.Type.HoverEnter):
            if motion_enabled():
                point = event.position()
                if self._light is None or (point - self._light).manhattanLength() > 5.0:
                    self._light = point
                    self.update()
        elif event.type() == QEvent.Type.HoverLeave:
            self._light = None
            self.update()
        return super().event(event)

    def paintEvent(self, event):
        surface = self.parentWidget()
        while surface is not None and surface.objectName() != "ContentPage":
            surface = surface.parentWidget()
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        with QPainter(self) as p:
            p.setRenderHints(
                QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
            )
            p.fillPath(path.translated(0, 1), QColor(40, 65, 116, 33))
            p.setClipPath(path)
            if surface is not None and hasattr(surface, "paint_scene") and not surface.art.isNull():
                origin = self.mapTo(surface, QPoint())
                p.save()
                center = rect.center()
                p.translate(center)
                p.scale(1.026, 1.026)
                p.translate(-center)
                p.translate(-origin)
                surface.paint_scene(p, diffuse=True)
                p.restore()
            else:
                p.fillPath(path, QColor("#F1F5FF"))
            frost_tint = QLinearGradient(rect.topLeft(), rect.bottomRight())
            frost_tint.setColorAt(0, QColor(255, 255, 255, 232))
            frost_tint.setColorAt(0.48, QColor(250, 253, 255, 213))
            frost_tint.setColorAt(1, QColor(245, 250, 255, 191))
            p.fillPath(path, frost_tint)
            if self._light is not None:
                light = QRadialGradient(self._light, 175.0)
                light.setColorAt(0, QColor(255, 255, 255, 112))
                light.setColorAt(0.58, QColor(224, 246, 255, 54))
                light.setColorAt(1, QColor(224, 246, 255, 0))
                p.fillPath(path, light)
            p.setClipping(False)
            edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge.setColorAt(0, QColor(255, 255, 255, 252))
            edge.setColorAt(0.18, QColor(255, 255, 255, 119))
            edge.setColorAt(0.86, QColor(248, 255, 255, 178))
            edge.setColorAt(1, QColor(113, 148, 205, 72))
            p.strokePath(path, QPen(edge, 1.45))
            if self._light is not None:
                glint = QRadialGradient(self._light, 125.0)
                glint.setColorAt(0, QColor(124, 194, 255, 243))
                glint.setColorAt(0.5, QColor(255, 255, 255, 231))
                glint.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.strokePath(path, QPen(glint, 2.0))
