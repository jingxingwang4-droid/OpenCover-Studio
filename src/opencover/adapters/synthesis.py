from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from .base import BackendStatus, BackendUnavailable, run_checked, run_checked_streaming
from .runtime import (
    _marker,
    _runtime_python,
    progress_reader,
    worker_script,
)


class GameAdapter:
    backend_id = "game"

    def __init__(self, root: Path):
        self.root = root

    def _python(self) -> Path:
        return _runtime_python(self.root)

    @property
    def model_path(self) -> Path:
        return self.root / "models" / "GAME-1.0-small" / "GAME-1.0-small" / "model.pt"

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        source = self.root / "GAME" / "infer.py"
        installed = self._python().is_file() and source.is_file() and self.model_path.is_file()
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = (
            "GAME small 已通过真实 MIDI/文本提取"
            if runnable
            else ("文件存在但尚未通过真实提取" if installed else "缺少 GAME 源码、模型或兼容 runtime")
        )
        return BackendStatus(
            "game", "GAME", installed, runnable, str(metadata.get("commit", "未验证")), detail
        )

    def extract_notes(self, input_dir: Path, output_dir: Path) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        output_dir.mkdir(parents=True, exist_ok=True)
        project = self.root.parents[1]
        runner = worker_script(project, "game_runtime.py")
        if not runner.is_file():
            raise BackendUnavailable("GAME GPU 运行脚本缺失")
        args = [
            str(self._python()),
            "-X",
            "utf8",
            str(runner),
            str(self.root / "GAME"),
            "extract",
            str(input_dir),
            "-m",
            str(self.model_path),
            "--language",
            "zh",
            "--batch-size",
            "1",
            "--num-workers",
            "0",
            "--precision",
            "32-true",
            "--glob",
            "source_*.wav",
            "--output-formats",
            "txt",
            "--pitch-format",
            "name",
            "--round-pitch",
            "--output-dir",
            str(output_dir),
        ]
        result = run_checked(args, self.root / "GAME", timeout=7200)
        (output_dir / "runtime.log").write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
        if not list(output_dir.rglob("source_*.txt")):
            raise RuntimeError("GAME 没有生成音符文本")
        return output_dir

    def refine_notes(
        self,
        source_dir: Path,
        notes_dir: Path,
        output_dir: Path,
        runner: Path,
    ) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("连续 F0 乐谱复核脚本缺失")
        request_file = output_dir.parent / "score_refinement_request.json"
        request_file.write_text(
            json.dumps(
                {
                    "source_dir": str(source_dir),
                    "notes_dir": str(notes_dir),
                    "output_dir": str(output_dir),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        run_checked(
            [str(_runtime_python(self.root)), "-X", "utf8", str(runner), str(request_file)],
            self.root,
            timeout=3600,
        )
        expected = sorted(notes_dir.glob("source_*.txt"))
        if not expected or not all((output_dir / path.name).is_file() for path in expected):
            raise RuntimeError("连续 F0 乐谱复核没有生成完整结果")
        return output_dir


class DiffSingerLegacyAdapter:
    backend_id = "diffsinger"

    def __init__(self, root: Path):
        self.root = root

    def _python(self) -> Path:
        return _runtime_python(self.root.parent / "rvc")

    @property
    def checkpoints(self) -> tuple[Path, ...]:
        demo = self.root / "legacy_demo"
        return (
            demo / "checkpoints" / "0831_opencpop_ds1000" / "model_ckpt_steps_320000.ckpt",
            demo / "checkpoints" / "0102_xiaoma_pe" / "model_ckpt_steps_60000.ckpt",
            demo / "checkpoints" / "0109_hifigan_bigpopcs_hop128" / "model_ckpt_steps_1512000.ckpt",
        )

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        installed = (
            self._python().is_file()
            and (self.root / "legacy_runtime" / "Lib" / "site-packages" / "pypinyin").is_dir()
        )
        runnable = (
            installed
            and all(path.is_file() for path in self.checkpoints)
            and metadata.get("legacy_smoke_test_passed") is True
        )
        detail = (
            "官方 legacy OpenCpop 模型已通过中文真实合成"
            if runnable
            else ("legacy 文件存在但真实合成尚未通过" if installed else "缺少 legacy 模型或兼容 runtime")
        )
        return BackendStatus(
            "diffsinger",
            "DiffSinger",
            installed,
            runnable,
            str(metadata.get("legacy_commit", metadata.get("commit", "未验证"))),
            detail,
        )

    def generate_batch(
        self, request_file: Path, runner: Path, progress: Callable[[int, int], None] | None = None
    ) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("DiffSinger 兼容运行脚本缺失")
        on_line = progress_reader(progress)
        run_checked_streaming(
            [str(self._python()), "-X", "utf8", str(runner), str(request_file)],
            self.root,
            on_line,
            timeout=7200,
        )


# Retained for tools that inspect historical DiffSinger tasks.
def backend_markers(root, generator="diffsinger"):
    if generator != "diffsinger":
        raise ValueError("当前改词翻唱只支持 GAME + DiffSinger")
    parts = []
    for name in ("game", "diffsinger", "alignment", "uvr5"):
        path = root / "external_backends" / name / "backend.json"
        parts.append(path.read_text(encoding="utf-8") if path.is_file() else name + ":missing")
    return "\n".join(parts)
