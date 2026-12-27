"""Qt process lifecycle, durable task states and UTF-8 worker streams."""

from __future__ import annotations

import logging
import uuid
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QProcess, QTimer, Signal

from opencover.models.registry import ModelRegistry
from opencover.pipelines.requests import lyric_options
from opencover.pipelines.validation import PreflightError
from opencover.storage.database import Database

from .files import write_json
from .job_history import snapshot_lyric_midi as snapshot_lyric_midi
from .job_stream import append_log, lines
from .processes import terminate_tree, worker_command, worker_process
from .worker_protocol import WorkerEvent

LOG = logging.getLogger(__name__)
ACTIVE = ("pending", "running")


class ManagerAlreadyRunning(RuntimeError):
    pass


class JobManager(QObject):
    """Persist requests before launching them. Only one model may own the local GPU."""

    submitted = Signal(str)
    event = Signal(str, object)
    finished = Signal(str, bool)

    def __init__(self, database: Database, root: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.database = database
        self.root = root.resolve()
        self.jobs_dir = self.root / "workspace/jobs"
        # Acquire before recovering records: another live manager owns its jobs.
        self._instance_lock = QLockFile(str(database.path.resolve()) + ".manager.lock")
        self._instance_lock.setStaleLockTime(0)
        if not self._instance_lock.tryLock(0):
            raise ManagerAlreadyRunning(
                "此工作目录已有 OpenCover Studio 在运行，请使用已打开的窗口或托盘图标。"
            )
        self.destroyed.connect(self._instance_lock.unlock)
        self.recovered_jobs = database.recover_interrupted_jobs()
        self.processes: dict[str, QProcess] = {}
        self.buffers: dict[str, bytes] = {}
        self._errors: dict[str, bytes] = {}
        self._results: dict[str, WorkerEvent] = {}
        self._pending: OrderedDict[str, Path] = OrderedDict()
        self._cancelled: set[str] = set()
        self._progress: dict[str, tuple[str | None, int | None]] = {}
        self._drain_timer = QTimer(self)
        self._drain_timer.setSingleShot(True)
        self._drain_timer.timeout.connect(self._drain)

    def submit_original(self, payload: dict[str, object]) -> str:
        return self._submit("original", payload)

    def submit_training(self, payload: dict[str, object]) -> str:
        from opencover.pipelines.voice_training import VoiceTrainingPipeline

        VoiceTrainingPipeline(self.root).preflight(
            Path(str(payload["input_path"])), payload.get("options", {})
        )
        return self._submit("training", {**payload, "engine": "rvc", "model_id": "training"})

    def submit_preview(self, model_id: str) -> str:
        model = ModelRegistry(self.root / "weights").get(model_id)
        if model is None:
            raise ValueError("找不到所选音色")
        source_dir = self.root / "assets/preview_sources"
        names = ("jingque_first_line.wav", "neutral_melody.wav")
        source = next((source_dir / name for name in names if (source_dir / name).is_file()), None)
        if source is None:
            raise FileNotFoundError("标准试听干声未安装")
        return self._submit(
            "preview", {"input_path": str(source), "engine": model.engine, "model_id": model.id}
        )

    def submit_lyric(self, payload: dict[str, object]) -> str:
        try:
            options = lyric_options(payload)
        except PreflightError as exc:
            raise ValueError(str(exc)) from exc
        return self._submit("lyric", {**payload, "options": options})

    def submit_lyric_recognition(self, input_path: str) -> str:
        return self._submit(
            "lyric_recognition",
            {
                "input_path": input_path,
                "engine": "vocalparse",
                "model_id": "vocalparse",
            },
        )

    def submit_export(self, source_job_id: str, output_format: str) -> str:
        source = self.database.get_job(source_job_id)
        if (
            not source
            or source["kind"] not in {"original", "lyric", "export"}
            or source["status"] != "completed"
        ):
            raise ValueError("请选择一首已完成的翻唱")
        from opencover.core.job_history import export_source

        path = export_source(self.jobs_dir, source)
        return self._submit(
            "export",
            dict(
                input_path=str(path),
                engine=source["engine"],
                model_id=source["model_id"],
                options=dict(
                    output_format=output_format.lower(),
                    source_job_id=source_job_id,
                    title=Path(str(source["output_path"])).stem,
                ),
            ),
        )

    def submit_resource(self, resource_id: str, *, install: bool = True) -> str:
        return self._submit(
            "resource",
            {
                "input_path": resource_id,
                "engine": "resource",
                "model_id": resource_id,
                "options": {"install": install},
            },
        )

    def _submit(self, kind: str, payload: dict[str, object]) -> str:
        job_id = uuid.uuid4().hex
        record = {"options": {}, **payload, "id": job_id, "kind": kind, "root": str(self.root)}
        job_dir = self.jobs_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=False)
        request_path = job_dir / "request.json"
        # Never leave a pending database row for a request that failed to serialize.
        try:
            write_json(request_path, record)
            self.database.create_job(record)
        except Exception:
            request_path.unlink(missing_ok=True)
            job_dir.rmdir()
            raise
        self._append_log(job_id, "manager", f"job={job_id} kind={kind} worker=opencover.workers")
        if self.processes or self._pending:
            self._pending[job_id] = request_path
            self._append_log(job_id, "manager", f"queued={len(self._pending)}")
        else:
            self._launch(job_id, request_path)
        self.submitted.emit(job_id)
        return job_id

    def _launch(self, job_id: str, request_path: Path) -> None:
        try:
            program, arguments = self._command(request_path)
            process = self._new_process(job_id)
            self.processes[job_id] = process
            self.buffers[job_id] = b""
            self._errors[job_id] = b""
            if not self.database.update_job(
                job_id, only_if=("pending",), status="running", stage="validate"
            ):
                raise RuntimeError("任务已经取消或删除")
            process.start(program, arguments)
        except Exception as exc:
            self._launch_failed(job_id, str(exc))
            self._release(job_id)
            raise

    def _drain(self) -> None:
        # Turn an asynchronous launch failure into one failed job and continue in order.
        if self.processes or not self._pending:
            return
        job_id, request = self._pending.popitem(last=False)
        try:
            self._launch(job_id, request)
        except Exception:
            LOG.exception("排队任务启动失败 %s", job_id)
            self.finished.emit(job_id, False)
            self._drain_timer.start(0)
        else:
            self.event.emit(job_id, WorkerEvent(type="status", message="正在检查任务"))

    def _command(self, request_path: Path) -> tuple[str, list[str]]:
        return worker_command(self.root, request_path)

    def _new_process(self, job_id: str) -> QProcess:
        process = worker_process(self, self.root)
        process.readyReadStandardOutput.connect(lambda: self._read(job_id))
        process.readyReadStandardError.connect(lambda: self._read_error(job_id))
        process.finished.connect(
            lambda code, status: self._done(
                job_id,
                code if status == QProcess.ExitStatus.NormalExit else code or -1,
            )
        )
        process.errorOccurred.connect(lambda error: self._process_error(job_id, error))
        return process

    def cancel(self, job_id: str) -> None:
        if job_id not in self._pending and job_id not in self.processes:
            return
        if not self.database.update_job(job_id, only_if=ACTIVE, status="cancelled", error="用户取消"):
            return
        self._append_log(job_id, "manager", "cancelled")
        if self._pending.pop(job_id, None) is not None:
            self.finished.emit(job_id, False)
            return
        self._cancelled.add(job_id)
        terminate_tree(self, self.processes[job_id])

    def cancel_all(self) -> None:
        # Remove queued work first so a fast exit cannot start a new worker.
        for job_id in (*self._pending, *self.processes):
            self.cancel(job_id)

    def position(self, job_id: str) -> int:
        """One-based waiting position or zero for jobs outside the waiting list."""
        return next((i for i, key in enumerate(self._pending, 1) if key == job_id), 0)

    def active_count(self) -> int:
        return len(self.processes) + len(self._pending)

    def running(self) -> bool:
        return bool(self.processes or self._pending)

    def _read(self, job_id: str) -> None:
        process = self.processes.get(job_id)
        if process is not None:
            self._consume(job_id, "stdout", bytes(process.readAllStandardOutput()))

    def _read_error(self, job_id: str) -> None:
        process = self.processes.get(job_id)
        if process is not None:
            self._consume(job_id, "stderr", bytes(process.readAllStandardError()))

    def _consume(self, job_id: str, channel: str, chunk: bytes) -> None:
        records = lines(self.buffers if channel == "stdout" else self._errors, job_id, chunk)
        append_log(self.jobs_dir / job_id / "worker.log", channel, records)
        if channel == "stderr":
            for line in records:
                LOG.error("worker %s stderr: %s", job_id, line)
            return
        for line in records:
            if job_id in self._cancelled:
                continue
            try:
                event = WorkerEvent.parse_line(line)
            except ValueError:
                LOG.warning("无效 worker 输出: %s", line[:500])
                continue
            # Output is provisional until the process exits cleanly. Even an error
            # following a result should be retained instead of publishing success.
            if event.type == "result":
                self._results.setdefault(job_id, event)
                continue
            if event.type == "error":
                self._results.pop(job_id, None)
            elif job_id in self._results:
                continue
            if event.type == "progress":
                state = (event.stage, event.value)
                if self._progress.get(job_id) == state:
                    continue
                self._progress[job_id] = state
            fields = event.job_update()
            if fields and not self.database.update_job(job_id, only_if=ACTIVE, **fields):
                continue
            self.event.emit(job_id, event)

    def _done(self, job_id: str, exit_code: int) -> None:
        if job_id not in self.processes:
            return
        self._read(job_id)
        self._read_error(job_id)
        # A final, otherwise valid JSON event need not have a trailing newline.
        if self.buffers.get(job_id):
            self._consume(job_id, "stdout", b"\n")
        if self._errors.get(job_id):
            self._consume(job_id, "stderr", b"\n")
        if job_id not in self.processes:
            return
        result = self._results.get(job_id)
        if exit_code:
            self.database.update_job(
                job_id,
                only_if=(*ACTIVE, "completed"),
                status="failed",
                output_path=None,
                error=f"工作进程异常退出（{exit_code}）",
            )
        elif result:
            if not self.database.update_job(job_id, only_if=ACTIVE, **result.job_update()):
                result = None
        else:
            self.database.update_job(
                job_id,
                only_if=ACTIVE,
                status="failed",
                error="工作进程已退出，未返回有效结果",
            )
        row = self.database.get_job(job_id)
        success = bool(row and row["status"] == "completed" and exit_code == 0)
        self._append_log(job_id, "manager", f"process_exit={exit_code} success={success}")
        self._release(job_id)
        if success and result is not None:
            self.event.emit(job_id, result)
        self.finished.emit(job_id, success)
        if self._pending:
            self._drain_timer.start(0)

    def _release(self, job_id: str) -> None:
        process = self.processes.pop(job_id, None)
        self.buffers.pop(job_id, None)
        self._errors.pop(job_id, None)
        self._cancelled.discard(job_id)
        self._progress.pop(job_id, None)
        self._results.pop(job_id, None)
        if process is not None:
            process.deleteLater()

    def _launch_failed(self, job_id: str, detail: str) -> None:
        message = "工作进程无法启动：" + detail
        self._append_log(job_id, "manager", message)
        self.database.update_job(job_id, only_if=ACTIVE, status="failed", error=message)

    def _process_error(self, job_id: str, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart and job_id in self.processes:
            self._launch_failed(job_id, self.processes[job_id].errorString())
            self._done(job_id, -1)

    def _append_log(self, job_id: str, channel: str, content: str) -> None:
        append_log(self.jobs_dir / job_id / "worker.log", channel, [content] if content else [])
