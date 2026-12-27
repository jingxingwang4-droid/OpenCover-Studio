from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable

from opencover.adapters.backends import (
    DDSPAdapter,
    MSSTAdapter,
    RVCAdapter,
    UVR5Adapter,
)
from opencover.audio.pitch import analyze_vocal_pitch, resolve_auto_pitch
from opencover.audio.processing import (
    export_audio,
    ffmpeg_path,
    mix_tracks,
    validate_audio,
)
from opencover.core.artifacts import publish, restore
from opencover.core.files import digest, file_identity, module_hash, write_json

from .conversion import conversion_identity, convert_voice, restore_detail, voice_issues
from .requests import CoverRequest
from .separation import separate, separation_key
from .validation import PreflightError, cover_option_issues


def cache_key(request: CoverRequest, separation_identity: str = "msst-v1") -> str:
    voice = request.voice
    weights = voice.model_files + voice.index_files + voice.config_files
    return digest(
        "conversion-v11",
        separation_identity,
        file_identity(request.input_path),
        request.engine,
        voice.id,
        request.pitch,
        request.pitch_mode,
        request.source_voice,
        request.memory_profile,
        voice.inference_signature(),
        [(name, voice.sha256.get(name)) for name in weights],
    )


def separation_cache_key(
    request: CoverRequest,
    artifacts: Path | tuple[Path, ...],
    separator_id: str = "msst-v1",
) -> str:
    """A source-separation key intentionally independent of voice and engine."""
    return separation_key(
        request.input_path, (artifacts,) if isinstance(artifacts, Path) else artifacts, separator_id
    )


class OriginalCoverPipeline:
    """Runs only verified real backends; missing components are hard failures."""

    def __init__(self, root: Path):
        self.root = root
        self.msst = MSSTAdapter(root / "external_backends" / "msst")
        self.uvr5 = UVR5Adapter(
            root / "external_backends" / "uvr5",
            (ffmpeg_path(root) or root / "ffmpeg" / "ffmpeg.exe").parent,
        )
        self.rvc = RVCAdapter(root / "external_backends" / "rvc")
        self.ddsp = DDSPAdapter(root / "external_backends" / "ddsp")

    def preflight(self, request: CoverRequest) -> list[str]:
        issues = cover_option_issues(
            request.pitch, request.balance, request.output_format, request.memory_profile
        )
        if not request.input_path.is_file():
            issues.append("输入音频不存在")
        issues.extend(voice_issues(self.root, request, self.rvc, self.ddsp))
        if request.pitch_mode not in {"auto", "manual"}:
            issues.append("升降调模式无效")
        if request.source_voice not in {"auto", "male", "female"}:
            issues.append("原唱声部选项无效")
        if not ffmpeg_path(self.root):
            issues.append("FFmpeg 未安装")
        uvr = self.uvr5.status()
        if not uvr.runnable:
            msst = self.msst.status()
            if not msst.runnable:
                issues.append(f"UVR5 与 MSST 均不可用：{uvr.detail}；{msst.detail}")
        return issues

    def run(
        self,
        request: CoverRequest,
        job_dir: Path,
        progress: Callable[[str, int, str], None] | None = None,
    ) -> Path:
        issues = self.preflight(request)
        if issues:
            raise PreflightError("；".join(issues))
        report = progress or (lambda stage, value, message: None)
        ffmpeg = ffmpeg_path(self.root)
        assert ffmpeg is not None
        stems = separate(
            request.input_path,
            job_dir,
            self.root / "workspace/cache/separation",
            ffmpeg,
            self.uvr5,
            report,
            purpose="original",
            msst=self.msst,
        )
        vocals, accompaniment = stems.vocals, stems.bed
        effective_pitch = request.pitch
        detected_gender = "unknown"
        if request.pitch_mode == "auto":
            report("pitch", 32, "正在分析原唱音域")
            analysis = analyze_vocal_pitch(vocals)
            write_json(job_dir / "pitch.json", asdict(analysis))
            effective_pitch, detected_gender = resolve_auto_pitch(
                request.pitch,
                request.source_voice,
                request.voice.voice_gender,
                analysis,
            )
            detected_label = {"male": "男声", "female": "女声", "unknown": "无法稳定判定"}[
                detected_gender
            ]
            hz = f"（中位 F0 {analysis.median_hz:.0f} Hz）" if analysis.median_hz is not None else ""
            report("pitch", 38, f"原唱音域：{detected_label}{hz}；本次升降调 {effective_pitch:+d} 半音")
        effective_request = replace(request, pitch=effective_pitch)
        cache = self.root / "workspace/cache"
        # A different export format can reuse the lossless master. Changing the
        # balance reuses only the processed voice, never the previous mix.
        key = digest(
            stems.key,
            detected_gender,
            request.memory_profile,
            effective_pitch,
            conversion_identity(self.root, request.voice, ffmpeg),
        )
        master_cache = (
            cache / "masters" / digest(key, request.balance, module_hash("opencover.audio.mixing"))
        )
        mixed = job_dir / "mix/final.wav"
        if restore(master_cache, {"final.wav": mixed}):
            report("mix", 90, "已校验并复用无损混音")
        else:
            converted = job_dir / "conversion/vocal_44100.wav"
            converted_cache = cache / "voice_conversion" / key
            if restore(converted_cache, {"converted.wav": converted}):
                report("convert", 80, "已校验并复用音色转换缓存")
            else:
                raw = job_dir / "conversion/vocal_raw.wav"
                report("convert", 58, f"正在使用 {request.engine.upper()} 转换音色")
                convert_voice(
                    self.root,
                    effective_request,
                    vocals,
                    raw,
                    self.rvc,
                    self.ddsp,
                    lambda message: report("convert", 62, message),
                    detected_gender=detected_gender,
                )
                report("align", 80, "正在校正采样率并恢复咬字与高频细节")
                restore_detail(request.voice, raw, vocals, converted, ffmpeg)
                publish(converted_cache, {"converted.wav": converted})
            report("mix", 90, "正在匹配响度并混音")
            mix_tracks(converted, accompaniment, mixed, request.balance)
            validate_audio(mixed, require_signal=True)
            publish(master_cache, {"final.wav": mixed})

        extension = request.output_format.lower()
        identity = digest(str(job_dir.resolve()))[:10]
        output = (
            self.root
            / "workspace/outputs"
            / (f"{request.input_path.stem[:60]}_{request.voice.id}_{identity}.{extension}")
        )
        report("export", 97, "正在导出结果")
        export_audio(mixed, output, ffmpeg)
        write_json(
            job_dir / "validation.json",
            {
                "engine": request.engine,
                "voice": request.voice.id,
                "effective_pitch": effective_pitch,
                "output": str(output),
                "master": str(mixed),
                "source_separation": stems.key,
                "conversion": key,
                "balance": request.balance,
            },
        )
        report("export", 100, "翻唱已完成")
        return output
