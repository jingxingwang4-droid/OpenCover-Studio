"""Utilities for desktop worker processes. No application/model imports here."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer
from shiboken6 import isValid


def worker_command(root: Path, request: Path) -> tuple[str, list[str]]:
    if not getattr(sys, "frozen", False):
        python = Path(sys.executable)
        # pythonw has no stdout on some Windows builds, so use hidden python.exe for JSONL.
        if python.name.casefold() == "pythonw.exe" and python.with_name("python.exe").is_file():
            python = python.with_name("python.exe")
        return str(python), ["-u", "-m", "opencover.workers", str(request)]
    worker = root / "OpenCoverStudioWorker.exe"
    if not worker.is_file():
        raise FileNotFoundError("发行包缺少 OpenCoverStudioWorker.exe")
    return str(worker), [str(request)]


def worker_process(parent: QObject, root: Path) -> QProcess:
    process_temp = root / "workspace/tmp/worker_processes"
    process_temp.mkdir(parents=True, exist_ok=True)
    environment = QProcessEnvironment.systemEnvironment()
    current = environment.value("PYTHONPATH")
    environment.insert("PYTHONPATH", os.pathsep.join(filter(None, (str(root / "src"), current))))
    environment.insert("PYTHONUTF8", "1")
    environment.insert("PYTHONIOENCODING", "utf-8")
    for key in ("TEMP", "TMP", "TMPDIR"):
        environment.insert(key, str(process_temp))
    process = QProcess(parent)
    if os.name == "nt" and hasattr(process, "setCreateProcessArgumentsModifier"):

        def hide_console(arguments):
            arguments.flags |= 0x08000000  # CREATE_NO_WINDOW

        process.setCreateProcessArgumentsModifier(hide_console)
    if os.name == "nt":
        from .windows_job import WorkerTree

        tree = WorkerTree()
        process.tree = tree
        process.started.connect(lambda: tree.attach(int(process.processId())))
        process.finished.connect(tree.close)
        process.destroyed.connect(tree.close)
    process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
    process.setWorkingDirectory(str(root))
    process.setProcessEnvironment(environment)
    return process


def terminate_tree(parent: QObject, process: QProcess) -> None:
    """Asynchronously terminate this worker's tree. Never wait for taskkill on the UI thread."""
    if process.state() == QProcess.ProcessState.NotRunning:
        return
    if process.state() == QProcess.ProcessState.Starting:
        process.started.connect(lambda: terminate_tree(parent, process))
        return
    pid = int(process.processId())
    if os.name != "nt" or pid <= 0:
        process.kill()
        return

    tree = getattr(process, "tree", None)
    if tree is not None and tree.cancel():
        return

    # Restricted hosts can reject nested job objects. Bound the time spent
    # waiting for the system helper and never follow a reused PID.
    killer = QProcess(parent)
    timer = QTimer(killer)
    timer.setSingleShot(True)

    def finish(*_) -> None:
        # The worker may have completed while the helper was starting.
        if not isValid(killer):
            return
        timer.stop()
        if isValid(process) and int(process.processId()) == pid:
            process.kill()
        killer.deleteLater()

    timer.timeout.connect(killer.kill)
    timer.start(2500)

    killer.finished.connect(finish)
    killer.errorOccurred.connect(
        lambda error: finish() if error == QProcess.ProcessError.FailedToStart else None
    )
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    killer.start(str(system / "taskkill.exe"), ["/PID", str(pid), "/T", "/F"])
