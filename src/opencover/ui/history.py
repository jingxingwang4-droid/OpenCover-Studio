"""Task history, playback, export and local record actions."""

from __future__ import annotations

import json
import secrets
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QHeaderView,
    QInputDialog,
    QMenu,
    QMessageBox,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
)

from opencover.core.files import staged_file
from opencover.models.registry import ModelRegistry
from opencover.paths import AppPaths
from opencover.pipelines.requests import DEFAULT_PERFORMANCE_SEED
from opencover.storage.database import Database

from .design import (
    Combo,
    Page,
    ShortLabel,
    button,
    divider,
    hbox,
    icon_button,
    label,
    panel,
    recipe_table,
    refresh_style,
)
from .icons import ACCENT, icon
from .widgets import AUDIO_TYPES, AudioPlayer

KINDS = {
    "original": "原词翻唱",
    "lyric": "改词翻唱",
    "preview": "音色试听",
    "training": "音色训练",
    "resource": "安装组件",
    "lyric_recognition": "识别歌词",
    "export": "格式导出",
}
STATUS = {
    "running": "生成中",
    "pending": "排队中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}
STAGES = {
    "normalize": "准备音频",
    "score": "转谱",
    "generate": "全曲重唱",
    "separate": "分离人声",
    "pitch": "分析音域",
    "convert": "转换音色",
    "mix": "混音",
    "export": "导出",
    "align": "对齐",
    "validate": "检查组件",
    "recognize": "识别歌词",
}
COLORS = {
    "completed": "#167568",
    "running": ACCENT,
    "failed": "#BB3C52",
    "pending": "#956819",
    "cancelled": "#818FA4",
}


def timestamp(value):
    try:
        return datetime.fromisoformat(str(value)).astimezone().strftime("%m-%d  %H:%M")
    except ValueError:
        return str(value)[:16]


def display_job(job):
    if job["kind"] == "export":
        try:
            return json.loads(job["options_json"]).get("title") or Path(str(job["input_path"])).name
        except (ValueError, AttributeError):
            pass
    return Path(str(job["input_path"])).name


class HistoryPage(Page):
    cancel_requested = Signal(str)
    rerun_requested = Signal(dict)
    export_requested = Signal(str, str)
    records_changed = Signal()

    def __init__(self, database: Database, paths: AppPaths, registry: ModelRegistry):
        super().__init__("任务记录")
        self.database = database
        self.registry = registry
        self.paths = paths
        self._visible_limit = 100
        self._ids = {}
        self._models = {}
        self._records = {}
        self._messages = {}
        self._current = None
        self._tracks = (None, None)
        self.header.addWidget(button("打开输出目录", "folder", "", self._open_output))
        self.header.addWidget(icon_button("repeat", "刷新列表", self.refresh))
        more = icon_button("dots", "管理记录", side=36, size=20)
        menu = QMenu(more)
        menu.addAction("导出日志包", self._export)
        menu.addAction("删除记录", self._delete)
        menu.addSeparator()
        menu.addAction("清理缓存", self._clear_cache)
        more.setMenu(menu)
        more.setStyleSheet("QPushButton::menu-indicator { width:0; }")
        self.header.addWidget(more)
        area, box = panel(14, 9)
        tools = hbox()
        self.count = label("", "Muted")
        tools.addWidget(self.count)
        tools.addStretch()
        self.cancel = button("取消任务", "stop", "Danger", self._cancel)
        self.rerun = button("重新生成", "repeat", "", self._rerun)
        self.change = button("更换音色生成", "voices", "", self._change_voice)
        tools.addWidget(self.cancel)
        tools.addWidget(self.rerun)
        tools.addWidget(self.change)
        box.addLayout(tools)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["歌曲 / 文件", "任务类型", "演唱音色", "状态", "进度", "创建时间"]
        )
        recipe_table(self.table, 45)
        self.table.setMinimumHeight(164)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for index, size in enumerate((200, 91, 151, 79, 66, 110)):
            self.table.setColumnWidth(index, size)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        box.addWidget(self.table, 1)
        self.empty = label("完成第一首翻唱后，就能在这里对照原曲试听。", "Muted", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.empty)
        self.load_more = button("加载更早的任务", "down", "Link", self._load_more)
        box.addWidget(self.load_more)
        self.column.addWidget(area, 1)
        detail, layout = panel(16, 10)
        row = hbox(7)
        self.title = ShortLabel("选择一条任务", "CardTitle")
        row.addWidget(self.title, 1)
        self.group = QButtonGroup(self)
        self.original = button("原曲", None, "Segment", lambda: self._switch(0))
        self.output = button("翻唱", None, "Segment", lambda: self._switch(1))
        for i, b in enumerate((self.original, self.output)):
            b.setCheckable(True)
            self.group.addButton(b, i)
            row.addWidget(b)
        layout.addLayout(row)
        self.player = AudioPlayer()
        self.player.failed.connect(self._play_error)
        layout.addWidget(self.player)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        layout.addWidget(self.progress)
        layout.addWidget(divider())
        foot = hbox(8)
        self.status = ShortLabel("", "Muted")
        foot.addWidget(self.status, 1)
        self.formats = Combo()
        self.formats.setFixedWidth(100)
        self.formats.addItems(["WAV", "FLAC", "MP3"])
        self.export = button("导出音频", "save", "Primary", self._export_audio)
        foot.addWidget(self.formats)
        foot.addWidget(self.export)
        layout.addLayout(foot)
        self.column.addWidget(detail)
        self.table.itemSelectionChanged.connect(self._selection)
        self.table.cellDoubleClicked.connect(lambda *_: self._play())
        self.refresh()

    def _play_error(self, detail):
        self.status.setText("播放失败 · " + detail)

    def _export_audio(self):
        job = self._selected()
        if job:
            self.export_requested.emit(job["id"], self.formats.currentText().lower())

    def _switch(self, index):
        target = self._tracks[index]
        if target:
            self.group.button(index).setChecked(True)
            self.player.set_source(target, preserve=True)

    def _selection(self):
        item = self.table.item(self.table.currentRow(), 0)
        if item is None:
            self._describe(None)
            return
        self._describe(self._records.get(item.data(Qt.ItemDataRole.UserRole)))

    @staticmethod
    def _file(value):
        if not value:
            return None
        p = Path(value)
        return p if p.suffix.lower() in AUDIO_TYPES and p.is_file() else None

    @staticmethod
    def _new_take(job):
        return bool(job and job["kind"] == "lyric" and job["status"] == "completed")

    def _describe(self, job):
        active = bool(job and job["status"] in ("pending", "running"))
        can_export = bool(
            job and job["status"] == "completed" and job["kind"] in {"lyric", "original", "export"}
        )
        self.cancel.setVisible(active)
        another = self._new_take(job)
        self.rerun.setText("再唱一版" if another else "重新生成")
        self.rerun.setToolTip(
            "沿用歌词和总谱，让 YuE2 重新演唱和编曲。上一版会保留。"
            if another
            else "使用原任务的设置重新生成。"
        )
        self.rerun.setEnabled(bool(job and not active))
        self.change.setEnabled(
            bool(job and not active and job["kind"] in {"lyric", "original", "preview"})
        )
        self.export.setEnabled(can_export)
        self.formats.setEnabled(can_export)
        self.progress.setVisible(active)
        self.title.setText(display_job(job) if job else "选择一条任务")
        key = job["id"] if job else None
        tracks = (
            self._file(job["input_path"])
            if job and job["kind"] in {"lyric", "original", "preview"}
            else None,
            self._file(job["output_path"]) if job and job["status"] == "completed" else None,
        )
        if key != self._current or tracks != self._tracks:
            self._current = key
            self._tracks = tracks
            index = 1 if tracks[1] else 0
            self.group.setExclusive(False)
            for i, control in enumerate((self.original, self.output)):
                control.setEnabled(bool(tracks[i]))
                control.setChecked(bool(tracks[i] and i == index))
            self.group.setExclusive(True)
            self.output.setText("翻唱" if job and job["kind"] in {"lyric", "original"} else "输出")
            self.player.set_source(tracks[index])
        self.status.setObjectName("Danger" if job and job["status"] == "failed" else "Muted")
        refresh_style(self.status)
        self._update_message(job)

    def _update_message(self, job):
        if not job:
            self.status.setText("暂无选中任务")
            return
        state = job["status"]
        if state in {"running", "pending"}:
            self.progress.setValue(int(job["progress"]))
            msg = self._messages.get(job["id"]) or (
                "等待上一项完成" if state == "pending" else STAGES.get(job.get("stage"), "正在处理")
            )
        elif job["error"]:
            msg = str(job["error"]).replace("\n", " ")
        elif all(self._tracks):
            msg = f"{self._tracks[1].suffix[1:].upper()}   ·   点击原曲和翻唱，在相同位置切换试听。"
        elif job["output_path"]:
            msg = Path(job["output_path"]).name
        else:
            msg = STATUS.get(state, state)
        self.status.setText(msg)

    def _selected(self):
        return self.database.get_job(self._current) if self._current else None

    def _load_more(self):
        self._visible_limit += 100
        self.refresh()

    def _play(self):
        if self._tracks[1]:
            self._switch(1)
        if self.player.path:
            self.player.start()

    def _open_output(self):
        job = self._selected()
        path = Path(job["output_path"]) if job and job.get("output_path") else None
        target = path.parent if path and path.is_file() else self.paths.workspace / "outputs"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))

    def _cancel(self) -> None:
        job = self._selected()
        if not job or job.get("status") not in {"pending", "running"}:
            QMessageBox.information(self, "无需取消", "请选择正在运行的任务。")
            return
        self.cancel_requested.emit(str(job["id"]))

    def _rerun_payload(self, job: dict[str, object]) -> dict[str, object]:
        try:
            options = json.loads(str(job.get("options_json") or "{}"))
        except json.JSONDecodeError as exc:
            raise ValueError("任务设置记录已损坏，无法重新生成") from exc
        if not isinstance(options, dict):
            raise ValueError("任务设置记录格式无效")
        return {
            "_kind": str(job["kind"]),
            "input_path": str(job["input_path"]),
            "engine": str(job["engine"]),
            "model_id": str(job["model_id"]),
            "options": options,
        }

    def _rerun(self) -> None:
        job = self._selected()
        if not job:
            QMessageBox.information(self, "请选择任务", "请先选择要重新生成的任务记录。")
            return
        if job.get("status") in {"pending", "running"}:
            QMessageBox.information(self, "任务仍在运行", "请等待任务完成或先取消。")
            return
        try:
            payload = self._rerun_payload(job)
            if self._new_take(job):
                options = payload["options"]
                previous = options.get("performance_seed", DEFAULT_PERFORMANCE_SEED)
                choice = 1 + secrets.randbelow(2_147_483_646)
                # Avoid reusing the current render. Voice-only changes retain its seed.
                options["performance_seed"] = choice if choice != previous else choice + 1
            self.rerun_requested.emit(payload)
        except ValueError as exc:
            QMessageBox.warning(self, "无法重新生成", str(exc))

    def _change_voice(self) -> None:
        job = self._selected()
        if not job or job.get("kind") not in {"original", "lyric", "preview"}:
            QMessageBox.information(self, "无法更换音色", "请选择原词、改词或试听任务。")
            return
        engine = str(job["engine"])
        if engine == "native":
            choices = [name.upper() for name in ("rvc", "ddsp") if self.registry.selectable(name)]
            if choices:
                engine, ok = QInputDialog.getItem(
                    self, "更换音色生成", "选择转换引擎", choices, 0, False
                )
                if not ok:
                    return
                engine = engine.lower()
        models = self.registry.selectable(engine) if engine in {"rvc", "ddsp"} else []
        if not models:
            QMessageBox.warning(self, "没有可用音色", "当前引擎没有已导入且有效的音色。")
            return
        labels = [f"{model.display_name}  ·  {model.id}" for model in models]
        current = next(
            (index for index, model in enumerate(models) if model.id == job.get("model_id")), 0
        )
        selected, accepted = QInputDialog.getItem(
            self, "更换音色生成", "选择新音色：", labels, current, False
        )
        if not accepted:
            return
        try:
            payload = self._rerun_payload(job)
        except ValueError as exc:
            QMessageBox.warning(self, "无法重新生成", str(exc))
            return
        model = models[labels.index(selected)]
        payload["model_id"] = model.id
        payload["engine"] = model.engine
        self.rerun_requested.emit(payload)

    def _delete(self) -> None:
        job = self._selected()
        if not job:
            return
        if job.get("status") in {"pending", "running"}:
            QMessageBox.warning(self, "无法删除", "请先取消正在运行的任务。")
            return
        if (
            QMessageBox.question(self, "删除记录", "只删除任务记录，不删除输出音频。是否继续？")
            == QMessageBox.StandardButton.Yes
        ):
            self.database.delete_job(str(job["id"]))
            self.refresh()
            self.records_changed.emit()

    def _clear_cache(self) -> None:
        if self.database.has_active_jobs():
            QMessageBox.warning(self, "无法清理缓存", "请等待所有任务完成或取消后再清理缓存。")
            return
        cache = self.paths.workspace.resolve() / "cache"
        if cache.resolve() != cache:
            QMessageBox.warning(self, "无法清理缓存", "缓存目录指向了其他位置，已保留所有文件。")
            return
        if (
            QMessageBox.question(
                self, "清理缓存", "将删除分离与推理缓存，但保留模型、任务记录和输出。是否继续？"
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        # The modal confirmation runs a nested event loop; recheck after it.
        if self.database.has_active_jobs():
            QMessageBox.warning(self, "无法清理缓存", "确认期间有新任务启动，请等待任务结束。")
            return
        try:
            # Other folders here may be backend interpreters, model downloads or
            # historical experiments. Only clean known regenerable work products.
            cache.mkdir(parents=True, exist_ok=True)
            if cache.resolve() != cache:
                raise ValueError("缓存目录发生变化，已停止清理")
            artifacts = {
                "separation",
                "voice_conversion",
                "masters",
                "lyric_alignment",
                "lyric_transcription",
                "vocalparse",
                "yue2",
            }
            for child in cache.iterdir():
                if child.is_symlink() or child.resolve() != child:
                    continue
                if child.name.casefold() in artifacts and child.is_dir():
                    shutil.rmtree(child)
                elif child.is_file() and child.suffix.casefold() in {".bin", ".part", ".tmp"}:
                    child.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "部分缓存未清理", str(exc))
            return
        QMessageBox.information(self, "缓存已清理", "下次任务将重新执行分离和推理。")

    def _export(self) -> None:
        job = self._selected()
        if not job:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出任务日志包", f"opencover-job-{str(job['id'])[:8]}.zip", "ZIP (*.zip)"
        )
        if filename:
            target = Path(filename)
            if target.suffix.lower() != ".zip":
                target = target.with_suffix(".zip")
            self._write_log_bundle(job, target)

    def _write_log_bundle(self, job: dict[str, object], target: Path) -> None:
        job_dir = self.paths.workspace / "jobs" / str(job["id"])
        if job_dir.resolve().parent != (self.paths.workspace / "jobs").resolve():
            raise ValueError("任务目录无效")
        with (
            staged_file(target) as temp,
            zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive,
        ):
            archive.writestr("job.json", json.dumps(job, ensure_ascii=False, indent=2))
            for name in ("request.json", "worker.log"):
                source = job_dir / name
                if source.is_file():
                    archive.write(source, name)

    def _row(self, r, job, *, progress_only=False):
        if not progress_only:
            model = self._models.get(job["model_id"])
            voice = model.display_name.split("（")[0] if model else str(job["model_id"])
            if job["engine"] == "native":
                voice = "YuE2 原生歌声" if job["model_id"] == "yue2_native" else "原生歌声"
            elif job["kind"] in {"resource", "training", "lyric_recognition"}:
                voice = "—"
            elif model:
                voice = f"{voice} · {model.engine.upper()}"
            values = {
                0: display_job(job),
                1: KINDS.get(job["kind"], job["kind"]),
                2: voice,
                5: timestamp(job["created_at"]),
            }
        else:
            values = {}
        status = job["status"]
        values.update({3: STATUS.get(status, status), 4: f"{job['progress']}%"})
        for col, value in values.items():
            item = self.table.item(r, col)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(r, col, item)
            if item.text() != value:
                item.setText(value)
                item.setToolTip(value)
                if col == 3:
                    item.setForeground(QColor(COLORS.get(status, "#596986")))
            if col == 0 and item.data(Qt.ItemDataRole.UserRole) != job["id"]:
                item.setData(Qt.ItemDataRole.UserRole, job["id"])
                item.setIcon(
                    icon(
                        "track" if job["kind"] in ("original", "lyric", "export") else "file",
                        ACCENT,
                        16,
                    )
                )

    def update_job(self, job_id, event=None):
        r = self._ids.get(job_id)
        if r is None:
            return
        if event is not None and event.type == "status":
            self._messages[job_id] = event.message
        previous = self._records[job_id]
        if event is not None and event.type == "progress":
            job = {**previous, **event.job_update()}
        elif event is not None and event.type == "status" and previous["status"] == "running":
            job = previous
        else:
            job = self.database.get_job(job_id)
        if not job:
            return
        self._records[job_id] = job
        self._row(r, job, progress_only=True)
        if job_id == self._current:
            if previous["status"] != job["status"] or event is None:
                self._describe(job)
            elif event.type in {"progress", "status"}:
                self._update_message(job)
        if job["status"] not in {"pending", "running"}:
            self._messages.pop(job_id, None)
        if previous["status"] != job["status"]:
            self._count()

    def _count(self):
        records = list(self._records.values())
        pending = sum(j["status"] == "pending" for j in records)
        active = sum(j["status"] == "running" for j in records)
        text = f"共 {len(records)} 项"
        if active:
            text += f"    ·    {active} 项处理中"
        if pending:
            text += f"    ·    {pending} 项排队中"
        self.count.setText(text)

    def refresh(self, select=None):
        selected = select if isinstance(select, str) else self._current
        rows = self.database.list_jobs(self._visible_limit + 1)
        self.load_more.setVisible(len(rows) > self._visible_limit)
        rows = rows[: self._visible_limit]
        self.empty.setVisible(not rows)
        self.table.setVisible(bool(rows))
        self._records = {j["id"]: j for j in rows}
        self._ids = {job["id"]: r for r, job in enumerate(rows)}
        self._models = {m.id: m for m in self.registry.scan()}
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(rows))
            for r, job in enumerate(rows):
                self._row(r, job)
            if rows:
                self.table.setCurrentCell(self._ids.get(selected, 0), 0)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
        self._count()
        self._selection()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "table"):
            self.table.setColumnHidden(5, self.width() < 830)
            self.table.setColumnWidth(2, 133 if self.width() < 830 else 165)
