"""Original and full-lyric cover workspaces share audio and output controls."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMessageBox

from opencover.adapters.recognition import VocalParseAdapter
from opencover.config import Settings
from opencover.models.registry import ModelRegistry
from opencover.paths import AppPaths

from .design import (
    Avatar,
    Combo,
    Page,
    ShortLabel,
    badge,
    button,
    divider,
    field,
    hbox,
    label,
    panel,
    refresh_style,
    section,
    vbox,
)
from .lyrics_editor import EditorPair
from .widgets import AudioDropArea, AudioPlayer, model_picture


def pitch_selector():
    selector = Combo()
    selector.addItem("自动", None)
    for value in range(-12, 13):
        selector.addItem(f"{value:+d} 半音" if value else "0 半音", value)
    return selector


def source_panel(page, compact=False):
    page.drop = AudioDropArea(compact=compact, assets=page.registry.weights_root.parent / "assets")
    page.input_player = AudioPlayer()
    page.drop.path_changed.connect(lambda filename: page.input_player.set_source(Path(filename)))
    area, layout = panel(13 if compact else 17, 11, horizontal=compact)
    if compact:
        page.drop.setMinimumWidth(310)
        layout.addWidget(page.drop, 5)
        layout.addWidget(page.input_player, 6)
    else:
        layout.addLayout(section("原曲", index=1))
        area.setMaximumHeight(350)
        layout.addWidget(page.drop, 1)
        layout.addWidget(page.input_player)
    return area


def output_fields(page):
    page.engine = Combo()
    page.voice = Combo()
    page.pitch = pitch_selector()
    page.balance = Combo()
    page.balance.addItems(["均衡", "人声更突出", "伴奏更突出"])
    page.output_format = Combo()
    page.output_format.addItems(["WAV", "FLAC", "MP3"])
    page.output_format.setCurrentText(page.settings.output_format.upper())


class LyricDevelopmentPage(Page):
    def __init__(self):
        super().__init__("改词翻唱")
        area, box = panel(24)
        box.addWidget(label("改词翻唱由完整版提供", "Title"))
        box.addWidget(label("简洁版可使用原词翻唱和音色训练。", "Muted"))
        self.column.addWidget(area)
        self.column.addStretch()


class CoverPage(Page):
    start_requested = Signal(dict)
    import_requested = Signal()

    def __init__(self, registry: ModelRegistry, settings: Settings):
        super().__init__("原词翻唱", "保留歌词和原伴奏，换一个声音演唱。")
        self.settings = settings
        self.registry = registry
        self.selected_model = None
        self.import_button = button("导入音色", "plus", "", self.import_requested)
        self.header.addWidget(self.import_button)
        self.column.addWidget(source_panel(self), 4)
        output_fields(self)
        self.engine.addItems(["RVC", "DDSP"])
        self.source_voice = Combo()
        for title, key in (("自动检测", "auto"), ("男声原唱", "male"), ("女声原唱", "female")):
            self.source_voice.addItem(title, key)
        self.source_voice.setToolTip("自动匹配原唱与目标音色的音域。手动升降调时不会额外转调。")
        panels = hbox(14)
        voice, vl = panel(17, 13)
        vl.addLayout(section("演唱音色", index=2))
        choices = hbox(10)
        choices.addLayout(field("引擎", self.engine), 3)
        choices.addLayout(field("音色", self.voice), 7)
        vl.addLayout(choices)
        info, body = panel(12, 10, role="Inset", horizontal=True)
        info.setMinimumHeight(78)
        self.avatar = Avatar(size=50)
        body.addWidget(self.avatar)
        model = vbox(4)
        self.title = ShortLabel("", "Subhead")
        self.detail = ShortLabel("", "MutedSmall")
        model.addWidget(self.title)
        model.addWidget(self.detail)
        body.addLayout(model, 1)
        self.preview = button("试听", "play", "Link", self._preview)
        body.addWidget(self.preview)
        vl.addWidget(info)
        self.demo = AudioPlayer()
        self.demo.hide()
        vl.addWidget(self.demo)
        vl.addStretch()
        panels.addWidget(voice, 1)
        mix, ml = panel(17, 13)
        ml.addLayout(section("调音与导出", index=3))
        for fields in (
            (("原唱声部", self.source_voice), ("升降调", self.pitch)),
            (("混音", self.balance), ("输出格式", self.output_format)),
        ):
            row = hbox(10)
            for name, control in fields:
                row.addLayout(field(name, control), 1)
            ml.addLayout(row)
        ml.addStretch()
        panels.addWidget(mix, 1)
        self.column.addLayout(panels)
        self.column.addStretch(0)
        footer, action = panel(13, 10, horizontal=True)
        action.addWidget(badge("info", 17))
        self.hint = ShortLabel("选择一首歌后即可开始。", "Muted")
        action.addWidget(self.hint, 1)
        self.start = button("开始翻唱", "play", "Primary", self._start)
        self.start.setMinimumWidth(144)
        self.start.setMinimumHeight(26)
        action.addWidget(self.start)
        self.column.addWidget(footer)
        self.engine.currentTextChanged.connect(self.refresh_models)
        self.voice.currentIndexChanged.connect(self._display_voice)
        self.drop.path_changed.connect(self._update_hint)
        self.output_format.currentTextChanged.connect(self._update_hint)
        self.pitch.currentIndexChanged.connect(self._update_hint)
        self.refresh_models()

    def _update_hint(self):
        self.source_voice.setEnabled(self.pitch.currentData() is None)
        if self.drop.path is not None:
            self.hint.setText(
                f"{self.output_format.currentText()}   ·   {self.engine.currentText()}   ·   {self.voice.currentText()}"
            )
        else:
            self.hint.setText("选择一首歌后即可开始。")

    def refresh_models(self):
        selected = self.voice.currentData()
        self.voice.blockSignals(True)
        self.voice.clear()
        voices = self.registry.selectable(self.engine.currentText().lower())
        for model in voices:
            self.voice.addItem(model.display_name, model.id)
        self.voice.setPlaceholderText("请先导入音色" if not voices else "选择音色")
        if voices:
            self.voice.setCurrentIndex(max(0, self.voice.findData(selected)))
        self.voice.blockSignals(False)
        self._display_voice()

    def _display_voice(self):
        self.demo.set_source(None)
        self.demo.hide()
        self.selected_model = self.voice.currentData()
        model = self.registry.get(self.selected_model) if self.selected_model else None
        self.sample = None
        if model:
            directory = model.directory(self.registry.weights_root)
            self.avatar.set_image(model_picture(model, directory), model.display_name)
            self.title.setText(model.display_name.split("（")[0])
            self.detail.setText(
                f"{model.engine.upper()}   ·   {'内置音色' if model.bundled else '本地音色'}   ·   推荐 {model.recommended_pitch:+d} 半音"
            )
            if model.preview and (directory / model.preview).is_file():
                self.sample = directory / model.preview
        else:
            self.avatar.set_image(None, "声")
            self.title.setText("还没有可用音色")
            self.detail.setText("点击上方导入音色")
        self.preview.setEnabled(self.sample is not None)
        self._update_hint()

    def _preview(self):
        if self.demo.playing():
            self.demo.pause()
        elif self.sample:
            self.demo.set_source(self.sample, autoplay=True)
            self.demo.show()

    def _start(self) -> None:
        if not self.drop.path:
            QMessageBox.warning(self, "缺少歌曲", "请先拖入或选择歌曲。")
            return
        if self.voice.currentData() is None:
            QMessageBox.warning(self, "缺少音色", "当前引擎没有可用音色，请先导入。")
            return
        model = self.registry.get(str(self.voice.currentData()))
        selected_pitch = self.pitch.currentData()
        pitch = (
            int(selected_pitch)
            if selected_pitch is not None
            else int(model.recommended_pitch if model else 0)
        )
        self.start_requested.emit(
            {
                "input_path": str(self.drop.path),
                "engine": self.engine.currentText().lower(),
                "model_id": self.voice.currentData(),
                "options": {
                    "pitch": pitch,
                    "pitch_mode": "auto" if selected_pitch is None else "manual",
                    "source_voice": self.source_voice.currentData(),
                    "balance": self.balance.currentText(),
                    "output_format": self.output_format.currentText().lower(),
                    "memory_profile": self.settings.memory_profile,
                },
            }
        )


class LyricPage(Page):
    start_requested = Signal(dict)
    import_requested = Signal()
    recognize_requested = Signal(str)

    def __init__(self, registry: ModelRegistry, paths: AppPaths, settings: Settings):
        super().__init__("改词翻唱")
        self.registry = registry
        self.paths = paths
        self.settings = settings
        self._recognition_snapshot = None
        self._recognition_busy = False
        self.generator_label = label("YuE2", "Counter")
        self.header.insertWidget(1, self.generator_label)
        self.header.addWidget(button("导入音色", "plus", "", self.import_requested))
        self.column.addWidget(source_panel(self, compact=True))
        self.recognize = button("自动识别歌词", None, "Quiet", self._recognize)
        self.editors = EditorPair(self.recognize)
        self.original = self.editors.original
        self.new = self.editors.new
        text_box, layout = panel(15, 7)
        layout.addWidget(self.editors)
        self.column.addWidget(text_box, 1)
        output_fields(self)
        self.engine.addItem("原生歌声", "native")
        self.engine.addItem("RVC", "rvc")
        self.engine.addItem("DDSP", "ddsp")
        area, controls = panel(15, 10)
        selectors = hbox(10)
        for caption, widget, ratio in [
            ("演唱方式", self.engine, 18),
            ("音色", self.voice, 29),
            ("升降调", self.pitch, 15),
            ("混音", self.balance, 22),
            ("格式", self.output_format, 16),
        ]:
            selectors.addLayout(field(caption, widget), ratio)
        controls.addLayout(selectors)
        controls.addWidget(divider())
        action = hbox(12)
        notes = vbox(4)
        self.workflow_note = label(
            "YuE2 全曲重唱，重新编配伴奏。导出时长与原曲一致。", "Subhead", wrap=True
        )
        notes.addWidget(self.workflow_note)
        self.note = label("", "Muted", wrap=True)
        notes.addWidget(self.note)
        action.addLayout(notes, 1)
        self.start = button("开始改词翻唱", "play", "Primary", self._start)
        self.start.setMinimumWidth(158)
        self.start.setMinimumHeight(26)
        action.addWidget(self.start)
        controls.addLayout(action)
        self.column.addWidget(area)
        self.engine.currentIndexChanged.connect(self.refresh_models)
        self.engine.currentIndexChanged.connect(self._refresh_generator_state)
        self.refresh_models()
        self._refresh_generator_state()

    def _load_lyrics(self, editor):
        editor.choose()

    def _recognize(self) -> None:
        if not self.drop.path:
            QMessageBox.warning(self, "缺少歌曲", "请先拖入或选择歌曲。")
            return
        if self.original.toPlainText().strip():
            answer = QMessageBox.question(
                self, "覆盖现有歌词", "重新识别会覆盖原歌词编辑框，是否继续？"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.set_recognition_busy(True, "正在后台分离主唱并识别歌词……")
        self.recognize_requested.emit(str(self.drop.path))

    def set_recognition_busy(self, busy: bool, message: str = "") -> None:
        self._recognition_busy = busy
        self.recognize.setEnabled(self._vocalparse_ready and not busy)
        self.recognize.setText("正在识别……" if busy else "自动识别歌词")
        if message:
            self.note.setText(message if busy else f"{message} {self._component_issues}".strip())

    def apply_recognized_lyrics(self, lyrics: str) -> None:
        self.original.setPlainText(lyrics)
        if not self.new.toPlainText().strip():
            self.new.setPlainText(lyrics)
        self.set_recognition_busy(False, "歌词已分行。请先校对原歌词，再填写完整的新歌词。")

    def begin_recognition(self, job_id: str, input_path: str) -> None:
        self._recognition_snapshot = (
            job_id,
            Path(input_path).resolve(),
            self.original.document().revision(),
            self.new.document().revision(),
        )
        self.set_recognition_busy(True, "正在识别原唱歌词，完成后会自动填入。")

    def finish_recognition(self, job_id: str, lyrics: str) -> bool:
        snapshot = self._recognition_snapshot
        if snapshot is None or snapshot[0] != job_id:
            return False
        self._recognition_snapshot = None
        current = Path(self.drop.path).resolve() if self.drop.path else None
        if (current, self.original.document().revision(), self.new.document().revision()) != snapshot[
            1:
        ]:
            self.set_recognition_busy(
                False, "歌曲或歌词已变动，已保留你的修改。识别结果可在任务记录中查看。"
            )
            return False
        self.apply_recognized_lyrics(lyrics)
        return True

    def fail_recognition(self, job_id: str, message: str) -> None:
        if self._recognition_snapshot and self._recognition_snapshot[0] == job_id:
            self._recognition_snapshot = None
            self.set_recognition_busy(False, message)

    def _refresh_generator_state(self) -> None:
        from opencover.pipelines.lyric_cover import LyricCoverPipeline

        pipeline = LyricCoverPipeline(self.paths.root)
        adapters = pipeline.required_adapters(self.engine.currentData())
        self._component_issues = "。".join(
            f"{status.name} {status.detail}"
            for adapter in adapters
            if not (status := adapter.status()).runnable
        )
        self._vocalparse_ready = (
            VocalParseAdapter(self.paths.external_backends / "vocalparse").status().runnable
        )
        self.start.setEnabled(not self._component_issues)
        self.recognize.setEnabled(self._vocalparse_ready and not self._recognition_busy)
        if not self._recognition_busy:
            self.note.setObjectName("Warning" if self._component_issues else "Muted")
            self.note.setText(self._component_issues or "导出后可在任务记录里对照原曲试听。")
            refresh_style(self.note)

    def refresh_models(self) -> None:
        current = self.voice.currentData()
        self.voice.clear()
        self.voice.setEnabled(self.engine.currentData() != "native")
        if self.engine.currentData() == "native":
            self.voice.addItem("YuE2 原生歌声", "yue2_native")
            self.voice.setCurrentIndex(0)
            return
        models = self.registry.selectable(str(self.engine.currentData()))
        for model in models:
            self.voice.addItem(model.display_name, model.id)
        index = self.voice.findData(current)
        if models:
            self.voice.setCurrentIndex(max(0, index))
        self.voice.setPlaceholderText("请先导入音色" if not models else "选择音色")

    def _start(self) -> None:
        if not self.drop.path:
            QMessageBox.warning(self, "缺少歌曲", "请先拖入或选择歌曲。")
            return
        if self.voice.currentData() is None:
            QMessageBox.warning(self, "缺少音色", "当前引擎没有可用音色，请先导入。")
            return
        original, new = self.original.toPlainText(), self.new.toPlainText()
        if not new.strip():
            QMessageBox.warning(self, "缺少歌词", "请填写完整的新歌词，包括未改动的句子。")
            return
        if not original.strip():
            QMessageBox.warning(self, "缺少原歌词", "请填写或导入原歌词，也可以自动识别后校对。")
            return
        engine = self.engine.currentData()
        model_id = self.voice.currentData()
        model = None if engine == "native" else self.registry.get(model_id)
        selected_pitch = self.pitch.currentData()
        pitch = (
            int(selected_pitch)
            if selected_pitch is not None
            else int(model.recommended_pitch if model else 0)
        )
        options = {
            "original_lyrics": original,
            "new_lyrics": new,
            "generator": "yue2",
            "pitch": pitch,
            "pitch_mode": "auto" if selected_pitch is None else "manual",
            "balance": self.balance.currentText(),
            "output_format": self.output_format.currentText().lower(),
            "memory_profile": self.settings.memory_profile,
            "auto_recognize_lyrics": False,
        }
        self.start_requested.emit(
            {
                "input_path": str(self.drop.path),
                "engine": engine,
                "model_id": model_id,
                "options": options,
            }
        )
