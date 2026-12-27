from __future__ import annotations

import math
import re

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QFrame, QPushButton, QVBoxLayout

from opencover import __version__

from .design import (
    Avatar,
    ShortLabel,
    background,
    badge,
    divider,
    hbox,
    label,
    panel,
    picture,
    vbox,
)
from .icons import glyph
from .motion import motion_enabled

PAGES = (
    ("首页", "home"),
    ("原词翻唱", "mic"),
    ("改词翻唱 Beta", "lyrics"),
    ("音色管理", "voices"),
    ("音色训练", "training"),
    ("任务记录", "history"),
    ("组件管理", "boxes"),
    ("设置", "settings"),
)


# Each page pairs a full-width illustration with a complementary portrait.
# The dashboard provides its own full-bleed hero.
SCENES = {
    "首页": (None, 3),
    "原词翻唱": (2, 1),
    "改词翻唱 Beta": (3, 2),
    "音色管理": (1, 4),
    "音色训练": (2, 3),
    "任务记录": (3, 1),
    "组件管理": (1, 2),
    "设置": (2, 4),
}

# Normalized focal point and maximum crop width.
PORTRAIT_CROPS = {
    1: (0.55, 0.29, 0.46),
    2: (0.77, 0.25, 0.36),
    3: (0.54, 0.30, 0.49),
    4: (0.50, 0.54, 1.0),
}


NAV_RADIUS = 8


class NavButton(QPushButton):
    def __init__(self, caption, symbol):
        super().__init__(caption)
        self.setCheckable(True)
        self.setFixedHeight(42)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.symbol = symbol
        self.count = 0
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setObjectName("NavButton")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        if not active and self.underMouse():
            p.setBrush(QColor(152, 196, 255, 29))
            bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.drawRoundedRect(bounds, NAV_RADIUS, NAV_RADIUS)
        c = "#FFFFFF" if active else "#C0CDE3"
        p.drawPixmap(15, (self.height() - 19) // 2, glyph(self.symbol, c, 19))
        p.setPen(QColor(c))
        font = self.font()
        font.setWeight(QFont.Weight.DemiBold if active else QFont.Weight.Medium)
        font.setPixelSize(14 if self.width() < 160 else 15)
        p.setFont(font)
        p.drawText(
            43 if self.width() < 160 else 46,
            0,
            self.width() - 48,
            self.height(),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.text().removesuffix(" Beta"),
        )
        note = "Beta" if self.text().endswith(" Beta") else str(self.count) if self.count else ""
        if note:
            width = 34 if len(note) >= 3 else 22
            rect = QRectF(self.width() - width - 11, (self.height() - 18) / 2, width, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 43) if active else QColor("#304465"))
            p.drawRoundedRect(rect, 5, 5)
            p.setPen(QColor("#FFFFFF" if active else "#CAD8FF"))
            font.setFamily("Segoe UI")
            font.setPixelSize(11)
            font.setBold(False)
            p.setFont(font)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, note)
        p.end()


