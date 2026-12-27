"""Validation, leakage checks and rhythm diagnostics on local audio."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class AccompanimentGuardResult:
    muted: bool
    source_correlation: float
    vocal_correlation: float
    accompaniment_source_ratio: float
    vocal_source_ratio: float


@dataclass(frozen=True)
class RhythmComparison:
    score: float
    envelope_correlation: float
    onset_correlation: float
    reliable: bool


def validate_audio(
    path: Path, *, require_signal: bool = False, expected_duration: float | None = None
) -> tuple[int, int, float]:
    try:
        info = sf.info(path)
    except (OSError, RuntimeError) as exc:
        raise AudioError("无法读取音频") from exc
    if info.frames <= 0 or info.samplerate < 8000 or info.channels not in {1, 2}:
        raise AudioError("音频参数不受支持")
    if expected_duration is not None and abs(info.duration - expected_duration) > 0.1:
        raise AudioError("音频输出时长与输入不一致")
    peak = 0.0
    frames = 0
    try:
        for block in sf.blocks(path, blocksize=65536, dtype="float32", always_2d=True):
            if not np.isfinite(block).all():
                raise AudioError("音频包含无效采样值")
            frames += len(block)
            peak = max(peak, float(np.max(np.abs(block))))
    except AudioError:
        raise
    except (OSError, RuntimeError) as exc:
        raise AudioError("音频数据损坏或无法完整解码") from exc
    if frames != info.frames:
        raise AudioError("音频数据不完整")
    if require_signal and peak <= 1e-7:
        raise AudioError("音频输出为静音")
    return info.samplerate, info.channels, info.duration


def audio_cache_valid(
    path: Path, *, require_signal: bool = False, expected_duration: float | None = None
) -> bool:
    try:
        validate_audio(path, require_signal=require_signal, expected_duration=expected_duration)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def guard_lyric_accompaniment(
    source_mix_path: Path,
    vocal_path: Path,
    accompaniment_path: Path,
    output: Path,
) -> AccompanimentGuardResult:
    """Remove a separator's fake accompaniment when it is really scaled lead vocal.

    Vocal separators can return a quiet, near-identical copy of a dry vocal in
    their ``Instrumental`` stem.  Loudness normalization would then amplify and
    mix the original singer straight back into a changed-lyrics result.  The
    guard only mutes the stem when both separator outputs still closely follow a
    vocal-dominated source; ordinary music accompaniment is preserved.
    """
    source, source_rate = sf.read(source_mix_path, always_2d=True, dtype="float32")
    vocal, vocal_rate = sf.read(vocal_path, always_2d=True, dtype="float32")
    accompaniment, accompaniment_rate = sf.read(accompaniment_path, always_2d=True, dtype="float32")
    if len({source_rate, vocal_rate, accompaniment_rate}) != 1:
        raise AudioError("伴奏残留检测前采样率必须一致")

    length = min(len(source), len(vocal), len(accompaniment))
    if length <= 0:
        raise AudioError("伴奏残留检测收到空音频")
    source_mono = np.mean(source[:length], axis=1, dtype=np.float32)
    vocal_mono = np.mean(vocal[:length], axis=1, dtype=np.float32)
    accompaniment_mono = np.mean(accompaniment[:length], axis=1, dtype=np.float32)

    def rms(values: np.ndarray) -> float:
        return float(np.sqrt(np.mean(np.square(values, dtype=np.float64))))

    def correlation(left: np.ndarray, right: np.ndarray) -> float:
        left_centered = left.astype(np.float64) - float(np.mean(left))
        right_centered = right.astype(np.float64) - float(np.mean(right))
        denominator = float(np.linalg.norm(left_centered) * np.linalg.norm(right_centered))
        if denominator <= 1e-12:
            return 0.0
        return abs(float(np.dot(left_centered, right_centered) / denominator))

    source_rms = rms(source_mono)
    vocal_rms = rms(vocal_mono)
    accompaniment_rms = rms(accompaniment_mono)
    source_correlation = correlation(source_mono, accompaniment_mono)
    vocal_correlation = correlation(source_mono, vocal_mono)
    vocal_source_ratio = vocal_rms / max(source_rms, 1e-12)
    accompaniment_source_ratio = accompaniment_rms / max(source_rms, 1e-12)
    muted = (
        source_rms > 1e-5
        and source_correlation >= 0.985
        and vocal_correlation >= 0.75
        and vocal_source_ratio >= 0.35
        and accompaniment_source_ratio <= 0.65
    )

    guarded = np.zeros_like(accompaniment) if muted else accompaniment
    output.parent.mkdir(parents=True, exist_ok=True)
    sf.write(output, guarded, accompaniment_rate, subtype="PCM_24")
    validate_audio(output)
    return AccompanimentGuardResult(
        muted=muted,
        source_correlation=source_correlation,
        vocal_correlation=vocal_correlation,
        accompaniment_source_ratio=accompaniment_source_ratio,
        vocal_source_ratio=vocal_source_ratio,
    )


def compare_vocal_rhythm(
    source_path: Path, candidate_path: Path, *, points: int = 500
) -> RhythmComparison:
    """Compare phrase-internal energy attacks after normalizing total duration.

    This deliberately ignores waveform phase and timbre.  A changed lyric can
    sound completely different while still placing syllable attacks and rests
    at the same relative times.  Conversely, merely stretching a freely timed
    phrase to the correct total duration cannot inflate this score.
    """
    if points < 50:
        raise ValueError("节奏比较采样点过少")

    def normalized_features(path: Path) -> tuple[np.ndarray, np.ndarray]:
        audio, rate = sf.read(path, always_2d=True, dtype="float32")
        mono = np.mean(audio, axis=1, dtype=np.float32)
        window = max(32, round(rate * 0.040))
        hop = max(1, round(rate * 0.010))
        if len(mono) < window:
            return np.zeros(points, dtype=np.float64), np.zeros(points, dtype=np.float64)
        starts = np.arange(0, len(mono) - window + 1, hop)
        envelope = np.asarray(
            [
                np.sqrt(np.mean(np.square(mono[start : start + window]), dtype=np.float64))
                for start in starts
            ]
        )
        positions = np.linspace(0.0, max(0, len(envelope) - 1), points)
        envelope = np.interp(positions, np.arange(len(envelope)), envelope)
        log_envelope = np.log(envelope + max(1e-6, float(np.max(envelope)) * 1e-4))
        onset = np.maximum(0.0, np.diff(log_envelope, prepend=log_envelope[0]))
        onset = np.convolve(onset, np.ones(3, dtype=np.float64) / 3.0, mode="same")
        return log_envelope, onset

    def correlation(left: np.ndarray, right: np.ndarray) -> float:
        left = left - float(np.mean(left))
        right = right - float(np.mean(right))
        denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
        return float(np.dot(left, right) / denominator) if denominator > 1e-12 else 0.0

    source_envelope, source_onset = normalized_features(source_path)
    candidate_envelope, candidate_onset = normalized_features(candidate_path)
    envelope_correlation = correlation(source_envelope, candidate_envelope)
    onset_correlation = correlation(source_onset, candidate_onset)
    reliable = (
        float(np.std(source_envelope)) >= 0.08
        and float(np.std(candidate_envelope)) >= 0.08
        and float(np.std(source_onset)) >= 0.01
        and float(np.std(candidate_onset)) >= 0.01
    )
    score = 0.25 * envelope_correlation + 0.75 * onset_correlation
    return RhythmComparison(score, envelope_correlation, onset_correlation, reliable)
