"""Audio transforms and atomic export. Model adapters stay out of the mixer."""

from __future__ import annotations

import shutil
from pathlib import Path

import soundfile as sf

from opencover.adapters.base import run_checked
from opencover.core.files import staged_file
from opencover.paths import ffmpeg_path as ffmpeg_path

from .analysis import (
    AccompanimentGuardResult as AccompanimentGuardResult,
)
from .analysis import (
    AudioError,
    validate_audio,
)
from .analysis import (
    RhythmComparison as RhythmComparison,
)
from .analysis import (
    audio_cache_valid as audio_cache_valid,
)
from .analysis import (
    compare_vocal_rhythm as compare_vocal_rhythm,
)
from .analysis import (
    guard_lyric_accompaniment as guard_lyric_accompaniment,
)
from .mixing import mix_tracks as mix_tracks


def _render_wav(ffmpeg: Path, target: Path, args: list[str], channels: int) -> Path:
    with staged_file(target) as part:
        try:
            run_checked(
                [
                    str(ffmpeg.resolve()),
                    "-hide_banner",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-y",
                    *args,
                    "-ar",
                    "44100",
                    "-ac",
                    str(channels),
                    "-c:a",
                    "pcm_s24le",
                    str(part.resolve()),
                ],
                part.parent,
                timeout=1800,
            )
        except (OSError, RuntimeError) as exc:
            raise AudioError(f"FFmpeg 音频处理失败：{exc}") from exc
        validate_audio(part)
    return target


def normalize_input(source: Path, target: Path, ffmpeg: Path) -> Path:
    if source.resolve() == target.resolve():
        raise AudioError("标准化不能覆盖输入文件")
    return _render_wav(ffmpeg, target, ["-i", str(source.resolve()), "-map", "0:a:0"], 2)


def fit_audio_duration(
    source: Path,
    target: Path,
    ffmpeg: Path,
    target_duration: float,
    *,
    minimum_tempo: float = 0.80,
    maximum_tempo: float = 1.25,
    tolerance_seconds: float = 0.04,
) -> Path:
    """Fit a generated phrase without changing its pitch or formants.

    ``tempo`` is input duration divided by requested output duration.  Large
    corrections are rejected instead of turning a bad generation into a
    pitch-correct but badly smeared phrase.  Padding/trimming after Rubber Band
    only absorbs encoder and window rounding at the phrase boundary.
    """
    if target_duration <= 0:
        raise AudioError("目标短句时长无效")
    try:
        source_duration = sf.info(source).duration
    except (OSError, RuntimeError) as exc:
        raise AudioError("无法读取待校时的生成短句") from exc
    if source_duration <= 0:
        raise AudioError("生成短句没有有效时长")
    tempo = source_duration / target_duration
    if not minimum_tempo <= tempo <= maximum_tempo:
        raise AudioError(
            f"生成短句与目标时长相差过大（{source_duration:.2f}s / {target_duration:.2f}s）；"
            "为避免严重拉伸失真，请缩短新歌词或重新生成"
        )

    filters: list[str] = []
    if abs(source_duration - target_duration) > tolerance_seconds:
        filters.append(
            "rubberband="
            f"tempo={tempo:.9f}:pitch=1:transients=smooth:detector=soft:"
            "phase=independent:window=long:smoothing=on:formant=preserved:pitchq=quality"
        )
    filters.extend(
        [
            "aresample=44100",
            "aformat=sample_fmts=fltp:channel_layouts=mono",
            "apad",
            f"atrim=duration={target_duration:.9f}",
        ]
    )
    _render_wav(ffmpeg, target, ["-i", str(source.resolve()), "-af", ",".join(filters)], 1)
    actual_duration = sf.info(target).duration
    if abs(actual_duration - target_duration) > max(0.03, 2 / 44100):
        raise AudioError(f"生成短句校时结果异常（{actual_duration:.3f}s / {target_duration:.3f}s）")
    return target


def restore_vocal_detail(
    converted: Path,
    source_vocal: Path,
    target: Path,
    ffmpeg: Path,
    *,
    detail_mix: float = 0.0,
    detail_cutoff_hz: int = 4000,
    treble_db: float = 0.0,
    converted_gain: float = 1.0,
) -> Path:
    """Restore presence and air without synthesizing new harmonics.

    A steep high-passed copy of the source restores consonants and upper-formant
    transients. The converted signal still owns the fundamental, melody, vowels,
    and most of the vocal identity. Harmonic exciters are avoided because their
    added distortion can exaggerate metallic artifacts in converted vocals.
    """
    if detail_mix <= 0 and abs(treble_db) < 1e-6 and abs(converted_gain - 1.0) < 1e-6:
        return normalize_input(converted, target, ffmpeg)
    target.parent.mkdir(parents=True, exist_ok=True)
    main_filters = ["aresample=44100", "aformat=channel_layouts=mono"]
    if abs(treble_db) >= 1e-6:
        main_filters.append(f"treble=g={treble_db:g}:f=4200")
    main_filters.append(f"volume={converted_gain:g}")
    detail_filter = (
        "aresample=44100,aformat=channel_layouts=mono,"
        f"highpass=f={detail_cutoff_hz}:p=2,lowpass=f=16000:p=2,volume={detail_mix:g}"
    )
    graph = (
        f"[0:a]{','.join(main_filters)}[main];"
        f"[1:a]{detail_filter}[detail];"
        "[main][detail]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
        "alimiter=limit=0.95:level=0[out]"
    )
    return _render_wav(
        ffmpeg,
        target,
        [
            "-i",
            str(converted.resolve()),
            "-i",
            str(source_vocal.resolve()),
            "-filter_complex",
            graph,
            "-map",
            "[out]",
        ],
        1,
    )


def export_audio(source: Path, target: Path, ffmpeg: Path | None) -> Path:
    """Commit only verified audio and preserve the previous destination on failure."""
    if source.resolve() == target.resolve():
        raise AudioError("导出路径不能覆盖输入音频")
    _, _, duration = validate_audio(source)
    with staged_file(target) as part:
        _export_audio_file(source, part, ffmpeg)
        validate_audio(part, expected_duration=duration)
    return target


def _export_audio_file(source: Path, target: Path, ffmpeg: Path | None) -> None:
    suffix = target.suffix.lower()
    codecs = {
        ".wav": ["-c:a", "pcm_s24le"],
        ".flac": ["-c:a", "flac"],
        ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
    }
    if suffix not in codecs:
        raise AudioError(f"不支持的输出格式：{target.suffix}")
    if suffix == source.suffix.lower():
        shutil.copy2(source, target)
        return
    if not ffmpeg:
        raise AudioError("FFmpeg 未安装")
    try:
        run_checked(
            [
                str(ffmpeg),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source.resolve()),
                "-map",
                "0:a:0",
                *codecs[suffix],
                str(target.resolve()),
            ],
            target.parent,
            timeout=1800,
        )
    except (RuntimeError, OSError) as exc:
        raise AudioError(f"FFmpeg 导出失败：{exc}") from exc
