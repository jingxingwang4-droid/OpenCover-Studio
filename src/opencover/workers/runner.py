"""Common request, event and exit-code handling for every desktop worker."""

from __future__ import annotations

import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from opencover.core.files import read_json
from opencover.core.worker_protocol import emit
from opencover.models.registry import ModelRegistry
from opencover.models.schema import VoiceModel
from opencover.pipelines.validation import PreflightError


@dataclass(frozen=True)
class WorkerJob:
    root: Path
    directory: Path
    payload: dict
    send: Callable[..., None]

    def report(self, stage: str, value: int, message: str) -> None:
        self.send("status", message=message)
        self.send("progress", stage=stage, value=value)

    def voice(self) -> VoiceModel:
        model = ModelRegistry(self.root / "weights").get(str(self.payload["model_id"]))
        if model is None:
            raise PreflightError("找不到所选音色")
        return model


def _handler(kind: str) -> tuple[Callable[[WorkerJob], Path], str]:
    # Static, lazy imports let PyInstaller find the handlers and allow source
    # and stripped distributions to run without the optional lyric modules.
    match kind:
        case "original":
            from .original_cover_worker import execute

            return execute, "WORKER_ERROR"
        case "lyric":
            from .lyric_cover_worker import execute

            return execute, "LYRIC_WORKER_ERROR"
        case "lyric_recognition":
            from .lyric_recognition_worker import execute

            return execute, "LYRIC_RECOGNITION_ERROR"
        case "preview":
            from .preview_worker import execute

            return execute, "PREVIEW_WORKER_ERROR"
        case "resource":
            from .resource_worker import execute

            return execute, "RESOURCE_ERROR"
        case "export":
            from .export_worker import execute

            return execute, "EXPORT_FAILED"
        case "training":
            from .voice_training_worker import execute

            return execute, "TRAINING_FAILED"
        case _:
            raise ValueError(f"未知任务类型：{kind}")


def run_worker(
    request_file: str,
    expected_kind: str | None = None,
    send: Callable[..., None] = emit,
) -> int:
    """Load once. Legacy per-task entry points also accept requests without a kind."""
    try:
        path = Path(request_file).resolve()
        data = read_json(path)
        if not isinstance(data, dict):
            raise ValueError("任务请求应为 JSON 对象")
    except (OSError, ValueError) as exc:
        send("error", code="BAD_REQUEST", message=str(exc))
        return 2
    kind = data.get("kind", expected_kind)
    if expected_kind and expected_kind != kind:
        send("error", code="BAD_KIND", message=f"任务类型与入口不一致：{kind}")
        return 2
    try:
        handler, error_code = _handler(kind)
    except ImportError as exc:
        send("error", code="WORKER_UNAVAILABLE", message=f"任务组件无法加载：{exc}")
        return 2
    except ValueError as exc:
        send("error", code="BAD_KIND", message=str(exc))
        return 2
    if not isinstance(data.get("root"), str) or not data["root"].strip():
        send("error", code="BAD_REQUEST", message="任务缺少项目目录")
        return 2
    if not isinstance(data.get("options", {}), dict):
        send("error", code="BAD_REQUEST", message="任务选项格式无效")
        return 2
    try:
        job = WorkerJob(Path(data["root"]).resolve(), path.parent, data, send)
        output = handler(job)
        if not output.exists():
            raise RuntimeError(f"任务未生成输出：{output}")
    except PreflightError as exc:
        send("error", code="PREFLIGHT_FAILED", message=str(exc).strip() or "任务预检失败")
        return 2
    except Exception as exc:
        from opencover.core.retry_policy import is_cuda_oom

        traceback.print_exc(file=sys.stderr)
        send(
            "error",
            code="CUDA_OOM" if is_cuda_oom(exc) else error_code,
            message=str(exc).strip() or type(exc).__name__,
        )
        return 1
    send("result", path=str(output))
    return 0


def main() -> int:
    if len(sys.argv) != 2:
        emit("error", code="BAD_ARGUMENTS", message="缺少任务请求文件")
        return 2
    return run_worker(sys.argv[1])
