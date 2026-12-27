"""Desktop shell. Pages own local editing state, the manager owns background work."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QSystemTrayIcon,
    QWidget,
)
from PySide6.QtWidgets import (
    QInputDialog as QInputDialog,
)

from opencover.adapters.backends import (
    DDSPAdapter,
    RVCAdapter,
)
from opencover.adapters.backends import (
    MSSTAdapter as MSSTAdapter,
)
from opencover.adapters.backends import (
    UVR5Adapter as UVR5Adapter,
)
from opencover.config import Settings
from opencover.core.hardware_detector import HardwareInfo
from opencover.core.job_manager import JobManager
from opencover.models.importer import ModelImporter
from opencover.models.registry import ModelRegistry
from opencover.paths import AppPaths, ffmpeg_path
from opencover.storage.database import Database

from .covers import CoverPage, LyricDevelopmentPage, LyricPage
from .design import background
from .history import STAGES, HistoryPage
from .home import HomePage
from .motion import PageTransition
from .playback import AudioPlayer
from .sidebar import PAGES, SCENES, Sidebar
from .system_pages import ComponentPage, SettingsPage
from .training_page import TrainingPage
from .voices import EditVoiceDialog, ImportVoiceDialog, VoiceManagerPage

NAV_ITEMS = [name for name, _ in PAGES]


class MainWindow(QMainWindow):
    def __init__(
        self, paths: AppPaths, settings: Settings, hardware: HardwareInfo, database: Database
    ):
        super().__init__()
        self.paths = paths
        self.app_settings = settings
        self.hardware = hardware
        self.database = database
        self._quitting = False
        self._exit_when_idle = False
        self.private_edition = (paths.root / "PRIVATE_EDITION").is_file() and not (
            paths.root / "LYRIC_EDITION"
        ).is_file()
        self.registry = ModelRegistry(paths.weights)
        self.importer = ModelImporter(paths.weights, ffmpeg_path(paths.root))
        self.jobs = JobManager(database, paths.root, self)
        self.setWindowTitle("OpenCover Studio")
        art = paths.assets / "品牌图标.jpg"
        if not art.is_file():
            art = paths.assets / "图标.jpg"
        if art.is_file():
            self.setWindowIcon(QIcon(str(art)))
        self.setMinimumSize(900, 620)
        self.resize(settings.window_width, settings.window_height)
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.sidebar = Sidebar(self.private_edition, paths.assets)
        self.nav_buttons = self.sidebar.buttons
        self.sidebar.navigate.connect(self.navigate)
        shell.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        shell.addWidget(self.stack, 1)
        self._add_pages()
        if self.private_edition:
            self.nav_buttons["改词翻唱 Beta"].hide()
            self.pages["首页"].lyric.hide()
        self.transition = PageTransition(self.stack)
        self.set_hardware(hardware)
        self.navigate(settings.last_page if settings.last_page in self.pages else "首页")
        self._tray()

    def _add_pages(self):
        home = HomePage(
            self.hardware, self.paths, self.database, self.registry, self.private_edition
        )
        cover = CoverPage(self.registry, self.app_settings)
        lyric = (
            LyricDevelopmentPage()
            if self.private_edition
            else LyricPage(self.registry, self.paths, self.app_settings)
        )
        library = VoiceManagerPage(self.registry, self.database)
        history = HistoryPage(self.database, self.paths, self.registry)
        components = ComponentPage(self.paths, self.jobs, self.database, not self.private_edition)
        settings = SettingsPage(
            self.app_settings, self.hardware, self.paths.workspace / "settings.json"
        )
        self.pages = {
            "首页": home,
            "原词翻唱": cover,
            "改词翻唱 Beta": lyric,
            "音色管理": library,
            "音色训练": TrainingPage(self.paths.root, self.jobs),
            "任务记录": history,
            "组件管理": components,
            "设置": settings,
        }
        for page in self.pages.values():
            self.stack.addWidget(page)
        home.navigate.connect(self.navigate)
        home.model_selected.connect(self.select_model)
        home.job_selected.connect(self.show_job)
        for page in (home, cover, library):
            page.import_requested.connect(self.import_voice)
        cover.start_requested.connect(self.start_job)
        if isinstance(lyric, LyricPage):
            lyric.import_requested.connect(self.import_voice)
            lyric.start_requested.connect(self.start_lyric_job)
            lyric.recognize_requested.connect(self.start_lyric_recognition)
            components.checked.connect(lambda _: lyric._refresh_generator_state())
        components.checked.connect(home.set_components)
        home.set_components(components.statuses)
        library.generate_requested.connect(self.start_preview_job)
        library.model_selected.connect(self.select_model)
        library.edit_requested.connect(self.edit_voice)
        history.cancel_requested.connect(self.jobs.cancel)
        history.rerun_requested.connect(self.rerun_job)
        history.export_requested.connect(self.export_job)
        history.records_changed.connect(home.refresh_recent)
        self.jobs.submitted.connect(history.refresh)
        self.jobs.submitted.connect(self._queue_changed)
        self.jobs.event.connect(history.update_job)
        self.jobs.event.connect(self._job_event)
        self.jobs.finished.connect(self._job_finished)
        settings.changed.connect(
            lambda: self.sidebar.set_hardware(self.hardware, self.app_settings.memory_profile)
        )

    def _queue_changed(self, *_):
        self.sidebar.set_queue(self.jobs.active_count())

    def set_hardware(self, hardware: HardwareInfo):
        self.hardware = hardware
        self.sidebar.set_hardware(hardware, self.app_settings.memory_profile)
        self.pages["首页"].set_hardware(hardware)
        self.pages["设置"].set_hardware(hardware)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sidebar"):
            self.sidebar.setFixedWidth(177 if self.width() < 1010 else 196)

    def navigate(self, name: str):
        if self.private_edition and name == "改词翻唱 Beta":
            name = "原词翻唱"
        before = self.stack.currentWidget()
        after = self.pages[name]
        if before is not None and before is not after:
            for player in before.findChildren(AudioPlayer):
                player.pause()
        backdrop, _ = SCENES[name]
        if backdrop and after.body.art.isNull():
            after.body.set_artwork(background(self.paths.assets, backdrop))
        self.transition.switch(after)
        self.sidebar.show_scene(name, self.paths.assets)
        for key, button in self.nav_buttons.items():
            button.setChecked(key == name)
        self.app_settings.last_page = name

    def show_job(self, job_id):
        self.pages["任务记录"].refresh(job_id)
        self.navigate("任务记录")

    def export_job(self, job_id, fmt):
        try:
            self.jobs.submit_export(job_id, fmt)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "无法导出音频", str(exc))
            return
        self.navigate("任务记录")

    def import_voice(self) -> None:
        dialog = ImportVoiceDialog(self.importer, self)
        dialog.imported.connect(self._models_changed)
        dialog.preview_requested.connect(self.start_preview_job)
        dialog.exec()

    def edit_voice(self, model_id: str) -> None:
        model = self.registry.get(model_id)
        if model is None:
            QMessageBox.warning(self, "找不到音色", "音色可能已被删除。")
            return
        dialog = EditVoiceDialog(self.importer, model, self)
        dialog.changed.connect(self._models_changed)
        dialog.regenerate_requested.connect(self.start_preview_job)
        dialog.exec()

    def _models_changed(self) -> None:
        home = self.pages["首页"]
        if isinstance(home, HomePage):
            home.refresh()
        page = self.pages["原词翻唱"]
        if isinstance(page, CoverPage):
            page.refresh_models()
        lyric = self.pages["改词翻唱 Beta"]
        if isinstance(lyric, LyricPage):
            lyric.refresh_models()
            lyric._refresh_generator_state()
        manager = self.pages["音色管理"]
        if isinstance(manager, VoiceManagerPage):
            manager.refresh()

    def start_job(self, payload: dict) -> None:
        from opencover.pipelines.original_cover import (
            CoverRequest,
            OriginalCoverPipeline,
        )

        try:
            model = self.registry.get(str(payload["model_id"]))
            if model is None:
                raise ValueError("音色不存在")
            request = CoverRequest.from_payload(payload, model)
            missing = OriginalCoverPipeline(self.paths.root).preflight(request)
            if missing:
                QMessageBox.warning(
                    self, "组件尚未就绪", "无法开始真实推理：\n\n" + "\n".join(missing)
                )
                return
            self.jobs.submit_original(payload)
        except Exception as exc:
            QMessageBox.warning(self, "无法创建翻唱任务", str(exc))
            return
        self.navigate("任务记录")

    def rerun_job(self, payload: dict) -> None:
        payload = dict(payload)
        kind = str(payload.pop("_kind", ""))
        if kind == "original":
            self.start_job(payload)
        elif kind == "lyric":
            if self.private_edition:
                QMessageBox.information(
                    self, "改词翻唱", "改词翻唱需要使用完整版。"
                )
            else:
                self.start_lyric_job(payload)
        elif kind == "lyric_recognition":
            self.start_lyric_recognition(str(payload["input_path"]))
        elif kind == "preview":
            self.start_preview_job(str(payload["model_id"]))
            self.navigate("任务记录")
        elif kind == "export":
            options = payload["options"]
            self.export_job(options.get("source_job_id", ""), options.get("output_format", "wav"))
        elif kind == "resource":
            options = payload.get("options", {})
            install = bool(options.get("install", True)) if isinstance(options, dict) else True
            self.jobs.submit_resource(str(payload["input_path"]), install=install)
            QMessageBox.information(self, "资源任务已创建", "已加入任务列表。")
            self.navigate("任务记录")
        elif kind == "training":
            try:
                self.jobs.submit_training(payload)
            except Exception as exc:
                QMessageBox.warning(self, "无法开始训练", str(exc))
                return
            self.navigate("任务记录")
        else:
            QMessageBox.warning(self, "无法重新生成", f"不支持的历史任务类型：{kind or '未知'}")

    def start_preview_job(self, model_id: str) -> None:
        model = self.registry.get(model_id)
        if model is None:
            QMessageBox.warning(self, "无法生成试听", "找不到所选音色。")
            return
        adapter = (
            RVCAdapter(self.paths.external_backends / "rvc")
            if model.engine == "rvc"
            else DDSPAdapter(self.paths.external_backends / "ddsp")
        )
        status = adapter.status()
        if not status.runnable:
            QMessageBox.warning(self, "无法生成试听", status.detail)
            return
        try:
            self.jobs.submit_preview(model_id)
        except Exception as exc:
            QMessageBox.critical(self, "无法生成试听", str(exc))
            return
        QMessageBox.information(self, "试听任务已创建", "已加入任务列表，可以在任务记录里查看。")

    def start_lyric_recognition(self, input_path: str) -> None:
        from opencover.pipelines.lyric_recognition import (
            LyricRecognitionPipeline,
            LyricRecognitionRequest,
        )

        page = self.pages.get("改词翻唱 Beta")
        pipeline = LyricRecognitionPipeline(self.paths.root)
        issues = pipeline.preflight(LyricRecognitionRequest(Path(input_path)))
        if issues:
            if isinstance(page, LyricPage):
                page.set_recognition_busy(False, "自动识别未就绪：" + "；".join(issues))
            QMessageBox.warning(
                self,
                "自动识词组件尚未就绪",
                "无法开始真实识别：\n\n" + "\n".join(f"• {item}" for item in issues),
            )
            return
        try:
            job_id = self.jobs.submit_lyric_recognition(input_path)
        except Exception as exc:
            if isinstance(page, LyricPage):
                page.set_recognition_busy(False, str(exc))
            QMessageBox.critical(self, "无法创建歌词识别任务", str(exc))
            return
        if isinstance(page, LyricPage):
            page.begin_recognition(job_id, input_path)

    def start_lyric_job(self, payload: dict) -> None:
        if self.private_edition:
            QMessageBox.information(self, "改词翻唱", "改词翻唱需要使用完整版。")
            return
        from opencover.pipelines.lyric_cover import (
            LyricCoverPipeline,
            LyricCoverRequest,
        )

        try:
            if payload.get("engine") == "native":
                # History can refer to a native voice from an earlier release.
                payload = {**payload, "model_id": "yue2_native"}
                model = None
            else:
                model = self.registry.get(str(payload["model_id"]))
            request = LyricCoverRequest.from_payload(payload, model)
            missing = LyricCoverPipeline(self.paths.root).preflight(request)
            if missing:
                QMessageBox.warning(
                    self, "暂时无法开始改词翻唱", "\n".join(f"• {item}" for item in missing)
                )
                return
            payload = {
                **payload,
                "options": {**payload.get("options", {}), "generator": request.generator},
            }
            self.jobs.submit_lyric(payload)
        except Exception as exc:
            QMessageBox.critical(self, "无法创建改词任务", str(exc))
            return
        self.navigate("任务记录")

    def select_model(self, engine: str, model_id: str) -> None:
        page = self.pages.get("原词翻唱")
        if not isinstance(page, CoverPage):
            return
        page.engine.setCurrentText(engine.upper())
        index = page.voice.findData(model_id)
        if index >= 0:
            page.voice.setCurrentIndex(index)
        self.navigate("原词翻唱")

    def _job_finished(self, job_id, success):
        self._queue_changed()
        self.pages["任务记录"].update_job(job_id)
        job = self.database.get_job(job_id)
        if job and job["kind"] in {"preview", "training"} and success:
            self._models_changed()
        if job and job["kind"] in {"original", "lyric"} and success:
            self.pages["首页"].refresh_recent()
        if job and job["kind"] == "lyric_recognition" and not success:
            page = self.pages["改词翻唱 Beta"]
            if isinstance(page, LyricPage):
                page.fail_recognition(
                    job_id, "自动识别未完成，" + str(job.get("error") or "请查看任务记录")
                )
        if self._exit_when_idle:
            if not self.jobs.running():
                QTimer.singleShot(0, self.close)
            return
        label = "正在处理队列" if self.jobs.running() else "当前无任务"
        self.tray.setToolTip("OpenCover Studio · " + label)
        self.tray_status_action.setText(label)
        if self.tray.isVisible() and job:
            title = "任务完成" if success else "任务未完成"
            detail = (
                Path(job["output_path"]).name
                if success and job.get("output_path")
                else str(job.get("error") or "请查看任务记录")
            )
            self.tray.showMessage(
                title,
                detail,
                QSystemTrayIcon.MessageIcon.Information
                if success
                else QSystemTrayIcon.MessageIcon.Warning,
                4000,
            )

    def _job_event(self, job_id, event):
        if event.type not in {"progress", "result"}:
            return
        if event.type == "result":
            job = self.database.get_job(job_id)
            if not job or job["kind"] != "lyric_recognition" or job["status"] != "completed":
                return
            page = self.pages.get("改词翻唱 Beta")
            if not isinstance(page, LyricPage):
                return
            try:
                lyrics = Path(str(event.path)).read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError) as exc:
                page.fail_recognition(job_id, f"无法读取识别结果，{exc}")
            else:
                if page.finish_recognition(job_id, lyrics):
                    self.navigate("改词翻唱 Beta")
            return
        label = f"{STAGES.get(event.stage, '处理中')}  ·  {event.value}%"
        self.tray.setToolTip("OpenCover Studio · " + label)
        self.tray_status_action.setText(label)

    def _tray(self):
        self.tray = QSystemTrayIcon(self)
        icon = self.windowIcon()
        self.tray.setIcon(
            icon
            if not icon.isNull()
            else self.style().standardIcon(self.style().StandardPixmap.SP_MediaVolume)
        )
        menu = QMenu(self)
        self.tray_status_action = menu.addAction("当前无任务")
        self.tray_status_action.setEnabled(False)
        menu.addAction("打开 OpenCover Studio", self._show_window)
        menu.addAction(
            "打开输出目录",
            lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(self.paths.workspace / "outputs"))
            ),
        )
        menu.addSeparator()
        menu.addAction("取消全部任务", self.jobs.cancel_all)
        menu.addAction("退出", self._request_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._show_window()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        if QSystemTrayIcon.isSystemTrayAvailable() and QApplication.platformName() != "offscreen":
            self.tray.show()
            if self.jobs.recovered_jobs:
                self.tray.showMessage(
                    "已恢复任务记录",
                    f"上次中断了 {self.jobs.recovered_jobs} 项任务，可在任务记录重新生成。",
                    QSystemTrayIcon.MessageIcon.Warning,
                    5000,
                )

    def _show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _request_quit(self):
        self._quitting = True
        if self.jobs.running():
            self._show_window()
        self.close()

    def closeEvent(self, event):
        if not self.isMaximized() and not self.isMinimized():
            self.app_settings.window_width = self.width()
            self.app_settings.window_height = self.height()
        self.app_settings.save(self.paths.workspace / "settings.json")
        if self.jobs.running():
            event.ignore()
            if self._exit_when_idle:
                return
            dialog = QMessageBox(
                QMessageBox.Icon.Question,
                "仍有未完成任务",
                "退出会中断正在运行和排队的任务。",
                parent=self,
            )
            background = (
                dialog.addButton("继续后台运行", QMessageBox.ButtonRole.AcceptRole)
                if self.tray.isVisible()
                else None
            )
            cancel = dialog.addButton("取消任务并退出", QMessageBox.ButtonRole.DestructiveRole)
            dialog.addButton("返回软件", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            clicked = dialog.clickedButton()
            if clicked is cancel:
                self._quitting = self._exit_when_idle = True
                self.setEnabled(False)
                self.jobs.cancel_all()
                if not self.jobs.running():
                    QTimer.singleShot(0, self.close)
            else:
                self._quitting = False
                if background is not None and clicked is background:
                    self.hide()
            return
        if self.app_settings.minimize_to_tray and not self._quitting and self.tray.isVisible():
            self.hide()
            event.ignore()
            return
        self.tray.hide()
        for deck in self.findChildren(AudioPlayer):
            deck.set_source(None)
        event.accept()
