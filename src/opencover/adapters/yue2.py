"""Offline SheetSage2 and YuE2 installation. The UI process never imports torch."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from opencover.core.files import digest, file_hash, file_identity, write_json

from .base import BackendStatus, BackendUnavailable, run_checked_streaming
from .runtime import _marker, _runtime_python, _venv_base_available, worker_script


class YuE2Adapter:
    backend_id = "yue2"

    def __init__(self, root: Path):
        self.root = root
        self.python = _runtime_python(root)
        self.runner = worker_script(root.parents[1], "yue2_runtime.py")
        self.weights = tuple(
            root / "models" / name / "model.safetensors"
            for name in ("SheetSage2", "mert_pinned", "YuE2-3B", "YuE2-Vae")
        )

    def status(self) -> BackendStatus:
        installed = (
            self.python.is_file()
            and (self.root / "upstream/src/yue2/pipeline.py").is_file()
            and (self.root / "models/SheetSage2/modeling_sheetsage2.py").is_file()
            and all(p.is_file() and p.stat().st_size > 1024 for p in self.weights)
        )
        runnable = installed and self.runner.is_file() and _venv_base_available(self.python)
        detail = (
            "按原曲转谱并生成新编伴奏与歌声" if runnable else "缺少 YuE2 运行环境、脚本或转谱与生成模型"
        )
        return BackendStatus(self.backend_id, "YuE2", installed, runnable, "3B", detail)

    def score_fingerprint(self) -> str:
        # A change to the singer does not invalidate the original transcription.
        sheet = self.root / "models/SheetSage2"
        return digest(
            "abc+structure-v1",
            [file_identity(path) for path in self.weights[:2]],
            [file_hash(path) for path in sorted(sheet.glob("*.py"))],
            file_hash(sheet / "config.json"),
        )

    def fingerprint(self) -> str:
        return digest(
            _marker(self.root),
            file_hash(self.runner),
            [file_identity(path) for path in self.weights],
            file_hash(self.root / "upstream/src/yue2/pipeline.py"),
            file_hash(self.root / "models/SheetSage2/modeling_sheetsage2.py"),
        )

    def render(
        self,
        source: Path,
        directory: Path,
        lyrics: str,
        duration: float,
        ffmpeg: Path,
        progress: Callable[[int, str], None],
        score: Path | None = None,
        onsets: tuple[float, ...] = (),
        *,
        seed: int = 777,
    ) -> Path:
        output = directory / "audio.wav"
        request = directory / "request.json"
        write_json(
            request,
            dict(
                backend_dir=str(self.root.resolve()),
                input_path=str(source.resolve()),
                work_dir=str(directory.resolve()),
                lyrics=lyrics,
                duration=duration,
                onsets=onsets,
                seed=seed,
                output_path=str(output.resolve()),
                score_path=str(score.resolve()) if score else None,
            ),
        )

        self._invoke(request, ffmpeg, progress)
        return output

    def _invoke(self, request: Path, ffmpeg: Path, progress: Callable[[int, str], None]) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)

        def notify(line: str) -> None:
            try:
                event = json.loads(line)
                n = int(event["progress"])
                message = str(event["message"])
            except (KeyError, ValueError, OverflowError, TypeError):
                return
            if 0 <= n <= 100:
                progress(n, message)

        env = os.environ.copy()
        env.update(
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            PATH=str(ffmpeg.parent) + os.pathsep + env.get("PATH", ""),
        )
        # -I keeps desktop/other model packages off the isolated runtime path.
        result = run_checked_streaming(
            [
                str(self.python),
                "-I",
                "-B",
                "-X",
                "utf8",
                "-u",
                str(self.runner),
                str(request.resolve()),
            ],
            self.root,
            notify,
            timeout=7200,
            env=env,
        )
        (request.parent / "runtime.log").write_text(
            result.stdout + "\n" + result.stderr, encoding="utf-8"
        )
