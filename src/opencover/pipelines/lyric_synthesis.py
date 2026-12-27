"""Analyse archived multi-take auditions. No desktop generation or dispatch here."""

from __future__ import annotations

import numpy as np

from opencover.audio.cover_timing import vocal_bounds


def choose_take(samples: np.ndarray, rate: int, duration: float) -> tuple[int, int]:
    """Select one rendition between two quiet boundaries; never fit a loop as one line."""
    left, right = vocal_bounds(samples, rate)
    if (right - left) / rate <= duration * 1.35:
        return left, right
    step = round(rate * 0.01)
    x = samples.mean(axis=1)
    level = np.sqrt(np.mean(x[: len(x) // step * step].reshape(-1, step) ** 2, axis=1))
    db = np.clip(20 * np.log10(1e-7 + level / max(1e-6, np.percentile(level, 95))), -36, 0)
    smoothed = np.convolve(db, np.ones(5) / 5, "same")
    candidates = (
        np.where(
            (smoothed[1:-1] <= smoothed[:-2]) & (smoothed[1:-1] <= smoothed[2:]) & (smoothed[1:-1] < -10)
        )[0]
        + 1
    )
    # A break is useful only if both sides are away from a possibly incomplete edge.
    target = round(duration * rate / step)
    best = None
    for i in candidates:
        if i < max(3, target * 0.15):
            continue
        for j in candidates[(candidates > i + target * 0.78) & (candidates < i + target * 1.26)]:
            if j >= len(db) - 4:
                continue
            region = smoothed[i:j]
            if np.mean(region > -15) < 0.42:
                continue
            # Prefer quiet borders and the expected tempo over long internal silences.
            score = (
                abs((j - i) / target - 1) * 45
                + max(smoothed[i], -24)
                + max(smoothed[j], -24)
                + abs((i + j) / len(db) - 1) * 3
            )
            if best is None or score < best[0]:
                best = (score, int(i) * step, int(j) * step)
    if best is None:
        raise RuntimeError("无法在 YuE2 演唱中找到与原句长度相符的完整短句")
    a, b = best[1:]
    start, end = vocal_bounds(samples[a:b], rate)
    return a + start, a + end
