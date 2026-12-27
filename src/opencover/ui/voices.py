"""Voice library, import and model preferences."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from opencover.models.importer import ModelImporter
from opencover.models.registry import ModelRegistry
from opencover.storage.database import Database

from .design import Combo, Page, button, hbox, label, panel, vbox
from .widgets import AudioPlayer, VoiceCard


class ImportVoiceDialog(QDialog):
    imported = Signal()
    preview_requested = Signal(str)

    def __init__(self, importer: ModelImporter, parent: QWidget | None = None):
        super().__init__(parent)
        self.importer = importer
        self.setWindowTitle("导入音色")
        self.resize(560, 440)
        form = QFormLayout(self)
        self.engine = QComboBox()
        self.engine.addItems(["RVC", "DDSP"])
        self.weight = QLineEdit()
        self.extra = QLineEdit()
        self.name = QLineEdit()
        self.description = QLineEdit()
        self.avatar = QLineEdit()
        self.preview = QLineEdit()
        self.preview_mode = QComboBox()
        self.voice_gender = QComboBox()
        self.voice_gender.addItem("未知 / 通用", "unknown")
        self.voice_gender.addItem("女声音色", "female")
        self.voice_gender.addItem("男声音色", "male")
        self.preview_mode.addItem("自动生成（推荐）", "auto")
        self.preview_mode.addItem("上传试听音频", "upload")
        self.preview_mode.addItem("暂不生成", "none")
        form.addRow("引擎", self.engine)
        form.addRow("模型权重", self._picker(self.weight, "权重 (*.pth *.pt *.ckpt)"))
        form.addRow(
            "索引 / 配置", self._picker(self.extra, "RVC 索引或 DDSP 配置 (*.index *.yaml *.yml)")
        )
        form.addRow("名称", self.name)
        form.addRow("简介", self.description)
        form.addRow("音色声部", self.voice_gender)
        form.addRow("头像（可选）", self._picker(self.avatar, "图片 (*.png *.jpg *.jpeg *.webp)"))
        form.addRow("试听方式", self.preview_mode)
        self.preview_picker = self._picker(self.preview, "音频 (*.wav *.flac *.mp3 *.m4a)")
        form.addRow("试听音频", self.preview_picker)
        hint = QLabel(
            "自动生成会在导入后提交独立真实推理任务；暂不生成时卡片显示“生成试听”。标准干声不会直接冒充音色试听。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        form.addRow("", hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导入")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._import)
        form.addRow(buttons)
        self.preview_mode.currentIndexChanged.connect(self._preview_mode_changed)
        self._preview_mode_changed()

    def _preview_mode_changed(self) -> None:
        upload = self.preview_mode.currentData() == "upload"
        self.preview_picker.setEnabled(upload)

    def _picker(self, target: QLineEdit, file_filter: str) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        button = QPushButton("选择")
        button.clicked.connect(lambda: self._choose(target, file_filter))
        row.addWidget(target, 1)
        row.addWidget(button)
        return box

    def _choose(self, target: QLineEdit, file_filter: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择文件", "", file_filter)
        if path:
            target.setText(path)

    def _import(self) -> None:
        try:
            if not self.name.text().strip():
                raise ValueError("请填写名称")

            def opt(field):
                return Path(field.text()) if field.text().strip() else None

            mode = str(self.preview_mode.currentData())
            if mode == "upload" and not self.preview.text().strip():
                raise ValueError("请选择要上传的试听音频")
            model = self.importer.import_model(
                engine=self.engine.currentText().lower(),
                weight=Path(self.weight.text()),
                display_name=self.name.text(),
                description=self.description.text(),
                index_or_config=opt(self.extra),
                avatar=opt(self.avatar),
                preview=opt(self.preview) if mode == "upload" else None,
                voice_gender=str(self.voice_gender.currentData()),
            )
        except Exception as exc:
            QMessageBox.critical(self, "导入失败", str(exc))
            return
        self.imported.emit()
        if mode == "auto" and not model.preview:
            self.preview_requested.emit(model.id)
        self.accept()


class EditVoiceDialog(QDialog):
    changed = Signal()
    regenerate_requested = Signal(str)

    def __init__(self, importer: ModelImporter, model, parent: QWidget | None = None):  # type: ignore[no-untyped-def]
        super().__init__(parent)
        self.importer = importer
        self.model = model
        self.setWindowTitle(f"管理音色 · {model.display_name}")
        self.resize(560, 430)
        self.directory = model.directory(importer.weights_root)
        form = QFormLayout(self)
        self.name = QLineEdit(model.display_name)
        self.description = QLineEdit(model.description)
        self.pitch = QSpinBox()
        self.pitch.setRange(-12, 12)
        self.pitch.setValue(model.recommended_pitch)
        self.voice_gender = QComboBox()
        self.voice_gender.addItem("未知 / 通用", "unknown")
        self.voice_gender.addItem("女声音色", "female")
        self.voice_gender.addItem("男声音色", "male")
        self.voice_gender.setCurrentIndex(max(0, self.voice_gender.findData(model.voice_gender)))
        self.languages = QLineEdit(", ".join(model.languages))
        self.avatar = QLineEdit()
        self.preview = QLineEdit()
        self.remove_preview = QCheckBox("删除现有试听并自动重新生成")
        self.featured = QCheckBox("置顶此音色")
        self.featured.setChecked(model.featured)
        form.addRow("名称", self.name)
        form.addRow("简介", self.description)
        form.addRow("音色声部", self.voice_gender)
        form.addRow("推荐升降调", self.pitch)
        form.addRow("适合语言", self.languages)
        form.addRow("更换头像", self._picker(self.avatar, "图片 (*.png *.jpg *.jpeg *.webp)"))
        form.addRow("更换试听", self._picker(self.preview, "音频 (*.wav *.flac *.mp3 *.m4a)"))
        form.addRow("", self.remove_preview)
        form.addRow("", self.featured)
        tools = QWidget()
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)
        open_dir = QPushButton("打开模型目录")
        delete = QPushButton("删除用户模型")
        delete.setEnabled(not model.bundled)
        open_dir.clicked.connect(lambda: QDesktopServices.openUrl(self.directory.as_uri()))
        delete.clicked.connect(self._delete)
        row.addWidget(open_dir)
        row.addWidget(delete)
        row.addStretch()
        form.addRow("", tools)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self._save)
        form.addRow(buttons)

    def _picker(self, target: QLineEdit, file_filter: str) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        button = QPushButton("选择")
        button.clicked.connect(lambda: self._choose(target, file_filter))
        row.addWidget(target, 1)
        row.addWidget(button)
        return box

    def _choose(self, target: QLineEdit, file_filter: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择文件", "", file_filter)
        if path:
            target.setText(path)

    def _save(self) -> None:
        try:
            updated = self.importer.update_model(
                self.model.id,
                display_name=self.name.text(),
                description=self.description.text(),
                recommended_pitch=self.pitch.value(),
                voice_gender=str(self.voice_gender.currentData()),
                languages=[item for item in self.languages.text().replace("，", ",").split(",")],
                avatar=Path(self.avatar.text()) if self.avatar.text().strip() else None,
                preview=Path(self.preview.text()) if self.preview.text().strip() else None,
                remove_preview=self.remove_preview.isChecked(),
                featured=self.featured.isChecked(),
            )
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.changed.emit()
        if self.remove_preview.isChecked() and not updated.preview:
            self.regenerate_requested.emit(updated.id)
        self.accept()

    def _delete(self) -> None:
        if (
            QMessageBox.question(
                self,
                "删除用户模型",
                "将删除该用户模型目录和其中权重，且无法从任务记录恢复。是否继续？",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            self.importer.delete_user_model(self.model.id)
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))
            return
        self.changed.emit()
        self.accept()


class VoiceManagerPage(Page):
    import_requested = Signal()
    generate_requested = Signal(str)
    model_selected = Signal(str, str)
    edit_requested = Signal(str)

    def __init__(self, registry: ModelRegistry, database: Database):
        super().__init__("音色管理", "试听本地音色，选中后直接带入原词翻唱。")
        self.registry = registry
        self.database = database
        self.header.addWidget(button("导入音色", "plus", "Primary", self.import_requested))
        tools = hbox(10)
        self.engine = Combo()
        self.engine.addItems(["RVC", "DDSP"])
        self.engine.setFixedWidth(106)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索名称、简介或语言")
        self.sort = Combo()
        self.sort.addItems(["推荐优先", "名称排序", "最近使用"])
        self.sort.setFixedWidth(120)
        self.hide_bundled = QCheckBox("隐藏内置")
        self.hide_bundled.setObjectName("VoiceFilter")
        tools.addWidget(self.engine)
        tools.addWidget(self.search, 1)
        tools.addWidget(self.sort)
        tools.addWidget(self.hide_bundled)
        self.column.addLayout(tools)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("VoiceList")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidgetResizable(True)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.scroll.setMinimumHeight(250)
        self.column.addWidget(self.scroll, 1)
        body, deck = panel(13, 12, horizontal=True)
        self.now = label("音色试听", "Subhead")
        self.now.setFixedWidth(125)
        deck.addWidget(self.now)
        self.player = AudioPlayer()
        deck.addWidget(self.player, 1)
        self.column.addWidget(body)
        self.engine.currentTextChanged.connect(self._change)
        self.search.textChanged.connect(self.refresh)
        self.sort.currentTextChanged.connect(self.refresh)
        self.hide_bundled.toggled.connect(self.refresh)
        self.refresh()

    def _change(self):
        self.player.set_source(None)
        self.now.setText("音色试听")
        self.refresh()

    def refresh(self) -> None:
        host = QWidget()
        host.setObjectName("VoiceRows")
        column = vbox(10)
        host.setLayout(column)
        needle = self.search.text().strip().casefold()
        models = [
            model
            for model in self.registry.scan(self.engine.currentText().lower())
            if needle
            in " ".join((model.display_name, model.description, *model.languages)).casefold()
            and not (self.hide_bundled.isChecked() and model.bundled)
        ]
        if self.sort.currentText() == "名称排序":
            models.sort(key=lambda model: model.display_name.casefold())
        elif self.sort.currentText() == "最近使用":
            recent = [
                str(job["model_id"])
                for job in self.database.list_jobs(100)
                if job.get("kind") in {"original", "lyric", "preview"}
            ]
            order: dict[str, int] = {}
            for model_id in recent:
                order.setdefault(model_id, len(order))
            models.sort(
                key=lambda model: (order.get(model.id, len(recent)), model.display_name.casefold())
            )
        if not models:
            column.addStretch()
            empty = label(
                "没有符合条件的音色" if needle else "当前没有可用音色，请先导入。", "Muted"
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(empty)
        for model in models:
            directory = model.directory(self.registry.weights_root)
            card = VoiceCard(model, directory)
            card.preview_requested.connect(lambda _, m=model, d=directory: self._preview(m, d))
            card.selected.connect(
                lambda key, engine=model.engine: self.model_selected.emit(engine, key)
            )
            card.manage_requested.connect(self.edit_requested)
            column.addWidget(card)
        column.addStretch()
        self.scroll.setWidget(host)
        host.setAutoFillBackground(False)

    def _preview(self, model, directory: Path):
        path = directory / model.preview if model.preview else None
        if path and path.is_file():
            self.now.setText(
                self.now.fontMetrics().elidedText(
                    model.display_name.split("（")[0], Qt.TextElideMode.ElideRight, self.now.width()
                )
            )
            if self.player.path == path.resolve() and self.player.playing():
                self.player.pause()
            else:
                self.player.set_source(path, autoplay=True)
        else:
            self.generate_requested.emit(model.id)
