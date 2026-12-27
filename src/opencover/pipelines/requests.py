"""Cover input contracts shared by the GUI, source workers and packaged workers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from opencover.lyrics.processing import lyric_text_identity, parse_lyrics
from opencover.models.schema import VoiceModel

from .validation import PreflightError


def _options(payload: dict) -> dict:
    options = payload.get("options", {})
    if not isinstance(options, dict):
        raise PreflightError("任务选项格式无效")
    return options


def changed_line_count(original_lyrics: str, new_lyrics: str) -> int:
    """Ignore punctuation and timing changes when comparing corresponding lines."""
    original = parse_lyrics(original_lyrics)
    target = parse_lyrics(new_lyrics)
    if len(original) != len(target):
        return 0  # lyric_issues rejects mismatched requests before dispatch.
    return sum(
        lyric_text_identity(old.text) != lyric_text_identity(new.text)
        for old, new in zip(original, target, strict=True)
    )


DEFAULT_PERFORMANCE_SEED = 777


def performance_seed(options: dict) -> int:
    seed = options.get("performance_seed", DEFAULT_PERFORMANCE_SEED)
    if type(seed) is not int or not 1 <= seed <= 2_147_483_647:
        raise PreflightError("演唱版本无效，请重新创建改词任务")
    return seed


def lyric_options(payload: dict) -> dict:
    options = _options(payload)
    # Migrate saved DiffSinger jobs once, before either path dispatches.
    if options.get("generator", "yue2") not in ("diffsinger", "yue2"):
        raise PreflightError("改词翻唱仅支持 YuE2，请重新创建历史任务")
    if any(
        options.get(key)
        for key in ("midi_path", "soulx_prompt_metadata_path", "soulx_target_metadata_path")
    ):
        raise PreflightError("词谱由后台自动生成，请只提供音频和新旧歌词")
    performance_seed(options)
    return {**options, "generator": "yue2"}


def _common(payload: dict, options: dict) -> dict:
    pitch = options.get("pitch", 0)
    if isinstance(pitch, str):
        try:
            pitch = int(pitch)
        except ValueError as exc:
            raise PreflightError("升降调必须是整数") from exc
    if type(pitch) is not int:
        raise PreflightError("升降调必须是整数")
    return dict(
        input_path=Path(payload["input_path"]),
        engine=str(payload["engine"]),
        pitch=pitch,
        balance=str(options.get("balance", "均衡")),
        output_format=str(options.get("output_format", "wav")).lower(),
        memory_profile=str(options.get("memory_profile", "标准")),
    )


@dataclass(frozen=True)
class CoverRequest:
    input_path: Path
    engine: str
    voice: VoiceModel
    pitch: int
    balance: str
    output_format: str = "wav"
    memory_profile: str = "标准"
    pitch_mode: str = "manual"
    source_voice: str = "auto"

    @classmethod
    def from_payload(cls, payload: dict, voice: VoiceModel | None) -> CoverRequest:
        if voice is None:
            raise PreflightError("找不到所选音色")
        options = _options(payload)
        return cls(
            **_common(payload, options),
            voice=voice,
            pitch_mode=str(options.get("pitch_mode", "manual")),
            source_voice=str(options.get("source_voice", "auto")),
        )


@dataclass(frozen=True)
class LyricCoverRequest:
    input_path: Path
    engine: str
    voice: VoiceModel | None
    original_lyrics: str
    new_lyrics: str
    strategy: str = "均衡"
    pitch: int = 0
    balance: str = "均衡"
    output_format: str = "wav"
    generator: str = "yue2"
    memory_profile: str = "标准"
    auto_recognize_lyrics: bool = False
    performance_seed: int = DEFAULT_PERFORMANCE_SEED

    @classmethod
    def from_payload(cls, payload: dict, voice: VoiceModel | None) -> LyricCoverRequest:
        options = lyric_options(payload)
        return cls(
            **_common(payload, options),
            voice=None if payload["engine"] == "native" else voice,
            original_lyrics=str(options.get("original_lyrics", "")),
            new_lyrics=str(options.get("new_lyrics", "")),
            strategy=str(options.get("strategy", "均衡")),
            generator=options["generator"],
            performance_seed=performance_seed(options),
            auto_recognize_lyrics=bool(options.get("auto_recognize_lyrics", False)),
        )
