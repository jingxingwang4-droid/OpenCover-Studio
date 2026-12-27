"""Backend inventory and compatibility exports for scripts using older import paths."""

from __future__ import annotations

import json
from pathlib import Path

from .base import BackendStatus, BackendUnavailable, run_checked
from .recognition import VocalParseAdapter as VocalParseAdapter
from .runtime import (
    _marker,
    _runtime_python,
)
from .runtime import _python_launcher_available as _python_launcher_available
from .runtime import _venv_base_available as _venv_base_available
from .separators import MSSTAdapter as MSSTAdapter
from .separators import UVR5Adapter as UVR5Adapter
from .voice import DDSPAdapter as DDSPAdapter
from .voice import RVCAdapter as RVCAdapter


def __getattr__(name: str):
    if name in {"GameAdapter", "DiffSingerLegacyAdapter"}:
        from . import synthesis

        return getattr(synthesis, name)
    # Old imports remain valid without loading experimental generators in the app.
    if name in {"AceStepAdapter", "SoulXSingerAdapter", "EspnetVisinger2Adapter", "Vevo2Adapter"}:
        from . import historical

        return getattr(historical, name)
    raise AttributeError(name)


class MarkerBackendAdapter:
    """Expose audited optional-backend state without importing heavy runtimes."""

    def __init__(self, root: Path, backend_id: str, name: str):
        self.root = root
        self.backend_id = backend_id
        self.name = name

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        installed = self.root.is_dir() and bool(metadata or any(self.root.iterdir()))
        runnable = installed and metadata.get("smoke_test_passed") is True
        if runnable:
            detail = str(metadata.get("detail", "已通过真实推理 smoke test"))
        elif installed:
            detail = str(metadata.get("detail", "源码存在，但模型或真实推理尚未通过"))
        else:
            detail = "未安装"
        return BackendStatus(
            self.backend_id,
            self.name,
            installed,
            runnable,
            str(metadata.get("commit", metadata.get("version", "未验证"))),
            detail,
        )


class AlignmentAdapter:
    backend_id = "alignment"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        runtime = _runtime_python(self.root)
        stable_package = self.root / "runtime" / "Lib" / "site-packages" / "stable_whisper"
        model = self.root / "models" / "base.pt"
        installed = runtime.is_file() and stable_package.is_dir() and model.is_file()
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = (
            str(metadata.get("detail", "Whisper 强制对齐已通过真实测试"))
            if runnable
            else (
                "文件存在但尚未通过真实强制对齐"
                if installed
                else "缺少独立运行时、Stable-ts 或 Whisper base 模型"
            )
        )
        return BackendStatus(
            "alignment",
            "歌词对齐",
            installed,
            runnable,
            str(metadata.get("commit", "未验证")),
            detail,
        )

    def align(self, request_file: Path, runner: Path) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("歌词对齐运行脚本缺失")
        run_checked(
            [str(_runtime_python(self.root)), "-X", "utf8", str(runner), str(request_file)],
            self.root,
            timeout=3600,
        )
        request = json.loads(request_file.read_text(encoding="utf-8"))
        output = Path(str(request["output_path"]))
        if not output.is_file() or output.stat().st_size < 32:
            raise RuntimeError("歌词对齐后端没有生成有效 JSON")
        return output
