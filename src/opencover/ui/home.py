"""Home dashboard. Artwork is read only from the user's installation."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from .design import (
    background,
    Avatar,
    Page,
    ShortLabel,
    badge,
    button,
    clear_layout,
    divider,
    hbox,
    icon_button,
    label,
    panel,
    refresh_style,
    section,
    vbox,
)
from .history import timestamp
from .icons import ACCENT
from .widgets import AudioPlayer, model_picture


class LibraryRows(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = vbox(9)
        self.setLayout(self.rows)
        self.titles = []

    def reset(self):
        clear_layout(self.rows)
        self.titles = []

    def text(self):
        return "\n".join(self.titles)

    def add(self, title, subtitle, pic, controls):
        if self.titles:
            self.rows.addWidget(divider())
        self.titles.append(title)
        row = hbox(11)
        row.addWidget(pic)
        desc = vbox(3)
        desc.addWidget(ShortLabel(title, "Subhead"))
        desc.addWidget(ShortLabel(subtitle, "MutedSmall"))
        row.addLayout(desc, 1)
        for widget in controls:
            row.addWidget(widget)
        self.rows.addLayout(row, 1)

    def empty(self, caption, symbol):
        self.titles.append(caption)
        self.rows.addStretch()
        self.rows.addWidget(badge(symbol, 29, "#899ECF", 60), 0, Qt.AlignmentFlag.AlignCenter)
        view = label(caption, "Muted", wrap=True)
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rows.addWidget(view)
        self.rows.addStretch()


class HomePage(Page):
    navigate = Signal(str)
    import_requested = Signal()
    model_selected = Signal(str, str)
    job_selected = Signal(str)

    def __init__(self, hardware, paths, database, registry, private_edition=False):
        super().__init__("工作台")
        self.database = database
        self.registry = registry
        self.paths = paths
        self.header.addWidget(button("导入音色", "plus", "", self.import_requested))
        self.hero = QWidget()
        self.hero.art = background(paths.assets, 1)
        self.body.set_artwork(self.hero.art, self.hero)
        self.hero.setMinimumHeight(199)
        self.hero.setMaximumHeight(324)
        self.hero.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        body = QVBoxLayout(self.hero)
        body.setContentsMargins(29, 21, 20, 21)
        body.setSpacing(8)
        body.addStretch(2)
        body.addWidget(label("新建翻唱", "HeroTitle"))
        body.addWidget(
            label(
                "保留原词换个音色，或写下新词重唱全曲。"
                if not private_edition
                else "导入原曲，选择喜欢的音色。",
                "Field",
            )
        )
        body.addSpacing(13)
        calls = hbox(11)
        self.original = button(
            "原词翻唱", "mic", "Primary", lambda: self.navigate.emit("原词翻唱"), size=18
        )
        self.lyric = button(
            "改词翻唱" if private_edition else "改词翻唱  Beta",
            "lyrics",
            "",
            lambda: self.navigate.emit("改词翻唱 Beta"),
            size=18,
        )
        for b in (self.original, self.lyric):
            b.setProperty("hero", True)
            calls.addWidget(b)
        calls.addStretch()
        body.addLayout(calls)
        body.addStretch(2)
        self.column.addWidget(self.hero, 5)
        panels = hbox(15)
        self.recent = LibraryRows()
        self.recommended = LibraryRows()
        for title, route, caption, listing, flex in (
            ("最近生成", "任务记录", "全部记录", self.recent, 55),
            ("推荐音色", "音色管理", "音色管理", self.recommended, 45),
        ):
            box, col = panel(17, 9)
            action = button(
                caption, "chevron", "Link", lambda _, key=route: self.navigate.emit(key), size=14
            )
            action.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
            col.addLayout(section(title, action=action))
            col.addWidget(listing, 1)
            panels.addWidget(box, flex)
        self.column.addLayout(panels, 6)
        footer, content = panel(12, 10, horizontal=True)
        self.system = QWidget()
        line = hbox(12)
        self.system.setLayout(line)
        line.addWidget(badge("chip", 20, ACCENT, 38))
        self.gpu = ShortLabel("", "Subhead")
        self.components = label("正在检查组件", "Muted")
        line.addWidget(self.gpu, 1)
        line.addWidget(self.components)
        line.addWidget(
            button("查看组件", "chevron", "Link", lambda: self.navigate.emit("组件管理"), size=14)
        )
        content.addWidget(self.system, 1)
        self.playing = label("", "Subhead")
        self.playing.setFixedWidth(156)
        self.player = AudioPlayer()
        self.close_player = icon_button("close", "关闭试听", self.stop)
        content.addWidget(self.playing)
        content.addWidget(self.player, 1)
        content.addWidget(self.close_player)
        self.column.addWidget(footer)
        self.stop()
        self.set_hardware(hardware)
        self.refresh()

    def set_hardware(self, hw):
        gpu = hw.gpu or "未检测到 NVIDIA 显卡"
        if hw.os_name == "检测中":
            gpu = "正在检测本机设备…"
        if hw.vram_gb:
            gpu += f"    ·    {hw.vram_gb:g} GB"
        self.gpu.setText(gpu)

    def set_components(self, statuses):
        data = {s.backend_id: s.runnable for s in statuses}
        voice = data.get("rvc") or data.get("ddsp")
        separator = data.get("msst") or data.get("uvr5")
        full = "yue2" not in data or (data["yue2"] and data["uvr5"])
        ready = voice and separator and data.get("ffmpeg") and full
        self.components.setObjectName("Ready" if ready else "Warning")
        self.components.setText("翻唱组件就绪" if ready else "部分组件待安装")
        refresh_style(self.components)

    def _show_player(self, visible):
        for widget in (self.playing, self.player, self.close_player):
            widget.setVisible(visible)
        self.system.setVisible(not visible)

    def listen(self, title, path):
        if not path or not path.is_file():
            return
        self.playing.setText(
            self.playing.fontMetrics().elidedText(
                title, Qt.TextElideMode.ElideRight, self.playing.width()
            )
        )
        self._show_player(True)
        if self.player.path == path.resolve() and self.player.playing():
            self.player.pause()
        else:
            self.player.set_source(path, autoplay=True)

    def stop(self):
        self.player.set_source(None)
        self._show_player(False)

    def refresh(self):
        self.refresh_recent()
        self.recommended.reset()
        voices = self.registry.selectable()
        seen = set()
        for model in voices:
            name = model.display_name.split("（")[0]
            if name in seen:
                continue
            seen.add(name)
            folder = model.directory(self.registry.weights_root)
            path = folder / model.preview if model.preview else None
            avatar = Avatar(model_picture(model, folder), name, 43)
            play = icon_button(
                "play",
                f"试听{name}",
                lambda _, t=name, p=path: self.listen(t, p),
                role="Quiet",
                side=31,
                size=15,
            )
            play.setEnabled(bool(path and path.is_file()))
            select = button(
                "选用", None, "Link", lambda _, v=model: self.model_selected.emit(v.engine, v.id)
            )
            desc = f"{model.engine.upper()}    ·    {'内置音色' if model.bundled else '本地音色'}"
            self.recommended.add(name, desc, avatar, [play, select])
            if len(seen) == 3:
                break
        if not seen:
            self.recommended.empty("导入音色后可在这里试听", "mic")

    def refresh_recent(self):
        self.recent.reset()
        models = {m.id: m for m in self.registry.scan()}
        for job in self.database.recent_covers(3):
            title = Path(str(job["input_path"])).name
            path = Path(job["output_path"]) if job["output_path"] else None
            model = models.get(job["model_id"])
            voice = (
                model.display_name.split("（")[0]
                if model
                else ("YuE2" if job["engine"] == "native" else job["engine"].upper())
            )
            avatar = badge("track" if job["kind"] == "original" else "lyrics", 20, ACCENT, 42)
            desc = f"{voice}    ·    {timestamp(job['created_at'])}"
            play = icon_button(
                "play", "试听翻唱", lambda _, s=title, p=path: self.listen(s, p), side=31, size=15
            )
            play.setEnabled(bool(path and path.is_file()))
            detail = icon_button(
                "chevron",
                "查看任务",
                lambda _, key=job["id"]: self.job_selected.emit(key),
                side=28,
                size=15,
            )
            self.recent.add(title, desc, avatar, [play, detail])
        if not self.recent.titles:
            self.recent.empty("完成的翻唱会出现在这里", "disc")
