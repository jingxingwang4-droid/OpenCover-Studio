"""Short, interruptible Qt animations. Only snapshots move, never the layout."""

from __future__ import annotations

import os

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QFrame,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QWidget,
)


def motion_enabled() -> bool:
    override = os.getenv("OPENCOVER_ANIMATIONS")
    if override is not None:
        return override != "0"
    app = QApplication.instance()
    return bool(
        app
        and app.platformName() != "offscreen"
        and app.style().styleHint(QStyle.StyleHint.SH_Widget_Animate)
    )


def spring(t: float) -> float:
    # A quick settle with a small overshoot.
    x = min(1.0, max(0.0, t)) - 1
    return 1 + x * x * (2.08 * x + 1.08)


class ActionButton(QPushButton):
    """Compress on press, then release like a spring inside the original hit area."""

    def __init__(self, text):
        super().__init__(text)
        self._pressure = 0.0
        self._release = None
        self.pressed.connect(self._press)
        self.released.connect(self._bounce)

    def _press(self):
        if motion_enabled():
            if self._release:
                self._release.stop()
            self._pressure = 1.0
            self.update()

    def _bounce(self):
        if not self._pressure:
            return
        if self._release is None:
            self._release = QVariantAnimation(self)
            self._release.setDuration(290)
            self._release.setStartValue(0.0)
            self._release.setEndValue(1.0)
            self._release.valueChanged.connect(self._tick)
        self._release.start()

    def _tick(self, t):
        self._pressure = 1 - spring(t)
        self.update()

    def paintEvent(self, event):
        if not self._pressure and self.objectName() != "Primary":
            return super().paintEvent(event)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        with QStylePainter(self) as p:
            center = self.rect().center()
            p.translate(center)
            p.scale(1 - 0.038 * self._pressure, 1 - 0.092 * self._pressure)
            p.translate(-center)
            p.drawControl(QStyle.ControlElement.CE_PushButton, opt)
            if self.objectName() == "Primary" and self.isEnabled():
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
                shine = QLinearGradient(box.topLeft(), box.bottomLeft())
                shine.setColorAt(0, QColor(201, 237, 255, 82 if self.underMouse() else 55))
                shine.setColorAt(0.52, QColor(164, 207, 255, 0))
                shine.setColorAt(1, QColor(31, 24, 158, 39))
                p.setPen(QColor(230, 247, 255, 79))
                p.setBrush(shine)
                p.drawRoundedRect(box, 7, 7)


class PageTransition(QWidget):
    """Fan in visible cards while the previous page slides out, then drop both grabs."""

    def __init__(self, stack):
        super().__init__(stack)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self.timeline = QVariantAnimation(self)
        self.timeline.setDuration(430)
        self.timeline.setStartValue(0.0)
        self.timeline.setEndValue(1.0)
        self.timeline.valueChanged.connect(self._tick)
        self.timeline.finished.connect(self.cancel)
        self.cards = []
        self.t = 0.0
        self.before = self.after = self.base = None
        stack.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Hide):
            self.cancel()
        return False

    def cancel(self):
        self.timeline.stop()
        self.hide()
        self.before = self.after = self.base = None
        self.cards.clear()

    def switch(self, page):
        stack = self.parentWidget()
        prev = stack.currentWidget()
        if prev is page:
            return
        self.cancel()
        if not stack.isVisible() or not motion_enabled():
            stack.setCurrentWidget(page)
            return
        self.direction = 1 if stack.indexOf(page) > stack.currentIndex() else -1
        before = prev.grab()
        stack.setCurrentWidget(page)
        # On first show Qt can still reserve space for an unneeded scrollbar.
        # Settle only the relevant viewport layouts before photographing the cards.
        for area in [page, *page.findChildren(QAbstractScrollArea)]:
            QCoreApplication.sendPostedEvents(area, QEvent.Type.LayoutRequest)
        after = page.grab()
        if before.isNull() or after.isNull() or prev.size() != page.size():
            return
        self.before, self.after = before, after
        self.setGeometry(page.geometry())
        mask = QPainterPath()
        for panel in page.findChildren(QFrame, "Panel"):
            if not panel.isVisibleTo(page):
                continue
            visible = panel.visibleRegion().boundingRect().intersected(panel.rect())
            if visible.height() < panel.height() - 3 or visible.width() < 0.90 * panel.width():
                continue
            rect = QRectF(panel.mapTo(page, visible.topLeft()), visible.size())
            if not self.rect().contains(rect.toRect()) or len(self.cards) == 9:
                continue
            self.cards.append(rect)
            mask.addRoundedRect(rect, 14, 14)
        self.cards.sort(key=lambda r: (r.y(), r.x()))
        self.base = after.copy() if self.cards else after
        if self.cards:
            with QPainter(self.base) as p:
                p.setClipPath(mask)
                p.translate(page.body.mapTo(page, QPoint()))
                page.body.paint_scene(p)
        self.t = 0.0
        self.raise_()
        self.show()
        self.timeline.start()

    def _tick(self, t):
        self.t = t
        self.update()

    def paintEvent(self, event):
        if self.base is None:
            return
        with QPainter(self) as p:
            p.setRenderHints(
                QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing
            )
            t = self.t
            slide = (1 - min(t / 0.68, 1)) ** 3
            p.fillRect(self.rect(), QColor("#E8EFFF"))
            p.save()
            p.translate(0.0, self.direction * 28 * slide)
            p.drawPixmap(0, 0, self.base)
            dpr = self.after.devicePixelRatio()
            for i, rect in enumerate(self.cards):
                u = min(1.0, max(0.0, (t - min(0.36, i * 0.085)) / 0.64))
                if u <= 0:
                    continue
                d = 1 - spring(u)
                rise = min(170.0, 18 + (rect.y() - self.cards[0].y()) * 0.56)
                width, height = rect.width(), rect.height()
                dst = rect.adjusted(
                    width * 0.048 * d, height * 0.047 * d, -width * 0.048 * d, -height * 0.047 * d
                )
                dst.translate(0.0, -rise * d)
                src = QRectF(rect.x() * dpr, rect.y() * dpr, width * dpr, height * dpr)
                p.save()
                p.setOpacity(min(1.0, 3.6 * u))
                path = QPainterPath()
                path.addRoundedRect(dst, 14, 14)
                p.setClipPath(path)
                p.drawPixmap(dst, self.after, src)
                p.restore()
            p.restore()
            if t < 0.45:
                x = t / 0.45
                p.setOpacity(1 - x * x * (3 - 2 * x))
                p.drawPixmap(0, round(-self.direction * 26 * x * x), self.before)
