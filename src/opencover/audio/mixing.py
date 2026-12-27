"""Bounded-memory two-stem mixing with one integrated gain and peak limit for the entire song."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import soundfile as sf

from opencover.audio.analysis import AudioError, validate_audio
from opencover.core.files import staged_file

BALANCES = {
    "人声更突出": (1.0, 0.70),
    "均衡": (0.92, 0.82),
    "伴奏更突出": (0.72, 1.0),
}
BLOCK = 131_072


def _read(track: sf.SoundFile, n: int) -> np.ndarray:
    # Shorter stems have a silent tail, including during loudness measurement.
    expected = min(n, len(track) - track.tell())
    data = track.read(expected, dtype="float32", always_2d=True)
    if len(data) != expected:
        raise AudioError("分轨数据不完整")
    if not np.isfinite(data).all():
        raise AudioError("音频包含无效采样值")
    if expected < n:
        return np.pad(data, ((0, n - expected), (0, 0)))
    return data


def _loudness(track: sf.SoundFile, frames: int, channels: int) -> float:
    """K-weighted mono/stereo measurement equivalent to pyloudnorm.Meter's default.

    Carry IIR state across reads and gate 400 ms windows every 100 ms. Only
    window energies survive the scan. Dual mono counts twice in a stereo mix.
    """
    from pyloudnorm import IIRfilter
    from scipy.signal import lfilter

    rate = track.samplerate
    if frames < 0.4 * rate:
        return -np.inf
    # Match the public IIRfilter K-weighting preset and preserve the same
    # float32 rounding after each stage as a complete-track measurement.
    filters = [
        IIRfilter(4.0, 1 / np.sqrt(2), 1500.0, rate, "high_shelf"),
        IIRfilter(0.0, 0.5, 38.0, rate, "high_pass"),
    ]
    coefficients = [(f.b, f.a) for f in filters]
    states = [np.zeros((track.channels, 2)) for _ in filters]
    count = round((frames / rate - 0.4) / 0.1) + 1
    energies = np.empty((track.channels, count))
    carry = np.empty((track.channels, 0), dtype="float32")
    index = 0
    # Keep absolute frame coordinates so rates such as 11,025 Hz cannot drift.
    edges = (0.1 * np.arange(count + 4) * rate).astype(np.int64)
    for start in range(0, frames, BLOCK):
        n = min(BLOCK, frames - start)
        data = np.ascontiguousarray(_read(track, n).T)
        for i, (b, a) in enumerate(coefficients):
            filtered, states[i] = lfilter(b, a, data, axis=-1, zi=states[i])
            data[:] = filtered
        power = np.concatenate((carry, np.square(data)), axis=1)
        origin = start - carry.shape[1]
        while index < count and (edges[index + 4] <= start + n or start + n == frames):
            window = power[:, edges[index] - origin : edges[index + 4] - origin]
            energies[:, index] = window.sum(axis=1) * (1.0 / (0.4 * rate))
            index += 1
        carry = power[:, edges[index] - origin :].copy()
    return _gated_loudness(energies.sum(axis=0) * (channels / track.channels))


def _gated_loudness(power: np.ndarray) -> float:
    # The absolute gate is -70 LUFS, the relative gate 10 LU below the
    # ungated mean of the remaining windows. Work in energy until the end.
    absolute = 10 ** ((-70.0 + 0.691) / 10)
    audible = power[power >= absolute]
    if not audible.size:
        return -np.inf
    gated = audible[audible > max(absolute, 0.1 * audible.mean())]
    return float(-0.691 + 10 * np.log10(gated.mean())) if gated.size else -np.inf


def _mix_blocks(vocal, bed, frames, normalization, gains) -> Iterator[np.ndarray]:
    vocal.seek(0)
    bed.seek(0)
    for start in range(0, frames, BLOCK):
        n = min(BLOCK, frames - start)
        v = _read(vocal, n)
        b = _read(bed, n)
        v *= normalization[0]
        b *= normalization[1]
        v *= gains[0]
        b *= gains[1]
        yield v + b


def mix_tracks(
    vocal_path: Path,
    accompaniment_path: Path,
    output: Path,
    balance: str = "均衡",
    *,
    gain_report: dict | None = None,
) -> Path:
    """Measure each track once, then apply a single limiter across every block."""
    if output.resolve() in {vocal_path.resolve(), accompaniment_path.resolve()}:
        raise AudioError("混音不能覆盖输入分轨")
    with sf.SoundFile(vocal_path) as vocal, sf.SoundFile(accompaniment_path) as bed:
        if vocal.samplerate != bed.samplerate:
            raise AudioError("混音前采样率必须一致")
        frames = max(len(vocal), len(bed))
        channels = max(vocal.channels, bed.channels)
        rate = vocal.samplerate
        if channels not in {1, 2} or not frames or rate < 8000:
            raise AudioError("音频参数不受支持")
        gains = BALANCES.get(balance, BALANCES["均衡"])
        # In-place float64 gain matches the reference whole-track mixer even
        # under NumPy 2's Python scalar promotion rules.
        normalization = []
        for track, target in ((vocal, -18.0), (bed, -20.0)):
            level = _loudness(track, frames, channels)
            normalization.append(
                np.float64(10 ** ((target - level) / 20.0)) if np.isfinite(level) else 1.0
            )
        peak = max(
            float(np.abs(part).max()) for part in _mix_blocks(vocal, bed, frames, normalization, gains)
        )
        if not np.isfinite(peak):
            raise AudioError("混音超出有效数值范围")
        limiter = min(1.0, 0.98 / max(peak, 1e-12))
        with staged_file(output) as partial:
            with sf.SoundFile(
                partial, mode="w", samplerate=rate, channels=channels, subtype="PCM_24"
            ) as result:
                for part in _mix_blocks(vocal, bed, frames, normalization, gains):
                    part *= limiter
                    result.write(part)
            validate_audio(partial, expected_duration=frames / rate)
            if sf.info(partial).frames != frames:
                raise AudioError("混音帧数不完整")
        if gain_report is not None:
            gain_report.update(
                vocal_gain=gains[0] * normalization[0] * limiter,
                accompaniment_gain=gains[1] * normalization[1] * limiter,
            )
    return output
