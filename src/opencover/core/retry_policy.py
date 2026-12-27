from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from opencover.audio.processing import validate_audio


OOM_MARKERS = (
    "cuda out of memory", "cuda error: out of memory", "cudnn_status_alloc_failed",
    "cublas_status_alloc_failed", "hip out of memory", "显存不足", "内存分配失败",
)

PROFILE_CHUNKS: dict[str, tuple[float, ...]] = {
    "极低": (15.0, 8.0), "低": (20.0, 10.0), "标准": (30.0, 15.0), "高质量": (45.0, 20.0),
}


def chunk_sizes_for_profile(profile: str) -> tuple[float, ...]:
    return PROFILE_CHUNKS.get(profile, PROFILE_CHUNKS["标准"])


def is_cuda_oom(error: BaseException | str) -> bool:
    message = str(error).casefold()
    return any(marker in message for marker in OOM_MARKERS)


def _chunked_conversion(
    input_audio: Path,
    output_audio: Path,
    converter: Callable[[Path, Path], object],
    chunk_seconds: float,
) -> Path:
    source, input_rate = sf.read(input_audio, always_2d=True, dtype="float32")
    if not len(source):
        raise RuntimeError("无法对空音频执行显存降级")
    chunk_frames = max(input_rate * 2, round(chunk_seconds * input_rate))
    overlap_frames = min(round(0.10 * input_rate), chunk_frames // 8)
    retry_dir = output_audio.parent / f"oom_retry_{int(chunk_seconds)}s"
    retry_dir.mkdir(parents=True, exist_ok=True)
    combined: np.ndarray | None = None
    output_rate: int | None = None
    cursor = 0
    index = 0
    while cursor < len(source):
        begin = max(0, cursor - overlap_frames if cursor else 0)
        end = min(len(source), cursor + chunk_frames)
        chunk_input = retry_dir / f"input_{index:04d}.wav"
        chunk_output = retry_dir / f"output_{index:04d}.wav"
        sf.write(chunk_input, source[begin:end], input_rate, subtype="PCM_24")
        converter(chunk_input, chunk_output)
        values, rate = sf.read(chunk_output, always_2d=True, dtype="float32")
        if output_rate is None:
            output_rate = rate
        if rate != output_rate or (combined is not None and values.shape[1] != combined.shape[1]):
            raise RuntimeError("显存降级分段输出的采样率或声道不一致")
        if combined is None:
            combined = values
        else:
            overlap = min(round(overlap_frames * rate / input_rate), len(combined), len(values))
            if overlap:
                fade = np.linspace(0.0, 1.0, overlap, endpoint=False, dtype=np.float32)[:, None]
                combined[-overlap:] = combined[-overlap:] * (1.0 - fade) + values[:overlap] * fade
            combined = np.concatenate((combined, values[overlap:]), axis=0)
        cursor = end
        index += 1
    assert combined is not None and output_rate is not None
    output_audio.parent.mkdir(parents=True, exist_ok=True)
    sf.write(output_audio, combined, output_rate, subtype="PCM_24")
    validate_audio(output_audio)
    return output_audio


def convert_with_oom_retry(
    input_audio: Path,
    output_audio: Path,
    converter: Callable[[Path, Path], object],
    notify: Callable[[str], None] | None = None,
    chunk_sizes: tuple[float, ...] = (30.0, 15.0),
) -> Path:
    """Run conversion once, then retry OOM failures with two bounded chunk sizes.

    Each backend invocation is a child process. A failed invocation exits before the
    retry begins, which releases its CUDA context instead of retaining a poisoned model.
    """
    try:
        converter(input_audio, output_audio)
        validate_audio(output_audio)
        return output_audio
    except Exception as exc:
        if not is_cuda_oom(exc):
            raise
        last_error: Exception = exc
    for attempt, seconds in enumerate(chunk_sizes, start=1):
        if notify:
            notify(f"检测到显存不足；后端进程已退出，正在以 {seconds:g} 秒分段重试（{attempt}/{len(chunk_sizes)}）")
        try:
            return _chunked_conversion(input_audio, output_audio, converter, seconds)
        except Exception as exc:
            last_error = exc
            if not is_cuda_oom(exc):
                raise
    raise RuntimeError(f"CUDA_OOM：已完成 {len(chunk_sizes)} 次分段降级重试，仍然显存不足：{last_error}") from last_error


def convert_batch_with_oom_retry(
    request_file: Path, converter: Callable[[Path], None],
    notify: Callable[[str], None] | None = None,
    chunk_sizes: tuple[float, ...] = (30.0, 15.0),
) -> None:
    """Retry a batch with one model load per attempt, including all its chunks."""
    request = json.loads(request_file.read_text(encoding='utf-8'))

    def validate_outputs():
        for item in request['items']:
            duration = validate_audio(Path(item['input']))[2]
            validate_audio(Path(item['output']), require_signal=True, expected_duration=duration)

    try:
        converter(request_file)
        validate_outputs()
        return
    except Exception as exc:
        if not is_cuda_oom(exc):
            raise
        last_error = exc
    for attempt, seconds in enumerate(chunk_sizes, 1):
        if notify:
            notify(f'检测到显存不足，正在以 {seconds:g} 秒分段批量重试（{attempt}/{len(chunk_sizes)}）')
        directory = request_file.parent / f'oom_retry_{seconds:g}s'
        directory.mkdir(parents=True, exist_ok=True)
        try:
            chunks, groups = [], []
            for item_index, item in enumerate(request['items']):
                source, input_rate = sf.read(item['input'], dtype='float32', always_2d=True)
                step = max(input_rate * 2, round(seconds * input_rate))
                overlap = round(.1 * input_rate)
                group = []
                for chunk_index, cursor in enumerate(range(0, len(source), step)):
                    begin, end = max(0, cursor - overlap), min(len(source), cursor + step)
                    stem = f'{item_index:03d}_{chunk_index:04d}'
                    chunk_input = directory / f'{stem}_input.wav'
                    chunk_output = directory / f'{stem}_output.wav'
                    sf.write(chunk_input, source[begin:end], input_rate, subtype='PCM_24')
                    chunk_output.unlink(missing_ok=True)
                    chunks.append(dict(input=str(chunk_input), output=str(chunk_output)))
                    group.append((chunk_output, begin, end, cursor))
                groups.append((item, input_rate, len(source), group))
            retry_request = directory / 'request.json'
            retry_request.write_text(json.dumps({**request, 'items': chunks}, ensure_ascii=False), encoding='utf-8')
            converter(retry_request)
            for item, input_rate, length, group in groups:
                combined = None
                output_rate = None
                for path, begin, end, cursor in group:
                    validate_audio(path, expected_duration=(end-begin)/input_rate)
                    values, rate = sf.read(path, always_2d=True, dtype='float32')
                    if combined is None:
                        output_rate = rate
                        combined = np.zeros((round(length*rate/input_rate), values.shape[1]), dtype='float32')
                    if rate != output_rate or values.shape[1] != combined.shape[1]:
                        raise RuntimeError('显存降级分段输出的采样率或声道不一致')
                    a, b = round(begin*rate/input_rate), round(end*rate/input_rate)
                    wanted = b-a
                    values = np.pad(values[:wanted], ((0, max(0, wanted-len(values))), (0, 0)))
                    overlap_length = round(cursor*rate/input_rate)-a
                    if overlap_length:
                        fade = np.linspace(0, 1, overlap_length, endpoint=False, dtype='float32')[:, None]
                        values[:overlap_length] = combined[a:a+overlap_length]*(1-fade) + values[:overlap_length]*fade
                    combined[a:b] = values
                if combined is None:
                    raise RuntimeError('无法对空音频执行显存降级')
                sf.write(item['output'], combined, output_rate, subtype='PCM_24')
            validate_outputs()
            return
        except Exception as exc:
            if not is_cuda_oom(exc):
                raise
            last_error = exc
    raise RuntimeError(f'CUDA_OOM：已完成 {len(chunk_sizes)} 次批量分段重试，仍然显存不足：{last_error}') from last_error
