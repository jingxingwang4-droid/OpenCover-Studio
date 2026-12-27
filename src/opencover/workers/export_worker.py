"""Format-only exports never require a separator, model or GPU."""

from __future__ import annotations

from pathlib import Path

from opencover.audio.processing import export_audio, ffmpeg_path, validate_audio
from opencover.core.files import digest, file_hash, write_json
from opencover.pipelines.validation import PreflightError

from .runner import WorkerJob


def execute(job: WorkerJob) -> Path:
    options = job.payload.get("options", {})
    source = Path(job.payload["input_path"])
    fmt = str(options.get("output_format", "wav")).lower()
    if not source.is_file():
        raise PreflightError("找不到混音文件，请检查任务记录中的路径")
    if fmt not in {"wav", "flac", "mp3"}:
        raise PreflightError("输出格式必须是 WAV、FLAC 或 MP3")
    ffmpeg = ffmpeg_path(job.root)
    if not ffmpeg and not (fmt == "wav" and source.suffix.lower() == ".wav"):
        raise PreflightError("缺少 FFmpeg，无法转换格式")
    token = digest(str(job.directory.resolve()))[:10]
    title = Path(str(options.get("title") or source.stem)).name
    if not title or any(char in title for char in '<>:"/\\|?*'):
        raise PreflightError("导出文件名无效")
    output = job.root / "workspace/outputs" / f"{title[:100]}_{token}.{fmt}"
    job.report("validate", 10, "正在校验已有混音")
    _, _, duration = validate_audio(source, require_signal=True)
    job.report("export", 40, f"正在从混音导出 {fmt.upper()}")
    export_audio(source, output, ffmpeg)
    write_json(
        job.directory / "validation.json",
        dict(
            workflow="export",
            input_duration=duration,
            source=str(source),
            output=str(output),
            source_job_id=options.get("source_job_id"),
            sha256=file_hash(output),
        ),
    )
    job.report("export", 100, "格式转换完成")
    return output
