"""Prepare vocal materials or queue a local RVC training job."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QSpinBox,
)

from opencover.pipelines.voice_training import (
    VoiceTrainingPipeline as VoiceTrainingPipeline,
)

from .design import (
    Combo,
    Page,
    button,
    divider,
    field,
    hbox,
    icon_button,
    label,
    panel,
    section,
)


class TrainingNumber(QSpinBox):
    """Show discoverable controls even with style sheets that hide native arrows."""

    def __init__(self, minimum, maximum, value):
        super().__init__()
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setRange(minimum, maximum)
        self.setValue(value)
        self.setStyleSheet("QSpinBox { padding-right: 68px; }")
        self.steppers = []
        for symbol, hint, fn in (("minus", "减小", self.stepDown), ("plus", "增大", self.stepUp)):
            control = icon_button(symbol, hint, fn, role="Quiet", side=25, size=15)
            control.setParent(self)
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAutoRepeat(True)
            self.steppers.append(control)
        self.valueChanged.connect(self.update_limits)
        self.update_limits()

    def update_limits(self):
        self.steppers[0].setEnabled(self.value() > self.minimum())
        self.steppers[1].setEnabled(self.value() < self.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for i, control in enumerate(self.steppers):
            control.move(self.width() - 60 + 30 * i, (self.height() - control.height()) // 2)
            control.raise_()

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class TrainingPage(Page):
    start_requested = Signal(dict)

    def __init__(self, root: Path, jobs):
        super().__init__("音色训练", "用同一个人的清晰干声制作本地 RVC 音色。")
        self.root = root
        self.jobs = jobs
        self.job_id = None
        self.header.addWidget(label("RVC v2   ·   40 kHz", "Counter"))
        first, body = panel(18, 12)
        body.addLayout(section("录音素材", index=1))
        self.source = QLineEdit()
        self.source.setPlaceholderText("选择音频文件或素材文件夹")
        self.source.setClearButtonEnabled(True)
        row = hbox()
        row.addWidget(self.source, 1)
        row.addWidget(button("选择音频", "track", "", lambda: self.browse(False)))
        row.addWidget(button("选择文件夹", "folder", "", lambda: self.browse(True)))
        body.addLayout(row)
        body.addWidget(
            label(
                "按文件名顺序合并，片段之间留 0.4 秒静音。请选用已获授权的单人录音，避开伴奏。",
                "Muted",
                wrap=True,
            )
        )
        self.column.addWidget(first)
        fields, form = panel(18, 13)
        form.addLayout(section("音色和训练参数", index=2))
        self.name = QLineEdit()
        self.name.setPlaceholderText("输入音色名称")
        self.gender = Combo()
        for caption, code in (("未知", "unknown"), ("女声", "female"), ("男声", "male")):
            self.gender.addItem(caption, code)
        self.seconds = TrainingNumber(2, 10, 4)
        self.seconds.setSuffix(" 秒")
        self.epochs = TrainingNumber(1, 1000, 100)
        self.batch = TrainingNumber(1, 16, 4)
        self.batch.setToolTip("显存不足时请调低批量大小")
        for entries in (
            (("音色名称", self.name), ("目标声部", self.gender)),
            (("切片长度", self.seconds), ("训练轮数", self.epochs), ("每批切片数", self.batch)),
        ):
            line = hbox(14)
            for text, widget in entries:
                line.addLayout(field(text, widget), 1)
            form.addLayout(line)
        form.addWidget(divider())
        controls = hbox()
        self.actions = []
        for title, action in (
            ("仅合并音频", "merge"),
            ("合并并切片", "slice"),
            ("切片并开始训练", "train"),
        ):
            if action == "train":
                controls.addStretch()
            control = button(
                title,
                "play" if action == "train" else None,
                "Primary" if action == "train" else "",
                lambda checked=False, a=action: self.start(a),
            )
            self.actions.append(control)
            controls.addWidget(control)
        form.addLayout(controls)
        self.column.addWidget(fields)
        self.column.addStretch()
        state, info = panel(15, 9)
        line = hbox()
        self.status = label(
            "尚未开始。训练需要 NVIDIA 显卡，完成后可在音色管理里试听。", "Muted", wrap=True
        )
        line.addWidget(self.status, 1)
        self.cancel = button(
            "取消当前任务", None, "Danger", lambda: jobs.cancel(self.job_id) if self.job_id else None
        )
        self.cancel.setEnabled(False)
        line.addWidget(self.cancel)
        info.addLayout(line)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setValue(0)
        info.addWidget(self.progress)
        self.column.addWidget(state)
        jobs.event.connect(self.on_event)
        jobs.finished.connect(self.on_finished)

    def browse(self, directory):
        if directory:
            value = QFileDialog.getExistingDirectory(self, "选择训练素材文件夹")
        else:
            value, _ = QFileDialog.getOpenFileName(
                self, "选择音频", "", "音频 (*.wav *.flac *.mp3 *.m4a *.ogg *.aac)"
            )
        if value:
            self.source.setText(value)

    def start(self, action):
        options = {
            "action": action,
            "display_name": self.name.text().strip(),
            "voice_gender": self.gender.currentData(),
            "epochs": self.epochs.value(),
            "batch_size": self.batch.value(),
            "slice_seconds": self.seconds.value(),
        }
        try:
            if not self.source.text().strip():
                raise ValueError("请选择训练素材")
            self.job_id = self.jobs.submit_training(
                {"input_path": self.source.text().strip(), "options": options}
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法开始", str(exc))
            return
        for action in self.actions:
            action.setEnabled(False)
        self.cancel.setEnabled(True)
        self.progress.setValue(0)
        self.status.setText(f"任务 {self.job_id[:8]} 已加入任务列表，可在任务记录查看进度。")

    def on_event(self, job_id, event):
        if job_id == self.job_id:
            if event.value is not None:
                self.progress.setValue(event.value)
            if event.message:
                self.status.setText(event.message)

    def on_finished(self, job_id, success):
        if job_id != self.job_id:
            return
        for action in self.actions:
            action.setEnabled(True)
        self.cancel.setEnabled(False)
        job = self.jobs.database.get_job(job_id)
        self.status.setText(
            ("完成：" + str(job.get("output_path")))
            if success
            else ("任务未完成：" + str(job.get("error")))
        )
        if success:
            self.progress.setValue(100)
        self.job_id = None