class Sidebar(QFrame):
    navigate = Signal(str)

    def __init__(self, private, assets=None):
        super().__init__()
        self._page = None
        self._portraits = {}
        self._origin = QRectF()
        self._progress = 1.0
        self._spring = QEasingCurve(QEasingCurve.Type.OutBack)
        self._spring.setOvershoot(0.72)
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(325)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.valueChanged.connect(self._advance)
        self.setObjectName("Sidebar")
        self.setFixedWidth(196)
        nav = QVBoxLayout(self)
        nav.setContentsMargins(13, 21, 13, 15)
        nav.setSpacing(4)
        brand = hbox(9)
        mark = self._brand(assets)
        brand.addSpacing(2)
        brand.addWidget(mark)
        name = vbox(0)
        name.addWidget(label("OpenCover", "Brand"))
        name.addWidget(label("STUDIO", "Studio"))
        brand.addLayout(name, 1)
        nav.addLayout(brand)
        nav.addSpacing(19)
        self.buttons = {}
        self._rules = []
        for i, (key, symbol) in enumerate(PAGES):
            if i == 3 or i == 6:
                nav.addSpacing(8)
                rule = divider()
                rule.setStyleSheet("background: transparent;")
                self._rules.append(rule)
                nav.addWidget(rule)
                nav.addSpacing(8)
            entry = NavButton("改词翻唱" if private and key == "改词翻唱 Beta" else key, symbol)
            entry.clicked.connect(lambda _, n=key: self.navigate.emit(n))
            nav.addWidget(entry)
            self.buttons[key] = entry
        nav.addStretch(1)
        device, content = panel(11, 5, role="Device")
        top = hbox(7)
        top.addWidget(badge("chip", 16, "#A3BBFF"))
        self.gpu = ShortLabel("检测中…", "Hardware")
        top.addWidget(self.gpu, 1)
        content.addLayout(top)
        self.profile = ShortLabel("", "Group")
        self.status = ShortLabel("", "Group")
        content.addWidget(self.profile)
        content.addWidget(self.status)
        self.device = device
        nav.addWidget(device)
        version = label(f"OpenCover  ·  v{__version__}", "Version")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addSpacing(4)
        nav.addWidget(version)

    @staticmethod
    def _brand(assets):
        if assets is not None:
            for name in ("品牌图标.jpg", "图标.jpg"):
                path = assets / name
                if not picture(path).isNull():
                    return Avatar(path, "祥", 40, 10)
        mark = badge("brand", 25, "#FFFFFF", 40)
        mark.setObjectName("Mark")
        return mark

    def show_scene(self, page, assets):
        animate = self.isVisible() and self._page is not None and motion_enabled()
        if page == self._page and animate:
            return
        # Retarget an interrupted move from the rendered geometry and the
        # current opacity mix, keeping at most one layer per illustration.
        self._slide.stop()
        if animate:
            self._origin = self._selection_rect()
            self._previous = self._portraits.copy()
        self._page = page
        self.scene = SCENES[page][1]
        pic = picture(assets / "祥子音色图标.jpg", 820) if self.scene == 4 else None
        if pic is None or pic.isNull():
            if self.scene == 4:
                self.scene = 1
            pic = background(assets, self.scene)
        self.portrait = pic
        self._advance(0.0 if animate else 1.0)
        if animate:
            self._slide.start()

    def _advance(self, progress):
        self._progress = progress
        if progress >= 1.0:
            self._previous = {}
        opacity = progress * progress * (3 - 2 * progress)
        self._portraits = {
            key: (pic, weight * (1 - opacity)) for key, (pic, weight) in self._previous.items()
        }
        old = self._portraits.get(self.scene, (None, 0.0))[1]
        self._portraits[self.scene] = (self.portrait, old + opacity)
        self.update()

    def _selection_rect(self):
        target = QRectF(self.buttons[self._page].geometry())
        t = self._progress
        if t >= 1.0:
            return target
        k = self._spring.valueForProgress(t)
        rect = QRectF(*(a + (b - a) * k for a, b in zip(self._origin.getRect(), target.getRect())))
        stretch = math.sin(2 * math.pi * t) * (1 - t) ** 1.5
        return rect.adjusted(5 * stretch, -9 * stretch, -5 * stretch, 9 * stretch)

    def _paint_selection(self, p):
        rect = self._selection_rect().adjusted(0.5, 0.5, -0.5, -0.5)
        radius = NAV_RADIUS
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(2, 10, 53, 72))
        p.drawRoundedRect(rect.translated(0, 2), radius, radius)
        glass = QLinearGradient(rect.topLeft(), rect.bottomRight())
        glass.setColorAt(0.0, QColor("#537CF5"))
        glass.setColorAt(0.53, QColor("#354FD0"))
        glass.setColorAt(1.0, QColor("#456FE7"))
        edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        edge.setColorAt(0.0, QColor(212, 243, 255, 169))
        edge.setColorAt(0.45, QColor(148, 178, 255, 50))
        edge.setColorAt(1.0, QColor(158, 210, 255, 85))
        p.setPen(QPen(edge, 1))
        p.setBrush(glass)
        p.drawRoundedRect(rect, radius, radius)
        shine = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        shine.setColorAt(0.0, QColor(224, 252, 255, 58))
        shine.setColorAt(0.46, QColor(216, 245, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shine)
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius - 1, radius - 1)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            p.setRenderHints(
                QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing
            )
            self._paint_portrait(p)
            for rule in self._rules:
                p.fillRect(rule.geometry(), QColor("#283956"))
            if self._page is not None:
                self._paint_selection(p)

    def _paint_portrait(self, p):
        # Reserve the clear band between navigation and the device readout.
        last = self.buttons["设置"].geometry().bottom()
        fade = min(25, max(0, self.device.y() - last) // 5)
        top = last - fade
        height = self.device.y() + fade - top
        if height < 60:
            return
        dest = QRectF(0, top, self.width(), height)
        total = 0.0
        for scene, (pic, weight) in self._portraits.items():
            if pic.isNull() or weight <= 0.0:
                continue
            cx, cy, fraction = PORTRAIT_CROPS[scene]
            w = min(pic.width() * fraction, pic.height() * dest.width() / height)
            h = w * height / dest.width()
            left = max(0, min(pic.width() - w, pic.width() * cx - w / 2))
            y = max(0, min(pic.height() - h, pic.height() * cy - h * 0.44))
            total += weight
            p.setOpacity(weight / total)
            p.drawPixmap(dest, pic, QRectF(left, y, w, h))
        p.setOpacity(1.0)
        gradient = QLinearGradient(dest.topLeft(), dest.bottomLeft())
        for pos, alpha in ((0, 255), (0.10, 232), (0.34, 12), (0.60, 0), (0.91, 228), (1, 255)):
            gradient.setColorAt(pos, QColor(22, 33, 57, alpha))
        p.fillRect(dest, gradient)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._progress < 1.0:
            self._slide.stop()
            self._advance(1.0)
        for button in self.buttons.values():
            button.setFixedHeight(42 if self.height() >= 680 else 38)

    def set_hardware(self, hw, profile):
        if hw.os_name == "检测中":
            self.gpu.setText("正在检测显卡")
            self.profile.setText(f"显存模式 · {profile}")
            self.status.setText("CUDA 检测中")
            return
        gpu = re.sub(r"^(NVIDIA )?(GeForce )?", "", hw.gpu or "未检测到显卡")
        self.gpu.setText(gpu.replace(" Laptop GPU", ""))
        self.profile.setText(
            f"{hw.vram_gb:g} GB  ·  {profile}" if hw.vram_gb else f"显存模式 · {profile}"
        )
        self.status.setText("CUDA 已就绪" if hw.cuda_smoke else "CUDA 未就绪")

    def set_queue(self, count):
        btn = self.buttons["任务记录"]
        btn.count = count
        btn.update()
