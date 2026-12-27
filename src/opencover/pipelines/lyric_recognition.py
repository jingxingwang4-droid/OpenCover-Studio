from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from opencover.adapters.backends import UVR5Adapter, VocalParseAdapter
from opencover.adapters.runtime import worker_script
from opencover.audio.processing import ffmpeg_path
from opencover.core.files import digest, file_hash, read_json, write_json

from .separation import separate, separation_key
from .validation import PreflightError


@dataclass(frozen=True)
class LyricRecognitionRequest:
    input_path: Path


class LyricRecognitionPipeline:
    """Separate lead vocals, transcribe with VocalParse, then stop for human review."""

    def __init__(self, root: Path):
        self.root = root
        self.uvr5 = UVR5Adapter(
            root / "external_backends" / "uvr5",
            (ffmpeg_path(root) or root / "ffmpeg/ffmpeg.exe").parent,
        )
        self.vocalparse = VocalParseAdapter(root / "external_backends" / "vocalparse")

    def _runner(self) -> Path:
        return worker_script(self.root, "vocalparse_runtime.py")

    def preflight(self, request: LyricRecognitionRequest) -> list[str]:
        issues: list[str] = []
        if not request.input_path.is_file():
            issues.append("输入音频不存在")
        if not ffmpeg_path(self.root):
            issues.append("FFmpeg 未安装")
        if not self.uvr5.status().runnable:
            issues.append("UVR5 不可用，无法取得干净主唱")
        if not self.vocalparse.status().runnable:
            issues.append(self.vocalparse.status().detail)
        if not self._runner().is_file():
            issues.append("VocalParse 运行脚本缺失")
        return issues

    def _separate(
        self,
        request: LyricRecognitionRequest,
        job_dir: Path,
        report: Callable[[str, int, str], None],
    ) -> Path:
        return separate(
            request.input_path,
            job_dir,
            self.root / "workspace/cache/separation",
            ffmpeg_path(self.root),
            self.uvr5,
            report,
            purpose="recognize",
        ).vocals

    def run(
        self,
        request: LyricRecognitionRequest,
        job_dir: Path,
        progress: Callable[[str, int, str], None] | None = None,
    ) -> Path:
        issues = self.preflight(request)
        if issues:
            raise PreflightError("；".join(issues))
        report = progress or (lambda stage, value, message: None)
        vocals = self._separate(request, job_dir, report)
        marker = (self.vocalparse.root / "backend.json").read_text(encoding="utf-8")
        key = digest(file_hash(vocals), marker, file_hash(self._runner()))
        cached = self.root / "workspace/cache/vocalparse" / key / "recognition.json"
        try:
            data = read_json(cached)
            lyrics = self._lyrics(data)
            report("recognize_lyrics", 90, "已复用 VocalParse 识别缓存")
        except (OSError, ValueError):
            report("recognize_lyrics", 45, "正在联合识别歌词、音高和一字多音")
            request_file = job_dir / "vocalparse/request.json"
            result_file = job_dir / "vocalparse/recognition.json"
            write_json(
                request_file,
                {
                    "root": str(self.root),
                    "audio_path": str(vocals),
                    "output_path": str(result_file),
                    "attn_implementation": "sdpa",
                    "max_new_tokens": 768,
                },
            )
            self.vocalparse.transcribe(request_file, self._runner())
            data = read_json(result_file)
            lyrics = self._lyrics(data)
            write_json(cached, data)
        artifact_dir = job_dir / "recognized"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        lyrics_file = artifact_dir / "recognized_lyrics.txt"
        score_file = artifact_dir / "vocalparse_score.json"
        lyrics_file.write_text(lyrics + "\n", encoding="utf-8")
        write_json(score_file, data)
        report("review", 100, "识别完成，请人工校对后再开始改词翻唱")
        return lyrics_file

    @staticmethod
    def _lyrics(data: object) -> str:
        value = data.get("lyrics") if isinstance(data, dict) else None
        if not isinstance(value, str) or len("".join(value.split())) < 2:
            raise ValueError("VocalParse 识别歌词为空")
        return value.strip()


def recognition_separation_cache_key(input_path: Path, artifacts: tuple[Path, ...], separator_id: str) -> str:
    return separation_key(input_path, artifacts, separator_id)
