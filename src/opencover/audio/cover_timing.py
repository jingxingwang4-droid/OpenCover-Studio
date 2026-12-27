"""Preserve the singing when fitting a new arrangement to a recording's timeline."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf

from opencover.adapters.base import run_checked
from opencover.audio.processing import validate_audio
from opencover.core.files import staged_file


def _levels(x: np.ndarray, step: int) -> np.ndarray:
    mono = x.mean(axis=1) if x.ndim == 2 else x
    blocks = np.pad(mono, (0, -len(mono) % step)).reshape(-1, step)
    return np.sqrt(np.mean(blocks**2, axis=1))


def _bounds(levels: np.ndarray, step: int, frames: int) -> tuple[int, int]:
    if frames < step * 8:
        raise RuntimeError("演唱时间过短")
    threshold = max(0.0001, np.percentile(levels, 95) * 0.10)
    active = np.flatnonzero(np.convolve((levels > threshold).astype(float), np.ones(5), "same") >= 3)
    if len(active) < 8:
        raise RuntimeError("未检测到可用的演唱，请检查改词时间")
    return max(0, (int(active[0]) - 6) * step), min(frames, (int(active[-1]) + 9) * step)


def vocal_bounds(audio: np.ndarray, rate: int) -> tuple[int, int]:
    """Measure an isolated vocal, including low-energy consonants at the edges."""
    step = max(1, round(rate * 0.01))
    return _bounds(_levels(audio, step), step, len(audio))


def vocal_span(path: Path) -> tuple[float, float]:
    # Keep only 100 energy values per second, even for a multi-minute recording.
    with sf.SoundFile(path) as source:
        sr = source.samplerate
        step = max(1, round(sr * 0.01))
        levels = [
            _levels(block, step)
            for block in source.blocks(blocksize=step * 500, always_2d=True, dtype="float32")
        ]
        if not levels:
            raise RuntimeError("演唱时间过短")
        a, b = _bounds(np.concatenate(levels), step, len(source))
    return a / sr, b / sr


def _articulation_start(path: Path, raw: float, end: float, expected: float) -> float:
    """Validate an unusually early level trigger against the first lyric.

    UVR can put an instrumental solo in the vocal stem. Look for a sustained
    onset of upper-band energy near the first line. Retain the original attack
    if the early sound already has articulation or the evidence is ambiguous.
    The stem and the final release are never gated or shortened by this check.
    """
    if end - raw < 20 or expected - raw < 0.85 or expected >= end - 2:
        return raw
    with sf.SoundFile(path) as src:
        sr = src.samplerate
        if sr < 12000 or expected - raw > 30:
            return raw
        hop = round(sr * 0.01)
        start = round(raw * sr)
        src.seek(start)
        x = src.read(round(sr * min(expected - raw + 5, end - raw)), dtype="float32", always_2d=True)
    mono = x.mean(axis=1)
    frames = mono[: len(mono) // hop * hop].reshape(-1, hop)
    if len(frames) < 100:
        return raw
    rms = np.sqrt(np.mean(frames**2, axis=1))
    bins = np.fft.rfftfreq(hop, 1 / sr)
    window = np.hanning(hop)
    spectrum = np.fft.rfft(frames * window, axis=1)
    upper = np.sqrt(
        np.sum(abs(spectrum[:, (bins >= 4200) & (bins <= 10000)]) ** 2, axis=1)
        * 2
        / (hop * np.sum(window**2))
    )
    voiced = rms > max(1e-4, np.percentile(rms, 95) * 0.09)
    bright = upper > np.maximum(rms * 0.04, np.percentile(rms, 95) * 0.04)
    hits = np.flatnonzero(
        np.convolve((voiced & bright).astype(np.int16), np.ones(8, dtype=np.int16), "valid") >= 4
    )
    if not hits.size:
        return raw
    candidate = raw + int(hits[0]) * hop / sr - 0.06
    if candidate < raw + 0.5 or abs(candidate - expected) > 3.75:
        return raw
    return candidate


def fit_arrangement(
    mix: Path,
    original_vocal: Path,
    generated_vocal: Path,
    duration: float,
    output: Path,
    ffmpeg: Path,
    *,
    first_lyric: float | None = None,
) -> dict:
    """Fit from the first sung attack to the final release; handle remaining instrumental tails separately."""
    a, b = vocal_span(original_vocal)
    left, right = vocal_span(generated_vocal)
    original_trigger, generated_trigger = a, left
    if first_lyric is not None and 0 <= first_lyric < b:
        a = _articulation_start(original_vocal, a, b, first_lyric)
        # Allow the new arrangement to shift the entire vocal relative to the source.
        expected = first_lyric + max(-2.0, min(2.0, right - b))
        left = _articulation_start(generated_vocal, left, right, expected)
    info = sf.info(mix)
    rate = info.samplerate
    frames = round(duration * rate)
    if right > info.duration + 0.1 or b > duration + 0.1:
        raise RuntimeError("人声与混音时长不一致，无法安全对齐")
    tempo = (right - left) / (b - a)
    if not 0.80 <= tempo <= 1.25:
        raise RuntimeError(f"YuE2 演唱长度偏差过大（需要 {tempo:.2f} 倍速），请检查漏唱或重复段落")
    # Only change tempo when the drift is audible. Never vary sample rate to change speed.
    if abs((right - left) - (b - a)) < 0.035:
        tempo = 1.0
    offset = round((a - left / tempo) * rate)
    filters = []
    if tempo != 1:
        filters += [f"atempo={tempo:.10f}"]
    if offset < 0:
        filters += [f"atrim=start_sample={-offset}", "asetpts=PTS-STARTPTS", "afade=t=in:d=0.015"]
    if offset > 0:
        filters += [f"adelay={offset}S:all=1"]
    filters += [f"apad=whole_len={frames}", f"atrim=end_sample={frames}"]
    if info.frames / tempo + offset > frames:
        fade = min(0.60, max(0.015, duration - b - 0.025))
        filters += [f"afade=t=out:st={max(0, duration - fade):.9f}:d={fade:.9f}:curve=qua"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with staged_file(output) as partial:
        run_checked(
            [
                str(ffmpeg),
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(mix),
                "-af",
                ",".join(filters),
                "-ar",
                str(rate),
                "-c:a",
                "pcm_s24le",
                str(partial),
            ],
            output.parent,
        )
        validate_audio(partial, require_signal=True, expected_duration=duration)
        result = sf.info(partial)
        if (result.frames, result.samplerate, result.channels) != (frames, rate, info.channels):
            raise RuntimeError("校时后混音帧数、采样率或声道数异常")
    return dict(
        energy_triggers=[original_trigger, generated_trigger],
        first_lyric=first_lyric,
        original_span=[a, b],
        generated_span=[left, right],
        tempo=tempo,
        offset_frames=offset,
        frames=frames,
        sample_rate=rate,
        source_duration=duration,
        generated_duration=info.duration,
    )
