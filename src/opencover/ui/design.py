"""Small layout and artwork primitives shared by the desktop workspaces."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from .glass import GlassPanel, frost
from .icons import ACCENT, MUTED, glyph, icon
from .motion import ActionButton

CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def label(text="", role="", *, wrap=False):
    v = QLabel(text)
    v.setTextFormat(Qt.TextFormat.PlainText)
    v.setObjectName(role)
    v.setWordWrap(wrap)
    if wrap:
        v.setMinimumWidth(0)
    return v


def button(text, symbol=None, role="", callback=None, *, hint=None, size=16):
    b = ActionButton(text)
    b.setObjectName(role)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if symbol:
        color = "#FFFFFF" if role == "Primary" else (ACCENT if role in {"Link", "Quiet"} else MUTED)
        b.setIcon(icon(symbol, color, size))
        b.setIconSize(QSize(size, size))
    if callback is not None:
        b.clicked.connect(callback)
    if hint:
        b.setToolTip(hint)
        b.setAccessibleName(hint)
    return b


def icon_button(symbol, hint, callback=None, *, role="Ghost", side=34, size=17):
    b = button("", symbol, role, callback, hint=hint, size=size)
    b.setStyleSheet("padding:0; min-height:0px;")
    b.setFixedSize(side, side)
    return b


def badge(symbol, size=18, color=MUTED, side=0):
    view = label()
    view.setAlignment(CENTER)
    if side:
        view.setFixedSize(side, side)
        view.setObjectName("ArtIcon")
    view.setPixmap(glyph(symbol, color, size))
    return view


def hbox(gap=10):
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    return row


def vbox(gap=6):
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(gap)
    return col


def panel(padding=18, gap=12, *, role="Panel", horizontal=False):
    area = GlassPanel() if role == "Panel" else QFrame()
    area.setObjectName(role)
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(area)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(gap)
    return area, layout


def divider():
    rule = QFrame()
    rule.setObjectName("Rule")
    return rule


def section(title, *, index=None, symbol=None, action=None):
    row = hbox(9)
    if index:
        number = label(str(index), "Number")
        number.setAlignment(CENTER)
        row.addWidget(number)
    if symbol:
        row.addWidget(badge(symbol, 18, ACCENT))
    row.addWidget(label(title, "CardTitle"))
    row.addStretch(1)
    if action is not None:
        row.addWidget(action)
    return row


def field(name, widget):
    group = vbox()
    title = label(name, "Field")
    title.setBuddy(widget)
    widget.setAccessibleName(name)
    group.addWidget(title)
    group.addWidget(widget)
    return group


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def refresh_style(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class ShortLabel(QLabel):
    """Elide paths and model names at paint time without growing the page."""

    def __init__(self, text="", role=""):
        super().__init__(text)
        self.setObjectName(role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def paintEvent(self, event):
        if not self.text():
            return
        p = QPainter(self)
        rect = self.contentsRect()
        display = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, rect.width()
        )
        p.setPen(self.palette().windowText().color())
        p.drawText(rect, LEFT, display)
        p.end()

    def enterEvent(self, event):
        if self.fontMetrics().horizontalAdvance(self.text()) > self.width():
            self.setToolTip(self.text())
        else:
            self.setToolTip("")
        super().enterEvent(event)


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(78)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QComboBox::down-arrow { image: none; border: none; }")
        self.currentTextChanged.connect(self.setToolTip)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.drawPixmap(self.width() - 20, (self.height() - 14) // 2, glyph("down", MUTED, 14))
        painter.end()

    def wheelEvent(self, event):
        if self.hasFocus() and self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()


def recipe_table(table: QTableWidget, row_height=46):
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.horizontalHeader().setDefaultAlignment(LEFT)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setMinimumSectionSize(34)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)


class Page(QScrollArea):
    """Keep the important controls reachable when scaling down or increasing text size."""

    def __init__(self, title="", description="", action=None):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body = PageSurface()
        self.body.setObjectName("ContentPage")
        self.setWidget(self.body)
        self.column = QVBoxLayout(self.body)
        self.column.setContentsMargins(26, 20, 26, 22)
        self.column.setSpacing(15)
        self.header = hbox()
        if title:
            titles = vbox(3)
            titles.addWidget(label(title, "Title"))
            if description:
                titles.addWidget(label(description, "Muted", wrap=True))
            self.header.addLayout(titles, 1)
            if action is not None:
                self.header.addWidget(action)
            self.column.addLayout(self.header)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        small = self.width() < 820
        x = 16 if small else 26
        compact = self.height() < 690
        y = 10 if compact else 21
        self.column.setContentsMargins(x, y, x, y)
        self.column.setSpacing(8 if compact else 15)


@lru_cache(maxsize=60)
def _read_picture(path, stamp, max_side):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > max_side:
        reader.setScaledSize(size.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio))
    return QPixmap.fromImage(reader.read())


def picture(path: Path | None, max_side=200):
    if path:
        try:
            return _read_picture(str(path.resolve()), path.stat().st_mtime_ns, max_side)
        except OSError:
            pass
    return QPixmap()


def background(assets, index=1):
    for i in dict.fromkeys((index, 1, 2, 3)):
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            pic = picture(assets / f"背景{i}{ext}", 2200)
            if not pic.isNull():
                return pic
    return QPixmap()


def draw_crop(painter, dest, pic, focus_x=0.5, focus_y=0.5):
    if pic.isNull():
        return
    ratio = max(dest.width() / pic.width(), dest.height() / pic.height())
    w, h = dest.width() / ratio, dest.height() / ratio
    src = QRectF((pic.width() - w) * focus_x, (pic.height() - h) * focus_y, w, h)
    painter.drawPixmap(dest, pic, src)


class Avatar(QWidget):
    def __init__(self, path=None, name="", size=48, rounding=None):
        super().__init__()
        self.setFixedSize(size, size)
        self.radius = rounding if rounding is not None else size / 2
        self.set_image(path, name)

    def set_image(self, path, name=""):
        self.image = picture(path)
        self.initial = name[:1]
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        clip = QPainterPath()
        clip.addRoundedRect(rect, self.radius, self.radius)
        p.setClipPath(clip)
        palette = ("#DEE8FF", "#DFF4F4", "#EAE6FF", "#F9E5EC", "#DFEDF9")
        p.fillRect(
            self.rect(),
            QColor(palette[ord(self.initial[0]) % len(palette)] if self.initial else "#E7EEFF"),
        )
        if self.image.isNull():
            f = self.font()
            f.setBold(True)
            f.setPixelSize(int(self.height() * 0.39))
            p.setFont(f)
            p.setPen(QColor(ACCENT))
            p.drawText(rect, CENTER, self.initial)
        else:
            draw_crop(p, rect, self.image)
        p.setClipping(False)
        p.setPen(QColor(20, 49, 94, 24))
        p.drawPath(clip)
        p.end()


def paint_art(widget, art, fraction, focus_y, *, active=False, radius=15):
    """Use an opaque base and fade the supplied artwork into the text area."""
    p = QPainter(widget)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    clip = QPainterPath()
    bounds = QRectF(widget.rect())
    clip.addRoundedRect(bounds, radius, radius)
    p.setClipPath(clip)
    base = QColor("#E9EFFF")
    p.fillRect(bounds, base)
    x = round(bounds.width() * (1 - fraction))
    target = QRectF(x, 0, bounds.width() - x, bounds.height())
    if not art.isNull():
        draw_crop(p, target, art, 0.64, focus_y)
        p.fillRect(target, QColor(227, 239, 255, 24))
        grad = QLinearGradient(target.topLeft(), target.topRight())
        grad.setColorAt(0, base)
        grad.setColorAt(0.11, QColor(233, 239, 255, 242))
        grad.setColorAt(0.36, QColor(233, 239, 255, 75))
        grad.setColorAt(0.62, QColor(233, 239, 255, 0))
        p.fillRect(target.adjusted(-2, 0, 0, 0), grad)
    else:
        p.setPen(QColor(59, 89, 195, 35))
        for r in range(45, 400, 18):
            p.drawEllipse(QPointF(bounds.width() * 0.9, bounds.height() * 0.66), r, r)
    p.setClipping(False)
    p.setPen(QColor(ACCENT) if active else QColor(31, 58, 117, 24))
    p.drawRoundedRect(bounds.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.end()


class PageSurface(QWidget):
    """Fit the artwork to the page, keeping the title and the form legible."""

    def __init__(self):
        super().__init__()
        self.art = QPixmap()
        self.soft_art = QPixmap()
        self.hero = None

    def set_artwork(self, pic: QPixmap, hero=None):
        self.art = pic
        self.soft_art = frost(pic)
        self.hero = hero
        self.update()

    def paintEvent(self, event):
        if self.art.isNull():
            return super().paintEvent(event)
        with QPainter(self) as p:
            self.paint_scene(p)

    def paint_scene(self, p, *, diffuse=False):
        art = self.soft_art if diffuse else self.art
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(self.rect())
        p.fillRect(area, QColor("#EDF2FF"))
        if self.hero is not None:
            # The face in the first illustration is 27% from the top.
            # Anchor it above the library cards even on tall displays.
            h = max(395, self.hero.geometry().bottom() * 1.60)
            art_area = QRectF(0, 0, area.width(), h)
            draw_crop(p, art_area, art, 0.47, 0.16)
            tint = QLinearGradient(area.topLeft(), area.topRight())
            for pos, alpha in ((0, 252), (0.31, 243), (0.47, 83), (0.62, 0)):
                tint.setColorAt(pos, QColor(239, 244, 255, alpha))
            p.fillRect(art_area, tint)
            fade = QLinearGradient(art_area.topLeft(), art_area.bottomLeft())
            fade.setColorAt(0.42, QColor(237, 242, 255, 0))
            fade.setColorAt(1, QColor("#EDF2FF"))
            p.fillRect(art_area, fade)
        else:
            draw_crop(
                p,
                area.adjusted(-0.055 * area.width(), -0.10 * area.height(), 0, 0),
                art,
                0.70,
                0.15,
            )
            wash = QLinearGradient(area.topLeft(), area.topRight())
            wash.setColorAt(0.0, QColor(237, 243, 255, 251))
            wash.setColorAt(0.28, QColor(232, 241, 255, 224))
            wash.setColorAt(0.63, QColor(217, 228, 255, 106))
            wash.setColorAt(1.0, QColor(200, 220, 255, 93))
            p.fillRect(area, wash)
