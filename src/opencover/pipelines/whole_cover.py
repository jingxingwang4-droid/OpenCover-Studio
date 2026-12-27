"""Render a full new arrangement. No original vocals or accompaniment are mixed back."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from opencover.audio.cover_timing import fit_arrangement
from opencover.audio.processing import (
    export_audio,
    mix_tracks,
    normalize_input,
    validate_audio,
)
from opencover.core.artifacts import publish_artifacts, restore
from opencover.core.files import (
    atomic_copy,
    digest,
    file_hash,
    file_identity,
    read_json,
    write_json,
)
from opencover.lyrics.processing import LyricCue, parse_lyrics

from .conversion import native_vocal
from .requests import LyricCoverRequest, changed_line_count
from .separation import Report

if TYPE_CHECKING:
    from .lyric_cover import LyricCoverPipeline

ARTIFACTS = ("audio.wav", "run.json", "score.abc")
SCORE_FILES = ("score.abc", "structure.lab")


def verify_render(folder: Path) -> float:
    receipt = read_json(folder / "run.json")
    if receipt.get("partial") or receipt["truncated"]["abc"] or receipt["truncated"]["semantic"]:
        raise RuntimeError("YuE2 未完整生成歌声，请检查输入长度")
    rate, channels, length = validate_audio(
        folder / "audio.wav", require_signal=True, expected_duration=float(receipt["seconds"])
    )
    if (rate, channels) != (48000, 2) or not (folder / "score.abc").stat().st_size:
        raise RuntimeError("YuE2 音频格式或乐谱异常")
    return length


def reuse_artifacts(folder: Path, target: Path, names: tuple[str, ...]) -> bool:
    return restore(
        folder, {name: target / name for name in names}, verify_render if "audio.wav" in names else None
    )


def line_onsets(original: list[LyricCue], target: list[LyricCue], duration: float) -> tuple[float, ...]:
    """Prefer the original timeline. A TXT rewrite inherits it by line number."""
    for cues in (original, target):
        starts = tuple(c.start for c in cues if c.start is not None)
        if (
            len(starts) == len(target)
            and all(0 <= t < duration for t in starts)
            and all(a < b for a, b in zip(starts, starts[1:]))
        ):
            return starts
    return ()


def _generate(
    pipeline: LyricCoverPipeline,
    song: Path,
    work: Path,
    lyrics: str,
    onsets: tuple[float, ...],
    duration: float,
    ffmpeg: Path,
    report: Report,
    *,
    seed: int,
) -> float:
    cache = pipeline.root / "workspace/cache/yue2"
    key = digest(file_hash(song), pipeline.yue2.score_fingerprint())
    rendered = cache / "renders" / digest(key, pipeline.yue2.fingerprint(), lyrics, onsets, seed)
    if reuse_artifacts(rendered, work, ARTIFACTS):
        report("generate", 70, "已校验并复用 YuE2 全曲翻唱")
    else:
        scores = cache / "scores" / key
        reuse = reuse_artifacts(scores, work, SCORE_FILES)
        pipeline.yue2.render(
            song,
            work,
            lyrics,
            duration,
            ffmpeg,
            lambda n, text: report("score" if n < 30 else "generate", 6 + n * 64 // 100, text),
            work / "score.abc" if reuse else None,
            onsets,
            seed=seed,
        )
        length = verify_render(work)
        if not reuse:
            publish_artifacts(work, scores, SCORE_FILES)
        publish_artifacts(work, rendered, ARTIFACTS)
        return length
    return float(read_json(work / "run.json")["seconds"])


def timing_stems(pipeline: LyricCoverPipeline, source: Path, dest: Path) -> tuple[Path, Path]:
    names = ("vocal.wav", "bed.wav")
    key = digest(
        file_hash(source), file_identity(pipeline.uvr5.model_paths[0]), pipeline.uvr5.pipeline_id
    )
    saved = pipeline.root / "workspace/cache/yue2/stems" / key
    if not reuse_artifacts(saved, dest, names):
        vocal, bed = pipeline.uvr5.split_mix(source, dest / "split")
        rate, _, seconds = validate_audio(vocal, require_signal=True)
        other, _, _ = validate_audio(bed, expected_duration=seconds)
        if rate != 44100 or other != rate:
            raise RuntimeError("UVR5 输出采样率异常")
        atomic_copy(vocal, dest / names[0])
        atomic_copy(bed, dest / names[1])
        publish_artifacts(dest, saved, names)
    return dest / names[0], dest / names[1]


def render_whole_cover(
    pipeline: LyricCoverPipeline, request: LyricCoverRequest, job: Path, ffmpeg: Path, report: Report
) -> Path:
    work = job / "yue2"
    work.mkdir(exist_ok=True, parents=True)
    report("normalize", 4, "YuE2 正在按完整歌词重唱全曲，重新编配伴奏")
    source = request.input_path
    if source.suffix.lower() != ".wav":
        source = normalize_input(source, work / "input.wav", ffmpeg)
    duration = validate_audio(source, require_signal=True)[2]
    lines = parse_lyrics(request.new_lyrics)
    changed = changed_line_count(request.original_lyrics, request.new_lyrics)
    lyrics = "\n".join(cue.text for cue in lines)
    onsets = line_onsets(parse_lyrics(request.original_lyrics), lines, duration)
    length = _generate(
        pipeline, source, work, lyrics, onsets, duration, ffmpeg, report, seed=request.performance_seed
    )
    mix = work / "audio.wav"
    report("separate", 71, "正在检测原曲与新歌声的进唱和收尾时间")
    original_vocal, _ = timing_stems(pipeline, source, work / "original")
    vocals, bed = timing_stems(pipeline, mix, work / "generated")
    final = job / "audition/04_final_mix.wav"
    final.parent.mkdir(parents=True, exist_ok=True)
    if request.engine != "native" or request.balance != "均衡":
        lead = vocals
        if request.engine != "native":
            lead = pipeline._convert(
                replace(request, pitch=0), [], [], length, job, report, reference_vocal=vocals
            )
        report("mix", 87, "正在混合新歌声与新伴奏")
        mix = work / "remix.wav"
        mix_tracks(lead, bed, mix, request.balance)
    if request.pitch:
        report("convert", 89, "正在同步调整歌声和新伴奏的音调")
        shifted = work / "transposed.wav"
        native_vocal(mix, shifted, request.pitch, ffmpeg)
        mix = shifted
    report("mix", 92, "正在按原曲时长对齐进唱和尾音")
    timing = fit_arrangement(
        mix, original_vocal, vocals, duration, final, ffmpeg, first_lyric=onsets[0] if onsets else None
    )
    write_json(work / "timing.json", timing)
    identity = digest(str(job.resolve()))[:10]
    voice = request.voice.id if request.voice else "native"
    output = (
        pipeline.root
        / "workspace/outputs"
        / (f"{request.input_path.stem}_改词_yue2_{voice}_{identity}.{request.output_format.lower()}")
    )
    export_audio(final, output, ffmpeg)
    write_json(
        job / "validation.json",
        dict(
            output=str(output),
            generator="YuE2",
            workflow="full_score",
            performance_seed=request.performance_seed,
            score=str(work / "score.abc"),
            changed_segments=changed,
            unchanged_segments=len(lines) - changed,
            rendered_lines=len(lines),
            timeline_lines=len(onsets),
            rendering_scope="entire_input",
            input_duration=duration,
            output_duration=timing["frames"] / timing["sample_rate"],
            timing=timing,
            accompaniment="new arrangement",
            original_audio_mixed=False,
            technical_validation_passed=True,
            pronunciation_listening_accepted=False,
            melody_listening_accepted=False,
            voice_consistency_listening_accepted=False,
        ),
    )
    report("export", 100, f"已导出 YuE2 全曲翻唱，与原曲同为 {duration:.2f} 秒")
    return output
