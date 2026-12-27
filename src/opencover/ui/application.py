"""Application lifetime. Always paint the studio before probing the CUDA runtime."""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from opencover.adapters.runtime import _runtime_python
from opencover.config import Settings
from opencover.core.hardware_detector import HardwareInfo, detect_hardware
from opencover.core.job_manager import ManagerAlreadyRunning
from opencover.logging_config import configure_logging
from opencover.paths import AppPaths, ffmpeg_path
from opencover.storage.database import Database

from .main_window import MainWindow
from .theme import apply_theme


def detecting():
    return HardwareInfo("检测中", "", None, None, None, None, None, None, "标准")


def probe_hardware(paths: AppPaths):
    ffmpeg = ffmpeg_path(paths.root)
    runtimes = [_runtime_python(paths.external_backends / name) for name in ("rvc", "ddsp", "yue2")]
    python = next((str(path) for path in runtimes if path.is_file()), None)
    return detect_hardware(str(ffmpeg) if ffmpeg else None, python, str(paths.workspace))


class ProbeSignals(QObject):
    finished = Signal(object)


class DeviceProbe(QRunnable):
    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.signals = ProbeSignals()

    def run(self):
        try:
            hardware = probe_hardware(self.paths)
        except Exception:
            logging.exception("硬件检测失败")
            hardware = HardwareInfo("未知", "", None, None, None, None, None, None, "标准")
        self.signals.finished.emit(hardware)


def probe_after_show(window):
    probe = DeviceProbe(window.paths)
    probe.signals.finished.connect(window.set_hardware, Qt.ConnectionType.QueuedConnection)
    QTimer.singleShot(0, window, lambda: QThreadPool.globalInstance().start(probe))


def check_desktop(app: QApplication, paths: AppPaths, destination: Path) -> int:
    """Exercise the packaged widgets without opening windows or the live task database."""
    from opencover.core.files import write_json

    destination = destination.resolve()
    if (
        not destination.is_relative_to(paths.workspace.resolve())
        or destination == paths.workspace.resolve()
    ):
        raise ValueError("界面检查结果必须存入项目工作区的独立子目录")
    destination.mkdir(parents=True, exist_ok=False)
    standalone = replace(paths, workspace=destination)
    database = Database(destination / "check.db")
    window = None
    try:
        window = MainWindow(standalone, Settings(minimize_to_tray=False), detecting(), database)
        window.resize(1180, 760)
        window.show()
        inventory = []
        for i, title in enumerate(window.pages, 1):
            window.navigate(title)
            app.processEvents()
            shot = window.grab()
            if shot.isNull() or not shot.save(str(destination / f"{i:02d}.png")):
                raise RuntimeError(f"{title} 无法绘制")
            inventory.append(title)
        write_json(
            destination / "verified.json",
            dict(
                platform=app.platformName(),
                pages=inventory,
                voices=len(window.registry.scan()),
                frozen=bool(getattr(sys, "frozen", False)),
                width=window.width(),
                height=window.height(),
            ),
        )
        return 0
    except Exception:
        logging.exception("本地界面检查失败")
        return 1
    finally:
        if window is not None:
            window.close()
            app.processEvents()
        database.close()


def main() -> int:
    check = len(sys.argv) == 3 and sys.argv[1] == "--check-ui"
    if check:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    QCoreApplication.setOrganizationName("OpenCover Studio")
    QCoreApplication.setApplicationName("OpenCover Studio")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    apply_theme(app)
    paths = AppPaths.discover()
    paths.ensure()
    if check:
        return check_desktop(app, paths, Path(sys.argv[2]))
    configure_logging(paths.workspace / "logs")
    icon_path = paths.assets / "品牌图标.jpg"
    if not icon_path.is_file():
        icon_path = paths.assets / "图标.jpg"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    settings = Settings.load(paths.workspace / "settings.json")
    database = Database(paths.workspace / "opencover.db")
    try:
        window = MainWindow(paths, settings, detecting(), database)
    except ManagerAlreadyRunning as exc:
        database.close()
        QMessageBox.information(None, "OpenCover Studio 已在运行", str(exc))
        return 0
    app.aboutToQuit.connect(database.close)
    window.show()
    probe_after_show(window)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
