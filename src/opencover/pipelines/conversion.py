"""One voice model per performance. Shared by original and edited covers."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from opencover.adapters.backends import DDSPAdapter, RVCAdapter
from opencover.adapters.base import run_checked
from opencover.adapters.voice import voice_runtime_identity
from opencover.audio.processing import restore_vocal_detail, validate_audio
from opencover.core.files import (
    atomic_copy,
    digest,
    file_hash,
    file_identity,
    module_hash,
    read_json,
    staged_file,
    write_json,
)
from opencover.core.retry_policy import (
    chunk_sizes_for_profile,
    convert_batch_with_oom_retry,
    convert_with_oom_retry,
)
from opencover.models.schema import VoiceModel

from .requests import CoverRequest, LyricCoverRequest


def voice_issues(
    root: Path, request: CoverRequest | LyricCoverRequest, rvc: RVCAdapter, ddsp: DDSPAdapter
) -> list[str]:
    voice = request.voice
    if isinstance(request, LyricCoverRequest) and request.engine == "native":
        return []
    if request.engine not in {"rvc", "ddsp"} or voice is None or voice.engine != request.engine:
        return ["音色引擎与任务引擎不匹配"]
    issues = []
    if not voice.selectable or voice.quality_status == "rejected":
        issues.append("该音色已因真实歌曲验证质量不合格而停用")
    status = (rvc if request.engine == "rvc" else ddsp).status()
    if not status.runnable:
        issues.append(status.name + "：" + status.detail)
    directory = voice.directory(root / "weights")
    if not voice.model_files:
        issues.append("音色权重缺失")
    for name in voice.model_files + voice.index_files + voice.config_files:
        if not (directory / name).is_file():
            issues.append("音色文件缺失：" + name)
    return issues


def voice_identity(root: Path, voice: VoiceModel) -> str:
    directory = voice.directory(root / "weights")
    return digest(
        voice.engine,
        voice.id,
        voice.inference_signature(),
        [
            (name, file_hash(directory / name))
            for name in voice.model_files + voice.index_files + voice.config_files
        ],
    )


def conversion_identity(
    root: Path, voice: VoiceModel, ffmpeg: Path | None, batch: Path | None = None
) -> str:
    """Only inputs to the conversion and detail restoration stages belong here."""
    return digest(
        voice_identity(root, voice),
        voice_runtime_identity(root / "external_backends" / voice.engine, voice.engine),
        file_identity(ffmpeg) if ffmpeg is not None else None,
        file_hash(batch) if batch else None,
        module_hash("opencover.pipelines.conversion"),
        module_hash("opencover.adapters.voice"),
        module_hash("opencover.audio.processing"),
        module_hash("opencover.core.retry_policy"),
    )


def convert_voice(
    root: Path,
    request: CoverRequest | LyricCoverRequest,
    source: Path,
    target: Path,
    rvc: RVCAdapter,
    ddsp: DDSPAdapter,
    notify: Callable[[str], None],
    *,
    rvc_batch_runner: Path | None = None,
    detected_gender: str = "unknown",
) -> None:
    voice = request.voice
    if voice is None:
        raise ValueError("缺少目标音色")
    directory = voice.directory(root / "weights")
    model = directory / voice.model_files[0]
    chunks = chunk_sizes_for_profile(request.memory_profile)
    target.parent.mkdir(parents=True, exist_ok=True)
    if voice.engine == "rvc":
        index = directory / voice.index_files[0] if voice.index_files else None
        if rvc_batch_runner is not None:
            batch = target.parent / "request.json"
            write_json(
                batch,
                {
                    "model": str(model),
                    "index": str(index or ""),
                    "pitch": request.pitch,
                    **voice.rvc_options(),
                    "items": [{"input": str(source), "output": str(target)}],
                },
            )
            convert_batch_with_oom_retry(
                batch, lambda path: rvc.convert_batch(path, rvc_batch_runner), notify, chunks
            )
        else:

            def infer_rvc(chunk, output):
                return rvc.convert(chunk, output, model, request.pitch, index, **voice.rvc_options())

            convert_with_oom_retry(source, target, infer_rvc, notify, chunks)
    else:
        config = directory / voice.config_files[0] if voice.config_files else None
        options = voice.ddsp_options()
        if detected_gender == "male":
            options["f0_min"] = min(options["f0_min"], 40)

        def infer_ddsp(chunk, output):
            return ddsp.convert(chunk, output, model, request.pitch, config, **options)

        convert_with_oom_retry(source, target, infer_ddsp, notify, chunks)
    validate_audio(target, require_signal=True, expected_duration=sf.info(source).duration)


def restore_detail(voice: VoiceModel, raw: Path, reference: Path, output: Path, ffmpeg: Path) -> None:
    restore_vocal_detail(
        raw,
        reference,
        output,
        ffmpeg,
        detail_mix=voice.source_detail_mix or 0.0,
        detail_cutoff_hz=voice.source_detail_cutoff_hz or 4000,
        treble_db=voice.converted_treble_db or 0.0,
        converted_gain=voice.converted_gain or 1.0,
    )
    validate_audio(output, require_signal=True, expected_duration=sf.info(reference).duration)


def match_vocal_timeline(track: Path, reference: Path) -> None:
    """Correct only the tail rounded by the converter's analysis hop, never stretch the voice."""
    original = sf.info(reference)
    converted = sf.info(track)
    if converted.samplerate != original.samplerate:
        raise RuntimeError("转声后采样率与参考音轨不一致")
    missing = original.frames - converted.frames
    if not missing:
        return
    if abs(missing) > original.samplerate // 10:
        raise RuntimeError("转声后时长与参考音轨相差超过 100ms")
    with staged_file(track) as temporary:
        with sf.SoundFile(
            temporary, "w", converted.samplerate, converted.channels, subtype=converted.subtype
        ) as output:
            # Stream long performances and keep every retained sample at its original index.
            for block in sf.blocks(
                track, blocksize=65536, frames=min(converted.frames, original.frames)
            ):
                output.write(block)
            if missing > 0:
                output.write(np.zeros((missing, converted.channels), dtype=np.float32))
            if output.tell() != original.frames:
                raise RuntimeError("转声音轨未能对齐原曲帧数")
        validate_audio(temporary, require_signal=True, expected_duration=original.duration)


def native_vocal(source: Path, target: Path, pitch: int, ffmpeg: Path | None) -> None:
    if not pitch:
        atomic_copy(source, target)
        return
    if not ffmpeg:
        raise RuntimeError("FFmpeg 未安装")
    factor = 2.0 ** (pitch / 12)
    info = sf.info(source)
    rate, frames = info.samplerate, info.frames
    target.parent.mkdir(parents=True, exist_ok=True)
    run_checked(
        [
            str(ffmpeg),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-af",
            f"asetrate={rate * factor:.8f},aresample={rate},atempo={1 / factor:.8f},"
            f"apad=whole_len={frames},atrim=end_sample={frames}",
            "-ac",
            "2",
            "-c:a",
            "pcm_s24le",
            str(target),
        ],
        source.parent,
    )
    validate_audio(target, require_signal=True, expected_duration=info.duration)


def reuse_conversion(cached: Path, output: Path, duration: float) -> bool:
    try:
        marker = read_json(cached.with_name("complete.json"))
        if marker["sha256"] != file_hash(cached):
            return False
        validate_audio(cached, require_signal=True, expected_duration=duration)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return False
    atomic_copy(cached, output)
    return True
