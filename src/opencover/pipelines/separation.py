"""Shared source separation. Only original covers may use MSST."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from opencover.adapters.backends import MSSTAdapter, UVR5Adapter
from opencover.audio.processing import (
    guard_lyric_accompaniment,
    normalize_input,
    validate_audio,
)
from opencover.core.artifacts import is_current, publish
from opencover.core.files import (
    digest,
    file_hash,
    file_identity,
    staged_file,
    write_json,
)

Report = Callable[[str, int, str], None]


def separation_key(source: Path, artifacts: tuple[Path, ...], separator_id: str) -> str:
    models = ":".join(map(file_identity, artifacts))
    return hashlib.sha256(f"{separator_id}:{file_identity(source)}:{models}".encode()).hexdigest()


@dataclass(frozen=True)
class Stems:
    directory: Path
    key: str
    guarded_bed: Path | None = None

    @property
    def vocals(self) -> Path:
        return self.directory / "vocals.wav"

    @property
    def bed(self) -> Path:
        return self.guarded_bed or self.directory / "other.wav"

    @property
    def mix(self) -> Path:
        return self.directory / "input.wav"

    @property
    def total(self) -> Path:
        return self.directory / "total_vocals.wav"

    def verify(self, *, lyric: bool) -> None:
        rate, _, duration = validate_audio(self.vocals, require_signal=True)
        other_rate, _, bed_duration = validate_audio(self.bed, expected_duration=duration)
        if not lyric:
            return
        # UVR5 dereverberation rounds the analysis vocal down to a hop boundary.
        # Only that analysis track may have a short tail difference (<= 100 ms).
        mix_rate, _, timeline = validate_audio(
            self.mix, require_signal=True, expected_duration=duration
        )
        total_rate, _, total = validate_audio(
            self.total, require_signal=True, expected_duration=timeline
        )
        if {mix_rate, rate, other_rate, total_rate} != {44100} or not timeline == total == bed_duration:
            raise RuntimeError("改词分轨采样率或长度不一致")

    def usable(self, *, lyric: bool) -> bool:
        try:
            self.verify(lyric=lyric)
        except (OSError, ValueError, RuntimeError):
            return False
        return True


def separate(
    source: Path,
    job: Path,
    cache: Path,
    ffmpeg: Path,
    uvr5: UVR5Adapter,
    report: Report,
    *,
    purpose: Literal["original", "recognize", "lyric"],
    msst: MSSTAdapter | None = None,
) -> Stems:
    """Cache raw UVR tracks once. Guarded accompaniment never replaces the raw mix."""
    status = uvr5.status()
    use_uvr = status.runnable
    lyric = purpose == "lyric"
    if use_uvr:
        models, pipeline_id = uvr5.model_paths, uvr5.pipeline_id
    elif purpose == "original" and msst is not None and msst.status().runnable:
        checkpoint = msst.root / "models/model_vocals_mdx23c_sdr_10.17.ckpt"
        config = msst.root / "models/config_vocals_mdx23c.yaml"
        models, pipeline_id = (checkpoint, config), "msst-mdx23c-v1"
    else:
        raise RuntimeError("UVR5 不可用：" + status.detail)

    source_hash = file_hash(source)
    key = digest(source_hash, source.suffix.lower(), pipeline_id, [file_identity(m) for m in models])
    raw = Stems(cache / key, key)
    if lyric:
        # Also read existing guarded cache entries made by the previous release.
        metadata = "".join(f"{p.name}:{p.stat().st_size}:{p.stat().st_mtime_ns}" for p in models)
        legacy = hashlib.sha256(
            (source_hash + pipeline_id + metadata + "lyric-total-v2").encode()
        ).hexdigest()
        previous = Stems(cache / legacy, legacy)
        if previous.usable(lyric=True) and (previous.directory / "guard.json").is_file():
            report("separate", 20, "已校验并复用 UVR5 改词分轨")
            return previous
    names = (raw.vocals.name, raw.bed.name, raw.mix.name)
    if use_uvr:
        names += (raw.total.name,)
    if is_current(raw.directory, names) and raw.usable(lyric=lyric):
        report("separate", 20, "已校验并复用人声与伴奏缓存")
    else:
        report("normalize", 8, "正在标准化输入音频")
        normalized = job / "normalized/input.wav"
        normalize_input(source, normalized, ffmpeg)
        duration = validate_audio(normalized, require_signal=True)[2]
        folder = job / "separation"
        if use_uvr:
            report("separate", 18, "正在使用 UVR5 分离主唱、和声与伴奏")
            uvr5.separate(normalized, folder)
        else:
            report("separate", 18, "正在使用 MSST 分离人声与伴奏")
            msst.separate(normalized.parent, folder, "mdx23c", config, checkpoint)
        lead = next(folder.rglob("vocals.wav"), None)
        bed = next(folder.rglob("other.wav"), None)
        if lead is None or bed is None:
            raise RuntimeError("分离后端未生成 vocals.wav 或 other.wav")
        tracks = [(normalized, raw.mix), (lead, raw.vocals), (bed, raw.bed)]
        if use_uvr:
            tracks.append((folder / "total_vocals.wav", raw.total))
        for path, target in tracks:
            validate_audio(path, require_signal=target != raw.bed, expected_duration=duration)
        publish(raw.directory, {target.name: path for path, target in tracks})
        if lyric:
            raw.verify(lyric=True)
        write_json(raw.directory / "source.json", {"sha256": source_hash})
    if lyric:
        # This protection may mute a duplicated vocal. Keep the original bed for
        # recognition and original covers, even when they share the same cache.
        guarded = job / "lyric_stems"
        with staged_file(guarded / "other.wav") as temporary:
            info = guard_lyric_accompaniment(raw.mix, raw.vocals, raw.bed, temporary)
        write_json(guarded / "guard.json", vars(info))
        report("separate", 20, "UVR5 分轨就绪，改词区间旧和声将移除")
        return Stems(raw.directory, raw.key, guarded / "other.wav")
    return raw
