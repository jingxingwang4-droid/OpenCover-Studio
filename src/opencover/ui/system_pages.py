"""Installed components, local environment and persistent preferences."""

from __future__ import annotations

from pathlib import Path

import yaml
from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHeaderView,
    QInputDialog,
    QMessageBox,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
)

from opencover import __version__
from opencover.adapters.backends import (
    AlignmentAdapter,
    DDSPAdapter,
    MSSTAdapter,
    RVCAdapter,
    UVR5Adapter,
    VocalParseAdapter,
)
from opencover.adapters.base import BackendStatus
from opencover.adapters.yue2 import YuE2Adapter
from opencover.config import Settings
from opencover.core.hardware_detector import HardwareInfo
from opencover.core.job_manager import JobManager
from opencover.paths import AppPaths, ffmpeg_path
from opencover.storage.database import Database

from .design import (
    Combo,
    Page,
    ShortLabel,
    button,
    field,
    hbox,
    label,
    panel,
    recipe_table,
    section,
    vbox,
)


def inventory(paths: AppPaths, lyrics: bool):
    ffmpeg = ffmpeg_path(paths.root)
    root = paths.external_backends
    statuses = [
        BackendStatus(
            "ffmpeg",
            "FFmpeg",
            bool(ffmpeg),
            bool(ffmpeg),
            ffmpeg.parent.parent.name.removeprefix("ffmpeg-").split("-")[0] if ffmpeg else "—",
            "已安装本地音频工具" if ffmpeg else "缺少音频处理程序",
        )
    ]
    adapters = [MSSTAdapter(root / "msst"), RVCAdapter(root / "rvc"), DDSPAdapter(root / "ddsp")]
    if lyrics:
        adapters.extend(
            [
                UVR5Adapter(root / "uvr5", (ffmpeg or paths.ffmpeg / "ffmpeg.exe").parent),
                YuE2Adapter(root / "yue2"),
                AlignmentAdapter(root / "alignment"),
                VocalParseAdapter(root / "vocalparse"),
            ]
        )
    statuses.extend(adapter.status() for adapter in adapters)
    return statuses


