"""Every lyric cover is a single full-length YuE2 performance."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from opencover.adapters.backends import (
    AlignmentAdapter,
    DDSPAdapter,
    RVCAdapter,
    UVR5Adapter,
)
from opencover.adapters.runtime import worker_script
from opencover.adapters.yue2 import YuE2Adapter
from opencover.core.files import atomic_copy, digest, file_hash, write_json
from opencover.core.files import module_hash as module_hash
from opencover.paths import ffmpeg_path

from .lyric_plan import lyric_issues
from .requests import LyricCoverRequest
from .validation import PreflightError, cover_option_issues

if TYPE_CHECKING:
    from opencover.adapters.synthesis import backend_markers
    from opencover.audio.processing import normalize_input, restore_vocal_detail
    from opencover.lyrics.score import (
        character_timings_from_alignment,
        diffsinger_octave_adaptation,
        game_melody_for_text,
        midi_melody_for_text,
        transpose_note_windows,
        trim_segments_to_vocal_activity,
    )


# Earlier command-line tools import the score helpers through this module.
__all__ = [
    "LyricCoverPipeline",
    "LyricCoverRequest",
    "backend_markers",
    "character_timings_from_alignment",
    "diffsinger_octave_adaptation",
    "game_melody_for_text",
    "midi_melody_for_text",
    "normalize_input",
    "restore_vocal_detail",
    "transpose_note_windows",
    "trim_segments_to_vocal_activity",
]


def __getattr__(name: str):
    if name == "backend_markers":
        from opencover.adapters.synthesis import backend_markers

        return backend_markers
    if name in {"normalize_input", "restore_vocal_detail"}:
        from opencover.audio import processing

        return getattr(processing, name)
    if name in __all__:
        from opencover.lyrics import score

        return getattr(score, name)
    raise AttributeError(name)


def render_whole_cover(pipeline, request, job_dir, ffmpeg, report):
    from .whole_cover import render_whole_cover as render

    return render(pipeline, request, job_dir, ffmpeg, report)


class LyricCoverPipeline:
    """Route complete rewrites and edits to the same score-conditioned singer."""

    def __init__(self, root):
        self.root = root.resolve()
        base = self.root / "external_backends"
        self.uvr5 = UVR5Adapter(
            base / "uvr5", (ffmpeg_path(self.root) or self.root / "ffmpeg/ffmpeg.exe").parent
        )
        self.yue2 = YuE2Adapter(base / "yue2")
        self.alignment = AlignmentAdapter(base / "alignment")
        self.rvc = RVCAdapter(base / "rvc")
        self.ddsp = DDSPAdapter(base / "ddsp")

    def _rvc_batch_runner(self) -> Path:
        return worker_script(self.root, "rvc_batch_runtime.py")

    # Older scripts still have phrase manifests. Keep those readers out of
    # production whole-song requests, which pass a complete vocal track.
    def _stitch(self, *args, **kwargs):
        from .lyric_support import LyricSupport

        return LyricSupport._stitch(self, *args, **kwargs)

    def _extract_segments(self, *args, **kwargs):
        from .lyric_support import LyricSupport

        return LyricSupport._extract_segments(self, *args, **kwargs)

    def required_adapters(self, engine: str) -> tuple:
        adapters = (self.yue2, self.uvr5)
        if engine in {"rvc", "ddsp"}:
            adapters += (self.rvc if engine == "rvc" else self.ddsp,)
        return adapters

    def preflight(self, request: LyricCoverRequest) -> list[str]:
        from .conversion import voice_issues

        issues = cover_option_issues(
            request.pitch, request.balance, request.output_format, request.memory_profile
        )
        issues.extend(lyric_issues(request))
        issues.extend(voice_issues(self.root, request, self.rvc, self.ddsp))
        if not request.input_path.is_file():
            issues.append("输入音频不存在")
        if not ffmpeg_path(self.root):
            issues.append("FFmpeg 未安装")
        for adapter in self.required_adapters(request.engine):
            if adapter is self.rvc or adapter is self.ddsp:
                continue  # validated alongside the selected voice
            status = adapter.status()
            if not status.runnable:
                issues.append(status.name + "：" + status.detail)
        if request.engine == "rvc" and not self._rvc_batch_runner().is_file():
            issues.append("运行脚本缺失：rvc_batch_runtime.py")
        return issues

    def _convert(self, request, manifest, segments, duration, job_dir, report, reference_vocal=None):
        from .conversion import (
            conversion_identity,
            convert_voice,
            match_vocal_timeline,
            native_vocal,
            restore_detail,
            reuse_conversion,
        )

        destination = job_dir / "audition/02_converted_lead.wav"
        ffmpeg = ffmpeg_path(self.root)
        if request.engine == "native":
            native_vocal(job_dir / "audition/01_generated_lead.wav", destination, request.pitch, ffmpeg)
            report("convert", 80, "使用原生中文歌声，保留生成阶段的吐字")
            return destination

        # The assembled performance is the sole source for both conversion and
        # high-frequency detail. Never mix unedited source words back in here.
        source = reference_vocal or self._stitch(
            manifest, segments, duration, job_dir / "conversion/source.wav"
        )
        runner = self._rvc_batch_runner() if request.engine == "rvc" else None
        key = digest(
            file_hash(source),
            request.pitch,
            request.memory_profile,
            conversion_identity(self.root, request.voice, ffmpeg, runner),
        )
        cached = self.root / "workspace/cache/voice_conversion" / ("lyric_" + key) / "converted.wav"
        if reuse_conversion(cached, destination, duration):
            match_vocal_timeline(destination, source)
            report("convert", 80, "已校验并复用改词音色转换缓存")
            return destination
        report("convert", 72, "正在统一整条人声音色")
        raw = job_dir / "conversion/vocal_raw.wav"
        convert_voice(
            self.root,
            request,
            source,
            raw,
            self.rvc,
            self.ddsp,
            lambda text: report("convert", 76, text),
            rvc_batch_runner=runner,
        )
        restore_detail(request.voice, raw, source, destination, ffmpeg)
        match_vocal_timeline(destination, source)
        atomic_copy(destination, cached)
        write_json(cached.with_name("complete.json"), {"sha256": file_hash(destination)})
        return destination

    def run(
        self,
        request: LyricCoverRequest,
        job_dir: Path,
        progress: Callable[[str, int, str], None] | None = None,
    ) -> Path:
        issues = self.preflight(request)
        if issues:
            raise PreflightError("；".join(issues))
        job_dir.mkdir(parents=True, exist_ok=True)
        report = progress or (lambda *args: None)
        ffmpeg = ffmpeg_path(self.root)
        return render_whole_cover(self, request, job_dir, ffmpeg, report)
