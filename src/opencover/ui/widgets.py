from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QWidget

from .design import (
    Avatar,
    ShortLabel,
    background,
    badge,
    button,
    hbox,
    paint_art,
    refresh_style,
    vbox,
)
from .glass import GlassPanel
from .icons import ACCENT, glyph
from .playback import AudioPlayer as AudioPlayer

AUDIO_FILTER = "音频文件 (*.wav *.flac *.mp3 *.m4a *.aac *.ogg);;所有文件 (*)"
AUDIO_TYPES = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg"}


class AudioDropArea(QFrame):
    path_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, compact=False, assets=None):
        super().__init__(parent)
        self.path = None
        self.compact = compact
        self.art = background(assets, 3) if assets and not compact else None
        self.setObjectName("DropArt" if self.art else "DropArea")
        self.setAccessibleName("导入歌曲")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self.setMinimumHeight(72 if compact else 106)
        row = QHBoxLayout(self)
        row.setContentsMargins(15, 10, 15, 10)
        row.setSpacing(13)
        self.symbol = badge("upload", 22, ACCENT, 44)
        row.addWidget(self.symbol)
        stack = vbox(4)
        self.label = ShortLabel("拖入歌曲" if compact else "拖入一首歌，或点击选择文件", "Subhead")
        self.hint = ShortLabel(
            "支持常用音频格式" if compact else "支持 WAV、FLAC、MP3、M4A、AAC 和 OGG", "MutedSmall"
        )
        stack.addWidget(self.label)
        stack.addWidget(self.hint)
        row.addLayout(stack, 10)
        if self.art:
            row.addStretch(6)
        row.setAlignment(stack, Qt.AlignmentFlag.AlignVCenter)
        self.pick = button("选择歌曲", "folder", "", self.browse)
        row.addWidget(self.pick)

    def paintEvent(self, event):
        if not self.art:
            return super().paintEvent(event)
        paint_art(
            self,
            self.art,
            0.59,
            0.23,
            active=self.property("drag") or self.hasFocus() or self.underMouse(),
            radius=11,
        )

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择歌曲", str(self.path.parent) if self.path else "", AUDIO_FILTER
        )
        if path:
            self.set_path(Path(path))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.pos()):
            self.browse()

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space}:
            self.browse()
        else:
            super().keyPressEvent(event)

    def _drag(self, active):
        self.setProperty("drag", active)
        refresh_style(self)

    def dragEnterEvent(self, event: QDragEnterEvent):
        urls = event.mimeData().urls()
        if (
            len(urls) == 1
            and urls[0].isLocalFile()
            and Path(urls[0].toLocalFile()).suffix.lower() in AUDIO_TYPES
        ):
            self._drag(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._drag(False)

    def dropEvent(self, event: QDropEvent):
        self._drag(False)
        urls = event.mimeData().urls()
        if len(urls) != 1:
            return
        path = Path(urls[0].toLocalFile())
        if path.is_file() and path.suffix.lower() in AUDIO_TYPES:
            self.set_path(path)
            event.acceptProposedAction()

    def set_path(self, path: Path):
        self.path = path
        self.symbol.setPixmap(glyph("track", ACCENT, 22))
        self.label.setText(path.name)
        self.pick.setText("更换歌曲")
        size = ""
        try:
            size = f"   ·   {path.stat().st_size / 2**20:.1f} MB"
        except OSError:
            pass
        hint = f"{path.suffix[1:].upper()}{size}"
        self.hint.setText(hint if self.compact else hint + "   ·   拖入新文件即可替换")
        self.setToolTip(str(path))
        self.setProperty("loaded", True)
        refresh_style(self)
        self.path_changed.emit(str(path))


LEGACY_PLACEHOLDERS = {
    "13cdaf5b4f46772a625446ca372e2a379e2a4c14fdbfc8512643b76b41dd733c",
    "a66298716635113834da2947f75e928e1999885bf45836ad767d4e79d6080bb6",
    "7be532d198d1426102ede8c1e04e931011ddd0ff69844eee36df7753c0667ae6",
}


def model_picture(model, directory: Path):
    photo = directory / model.avatar if model.avatar else None
    if photo and photo.is_file():
        # Legacy imports used a Latin-only font, producing identical missing-glyph boxes.
        # Only override the built-in placeholders, without altering any model files.
        if photo.name == "avatar.webp" and not any(directory.glob("avatar_original.*")):
            from opencover.core.files import file_hash

            if photo.stat().st_size < 4096 and file_hash(photo) in LEGACY_PLACEHOLDERS:
                return None
        return photo
    if "toyokawa_sakiko" in model.id and len(directory.parents) > 3:
        return directory.parents[3] / "assets/祥子音色图标.jpg"
    return None


class VoiceCard(GlassPanel):
    selected = Signal(str)
    preview_requested = Signal(str)
    manage_requested = Signal(str)

    def __init__(self, model, directory: Path, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Panel")
        row = QHBoxLayout(self)
        row.setContentsMargins(15, 12, 12, 12)
        row.setSpacing(14)
        row.addWidget(Avatar(model_picture(model, directory), model.display_name, 60, 13))
        stack = vbox(5)
        title = hbox(8)
        title.addWidget(ShortLabel(model.display_name, "CardTitle"), 1)
        stack.addLayout(title)
        quality = {"verified": "已验证", "experimental": "实验性", "rejected": "已停用"}.get(
            model.quality_status, "实验性"
        )
        stack.addWidget(
            ShortLabel(
                f"{model.engine.upper()}   ·   {'内置' if model.bundled else '已导入'}   ·   {quality}",
                "MutedSmall",
            )
        )
        if model.description:
            stack.addWidget(ShortLabel(model.description.replace("\n", "  "), "MutedSmall"))
        self.setToolTip(model.description or model.display_name)
        row.addLayout(stack, 1)
        has_preview = bool(model.preview and (directory / model.preview).is_file())
        preview = button(
            "试听" if has_preview else "生成试听",
            "play",
            "Ghost",
            lambda: self.preview_requested.emit(model.id),
        )
        manage = button("管理", None, "", lambda: self.manage_requested.emit(model.id))
        choose = button("选择", None, "Quiet", lambda: self.selected.emit(model.id))
        choose.setEnabled(model.available)
        if not model.available:
            choose.setToolTip("此音色已停用")
        row.addWidget(preview)
        row.addWidget(manage)
        row.addWidget(choose)