class ComponentPage(Page):
    checked = Signal(object)

    def __init__(
        self, paths: AppPaths, jobs: JobManager, database: Database, include_lyric_components=True
    ):
        super().__init__("组件管理", "检查本机的分离、转声、改词和歌词识别组件。")
        self.paths = paths
        self.jobs = jobs
        self.database = database
        self.include_lyric_components = include_lyric_components
        self.active_job = None
        self.statuses = []
        self.header.addWidget(button("重新检测", "repeat", "", self.refresh))
        box, layout = panel(14, 9)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["组件", "状态", "版本", "说明"])
        recipe_table(self.table, 41)
        self.table.setMinimumHeight(262)
        self.table.setColumnWidth(0, 163)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 102)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(self._show_detail)
        layout.addWidget(self.table, 1)
        self.detail = label("", "Muted", wrap=True)
        layout.addWidget(self.detail)
        self.column.addWidget(box, 1)
        tools, area = panel(15, 11)
        links = hbox(7)
        links.addWidget(label("组件资源", "CardTitle"))
        links.addStretch()
        links.addWidget(
            button(
                "资源与许可",
                "file",
                "Link",
                lambda: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(paths.root / "RESOURCE_SOURCES.md"))
                ),
            )
        )
        links.addWidget(
            button(
                "组件目录",
                "folder",
                "Link",
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.external_backends))),
            )
        )
        area.addLayout(links)
        self.download_status = label("选择资源后可查看来源、安装位置和文件大小。", "Muted", wrap=True)
        area.addWidget(self.download_status)
        self.download_progress = QProgressBar()
        self.download_progress.setRange(0, 100)
        self.download_progress.setValue(0)
        self.download_progress.setFixedHeight(8)
        self.download_progress.setTextVisible(False)
        self.download_progress.hide()
        area.addWidget(self.download_progress)
        actions = hbox(9)
        self.cancel = button("取消下载", None, "Danger", self.cancel_resource)
        self.cancel.hide()
        actions.addWidget(self.cancel)
        actions.addStretch()
        actions.addWidget(button("仅下载到缓存", "save", "", lambda: self.start_resource(False)))
        actions.addWidget(button("下载并安装", "save", "Primary", lambda: self.start_resource(True)))
        area.addLayout(actions)
        self.column.addWidget(tools)
        jobs.event.connect(self.on_job_event)
        jobs.finished.connect(self.on_job_finished)
        self.refresh()

    def refresh(self):
        self.statuses = inventory(self.paths, self.include_lyric_components)
        self.table.setRowCount(len(self.statuses))
        for r, item in enumerate(self.statuses):
            state = "可用" if item.runnable else ("未就绪" if item.installed else "未安装")
            for c, value in enumerate((item.name, state, item.version, item.detail)):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                if c == 1:
                    cell.setForeground(QColor("#117565" if item.runnable else "#A05A22"))
                self.table.setItem(r, c, cell)
        self.table.setCurrentCell(max(self.table.currentRow(), 0), 0)
        self._show_detail()
        self.checked.emit(self.statuses)

    def _show_detail(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.statuses):
            entry = self.statuses[i]
            self.detail.setText(f"{entry.name}   ·   {entry.detail}")

    def _resources(self) -> list[dict[str, object]]:
        try:
            data = yaml.safe_load(
                (self.paths.config / "resource_manifest.yaml").read_text(encoding="utf-8")
            )
            excluded = {"voice_model", "preview_source_audio", "test_audio"}
            backends = {None, "core", "rvc", "ddsp", "msst", "uvr5", "rvc_training"}
            if self.include_lyric_components:
                backends.update({"yue2", "alignment", "vocalparse"})
            return [
                item
                for item in data["resources"]
                if item.get("download_url")
                and item.get("type") not in excluded
                and item.get("backend") in backends
                and item.get("download_method", "http") == "http"
            ]
        except (OSError, KeyError, TypeError, yaml.YAMLError):
            return []

    def start_resource(self, install: bool) -> None:
        if self.active_job:
            QMessageBox.information(self, "已有下载任务", "请等待当前资源任务完成或先取消。")
            return
        resources = self._resources()
        if not resources:
            QMessageBox.warning(self, "资源清单不可用", "没有可下载且经过核验的组件资源。")
            return
        labels = [
            f"{item['name']}  ·  {float(item.get('file_size') or 0) / 1024**2:.1f} MiB"
            for item in resources
        ]
        selected, accepted = QInputDialog.getItem(
            self, "选择组件资源", "资源（下载不等于后端已可运行）：", labels, 0, False
        )
        if not accepted:
            return
        item = resources[labels.index(selected)]
        permission = "允许再分发" if item.get("redistribution_allowed") else "仅本机下载/权利需自行确认"
        detail = (
            f"名称：{item['name']}\n许可证：{item.get('license') or '未明确'}\n权利：{permission}\n"
            f"目标：{item['install_directory']}\n来源：{item.get('source_page') or item['download_url']}\n\n"
            + (
                "将校验 SHA256 后安全安装；不会执行包内脚本。"
                if install
                else "只下载到 downloads 缓存，不安装。"
            )
        )
        if QMessageBox.question(self, "确认资源任务", detail) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.active_job = self.jobs.submit_resource(str(item["resource_id"]), install=install)
        except Exception as exc:
            self.active_job = None
            QMessageBox.critical(self, "无法启动下载", str(exc))
            return
        self.download_progress.show()
        self.cancel.show()
        self.download_progress.setValue(0)
        self.download_status.setText(f"已提交下载   ·   {item['name']}")

    def cancel_resource(self) -> None:
        if self.active_job:
            self.jobs.cancel(self.active_job)

    def on_job_event(self, job_id: str, event: object) -> None:
        if job_id != self.active_job:
            return
        message = getattr(event, "message", None)
        value = getattr(event, "value", None)
        if message:
            self.download_status.setText(str(message))
        if value is not None:
            self.download_progress.setValue(int(value))

    def on_job_finished(self, job_id: str, success: bool) -> None:
        if job_id != self.active_job:
            return
        self.cancel.hide()
        self.download_progress.hide()
        job = self.database.get_job(job_id)
        self.active_job = None
        self.refresh()
        if success:
            self.download_status.setText(f"资源任务完成：{job.get('output_path') if job else ''}")
        else:
            self.download_status.setText(f"资源任务未完成：{job.get('error') if job else '未知错误'}")


