from __future__ import annotations

import json
import os
from pathlib import Path

from .base import BackendStatus, BackendUnavailable, run_checked
from .runtime import (
    _marker,
    _python_launcher_available,
    _runtime_python,
    _venv_base_available,
)


class VocalParseAdapter:
    """Pinned singing transcription backend used only before human lyric review."""

    backend_id = "vocalparse"
    code_revision = "e7b3946c940a9216a5314f9ba11a19fd70a6befb"
    model_revision = "4c617b1a88c8e663351d9072c549d81d7f78a36f"
    model_sha256 = "08a69f96082ed962950b7a6e90cd1482e87b132cecab1d805a7a024fcee7b08d"
    model_size = 4_076_867_480

    def __init__(self, root: Path):
        self.root = root

    @property
    def runtime(self) -> Path:
        return _runtime_python(self.root)

    @property
    def repository(self) -> Path:
        return self.root / "source"

    @property
    def model(self) -> Path:
        return self.root / "models" / "VocalParse" / "model.safetensors"

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        installed = (
            self.runtime.is_file()
            and (self.repository / "vocalparse" / "demo.py").is_file()
            and self.model.is_file()
            and self.model.stat().st_size == self.model_size
        )
        runtime_available = (
            installed and _venv_base_available(self.runtime) and _python_launcher_available(self.runtime)
        )
        pinned = (
            metadata.get("commit") == self.code_revision
            and metadata.get("model_revision") == self.model_revision
            and str(metadata.get("model_sha256", "")).lower() == self.model_sha256
        )
        runnable = runtime_available and pinned and metadata.get("smoke_test_passed") is True
        if runnable:
            detail = str(metadata.get("detail", "VocalParse 歌词/音符联合识别已通过真实 GPU 测试"))
        elif installed and not runtime_available:
            detail = "VocalParse 独立 Python 运行时已丢失或断链"
        elif installed and not pinned:
            detail = "VocalParse 代码或模型版本尚未固定到已验证版本"
        elif installed:
            detail = "VocalParse 文件存在，但尚未通过真实 GPU 歌声识别"
        else:
            detail = "缺少 VocalParse 独立环境、官方源码或完整模型权重"
        return BackendStatus(
            self.backend_id,
            "VocalParse 自动识词",
            installed,
            runnable,
            str(metadata.get("commit", "未验证")),
            detail,
        )

    def transcribe(self, request_file: Path, runner: Path) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("VocalParse 运行脚本缺失")
        project_root = self.root.parents[1]
        temp_dir = project_root / "workspace" / "tmp" / "vocalparse"
        cache_dir = project_root / "workspace" / "cache" / "huggingface"
        temp_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update(
            {
                "TEMP": str(temp_dir),
                "TMP": str(temp_dir),
                "HF_HOME": str(cache_dir),
                "HF_HUB_CACHE": str(cache_dir / "hub"),
                "HF_XET_CACHE": str(cache_dir / "xet"),
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "PYTHONPATH": str(self.repository) + os.pathsep + env.get("PYTHONPATH", ""),
            }
        )
        run_checked(
            [str(self.runtime), "-X", "utf8", str(runner.resolve()), str(request_file.resolve())],
            self.root,
            timeout=7200,
            env=env,
        )
        request = json.loads(request_file.read_text(encoding="utf-8"))
        output = Path(str(request["output_path"]))
        if not output.is_file() or output.stat().st_size < 32:
            raise RuntimeError("VocalParse 没有生成有效识别结果")
        return output
