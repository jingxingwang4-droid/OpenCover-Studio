"""Validate line correspondence before rendering the entire performance."""

from __future__ import annotations

import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

from opencover.core.files import write_json
from opencover.lyrics.edit_plan import changed_phrases
from opencover.lyrics.processing import LyricSegment, build_lyric_segments, parse_lyrics

from .requests import LyricCoverRequest


def _is_han(char: str) -> bool:
    # Include rare characters outside the Basic Multilingual Plane.
    return unicodedata.name(char, "").startswith(
        ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
    )


def lyric_issues(request: LyricCoverRequest) -> list[str]:
    issues = []
    if request.generator != "yue2":
        issues.append("改词翻唱仅支持 YuE2，请重新创建历史任务")
    if request.auto_recognize_lyrics:
        issues.append("请先使用 VocalParse 校对歌词，不能在生成阶段自动识别")
    if request.strategy not in {"保守", "均衡", "强制"}:
        issues.append("歌词适配策略无效")
    source, target = parse_lyrics(request.original_lyrics), parse_lyrics(request.new_lyrics)
    for label, cues in (("原歌词", source), ("新歌词", target)):
        if not cues:
            issues.append(label + "不能为空")
        if 0 < sum(c.start is not None for c in cues) < len(cues):
            issues.append(label + "含部分缺失的时间戳，请补齐或全部移除")
        # YuE2 reads the lyrics as text. English interjections in a Mandarin
        # song do not need a one-Han-character-per-note pronunciation map.
        if cues and not any(_is_han(c) for cue in cues for c in cue.text):
            issues.append(label + "：当前中文歌声模式不支持纯外文歌词")
        for number, cue in enumerate(cues, 1):
            letters = [c for c in cue.text if c.isalnum()]
            if not letters:
                issues.append(f"{label}第{number}行缺少可演唱的文字")
                break
            if any(not (_is_han(c) or (c.isascii() and c.isalpha())) for c in letters):
                issues.append(f"{label}第{number}行含有不支持的歌词字符")
                break
    if len(source) != len(target):
        issues.append("新旧歌词行数必须一致；请在对应原句中增减字词")
    return issues


@dataclass(frozen=True)
class EditPlan:
    lines: list[LyricSegment]
    phrases: list[LyricSegment]
    intervals: list[tuple[float, float]]

    @classmethod
    def build(cls, request: LyricCoverRequest, timed: str, vocals: Path, duration: float) -> EditPlan:
        cues = parse_lyrics(timed)
        for cue in cues:
            if (
                cue.start is None
                or cue.start >= duration
                or (cue.end is not None and cue.end <= cue.start)
            ):
                raise ValueError("原歌词时间戳无效或超出音频范围")
        lines = build_lyric_segments(
            timed, request.new_lyrics, duration, request.strategy, split_phrases=False
        )
        if len(lines) != len(parse_lyrics(request.new_lyrics)):
            raise ValueError("原歌词对齐行数变化，请检查时间戳")
        if any(line.start < previous.end for previous, line in zip(lines, lines[1:])):
            raise ValueError("歌词区间重叠，请检查时间戳")
        if not all(cue.end is not None for cue in parse_lyrics(request.original_lyrics)):
            from opencover.lyrics.score import trim_segments_to_vocal_activity

            lines = trim_segments_to_vocal_activity(lines, vocals, outer_only=True)
        phrases, intervals = changed_phrases(lines)
        return cls(lines, phrases, intervals)

    def save(self, job: Path) -> None:
        write_json(job / "segments.json", [asdict(segment) for segment in self.phrases])
        write_json(job / "edit_intervals.json", self.intervals)