class SettingsPage(Page):
    changed = Signal()

    def __init__(self, settings: Settings, hardware: HardwareInfo, settings_path: Path):
        super().__init__("设置", "更改会自动保存在本机。")
        self.header.addWidget(label(f"OpenCover Studio   v{__version__}", "Muted"))
        group, form = panel()
        form.addLayout(section("工作偏好", symbol="settings"))
        self.profile = Combo()
        self.profile.addItems(["极低", "低", "标准", "高质量"])
        self.profile.setCurrentText(settings.memory_profile)
        self.output_format = Combo()
        self.output_format.addItems(["WAV", "FLAC", "MP3"])
        self.output_format.setCurrentText(settings.output_format.upper())
        row = hbox(16)
        row.addLayout(field("显存模式", self.profile), 1)
        row.addLayout(field("下次启动默认输出格式", self.output_format), 1)
        form.addLayout(row)
        self.minimize = QCheckBox("没有任务时，关闭窗口后仍在系统托盘运行")
        self.minimize.setChecked(settings.minimize_to_tray)
        form.addWidget(self.minimize)
        self.column.addWidget(group)
        card, layout = panel(18, 14)
        layout.addLayout(section("本机设备", symbol="chip"))
        self.values = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(18)
        names = [
            "显卡",
            "显存",
            "算力版本",
            "显卡驱动",
            "驱动支持的 CUDA",
            "CUDA 实测",
            "半精度实测",
            "系统内存",
            "可用磁盘",
            "FFmpeg",
        ]
        for i, name in enumerate(names):
            self.values[name] = ShortLabel("", "Subhead")
            lines = vbox(4)
            lines.addWidget(label(name, "Muted"))
            lines.addWidget(self.values[name])
            grid.addLayout(lines, i // 3, i % 3, 1, 3 if name == "FFmpeg" else 1)
        layout.addLayout(grid)
        self.column.addWidget(card)
        self.column.addStretch()
        self.set_hardware(hardware)

        def persist():
            settings.memory_profile = self.profile.currentText()
            settings.output_format = self.output_format.currentText().lower()
            settings.minimize_to_tray = self.minimize.isChecked()
            settings.save(settings_path)
            self.changed.emit()

        self.profile.currentTextChanged.connect(persist)
        self.output_format.currentTextChanged.connect(persist)
        self.minimize.toggled.connect(persist)

    def set_hardware(self, hw):
        def gb(x):
            return f"{x:g} GB" if x is not None else "未知"

        entries = (
            hw.gpu or "未检测到显卡",
            gb(hw.vram_gb),
            hw.compute_capability or "未知",
            hw.driver or "未知",
            hw.cuda_reported or "未知",
            "通过" if hw.cuda_smoke else "未通过或缺少运行时",
            "通过" if hw.fp16_supported else "未验证",
            gb(hw.ram_gb),
            gb(hw.disk_free_gb),
            hw.ffmpeg or "未安装",
        )
        for view, value in zip(self.values.values(), entries, strict=True):
            view.setText("检测中…" if hw.os_name == "检测中" else value)
