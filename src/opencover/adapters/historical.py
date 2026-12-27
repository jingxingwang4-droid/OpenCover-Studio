"""Historical adapters retained solely for archived experiments."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

from .base import BackendStatus, BackendUnavailable, run_checked, run_checked_streaming
from .runtime import _runtime_python, _marker, _python_launcher_available, _venv_base_available


class Vevo2Adapter:
    backend_id = "vevo2"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        runtime = _runtime_python(self.root)
        source = self.root / "Amphion" / "models" / "svc" / "vevo2" / "vevo2_utils.py"
        model = self.root / "models" / "Vevo2"
        required = [
            model / "tokenizer" / "prosody_fvq512_6.25hz" / "model.safetensors",
            model / "tokenizer" / "contentstyle_fvq16384_12.5hz" / "model.safetensors",
            model / "contentstyle_modeling" / "posttrained" / "model.safetensors",
            model / "acoustic_modeling" / "fm_emilia101k_singnet7k_repa" / "model.safetensors",
            model / "vocoder" / "model.safetensors",
        ]
        installed = runtime.is_file() and source.is_file()
        runnable = installed and all(path.is_file() for path in required) and metadata.get("smoke_test_passed") is True
        if runnable:
            detail = str(metadata.get("detail", "中文/日文真实推理已通过"))
        elif installed:
            missing = sum(not path.is_file() for path in required)
            detail = f"环境存在，但缺少 {missing} 个必要权重或真实推理未通过"
        else:
            detail = "未安装 Vevo2 独立环境、源码和权重"
        return BackendStatus("vevo2", "Vevo2", installed, runnable, str(metadata.get("commit", "未验证")), detail)

    def generate_batch(self, request_file: Path, runner: Path, progress: Callable[[int, int], None] | None = None) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("Vevo2 运行脚本缺失")
        prefix = "OPENCOVER_PROGRESS "

        def on_line(line: str) -> None:
            if progress is None or not line.startswith(prefix):
                return
            try:
                event = json.loads(line[len(prefix):])
                progress(int(event["done"]), int(event["total"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                return

        run_checked_streaming(
            [str(_runtime_python(self.root)), str(runner), str(request_file)],
            self.root, on_line, timeout=7200,
        )


class SoulXSingerAdapter:
    """Pinned, inference-only SoulX-Singer SVS backend in an isolated runtime."""

    backend_id = "soulx_singer"
    code_revision = "81aeb3ae772c70093c3de74dc23c92d983801ae4"
    model_revision = "40493ad90286056c7a9095035164434a79daa8c9"
    model_sha256 = "447eaf41f91a6b6659d55e9ec3c9b809221724fb8592aebaec35a23751a5b500"

    def __init__(self, root: Path):
        self.root = root

    def _configured_path(self, key: str, default: Path) -> Path:
        value = str(_marker(self.root).get(key, "")).strip()
        if not value:
            return default
        path = Path(value)
        return path if path.is_absolute() else (self.root / path).resolve()

    @property
    def runtime(self) -> Path:
        return self._configured_path("runtime", _runtime_python(self.root))

    @property
    def repository(self) -> Path:
        return self._configured_path("repository", self.root / "SoulX-Singer")

    @property
    def model(self) -> Path:
        return self._configured_path("model", self.root / "models" / "model.pt")

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        source = self.repository / "soulxsinger" / "models" / "soulxsinger.py"
        installed = self.runtime.is_file() and source.is_file() and self.model.is_file()
        runtime_available = installed and _venv_base_available(self.runtime) and _python_launcher_available(self.runtime)
        pinned = (
            metadata.get("commit") == self.code_revision
            and metadata.get("model_revision") == self.model_revision
            and str(metadata.get("model_sha256", "")).lower() == self.model_sha256
        )
        safe_checkpoint = metadata.get("weights_only_load") is True
        runnable = (
            runtime_available
            and pinned
            and safe_checkpoint
            and metadata.get("smoke_test_passed") is True
        )
        if runnable:
            detail = str(metadata.get("detail", "官方 SVS、固定版本与 weights_only 已通过真实推理"))
        elif installed and not runtime_available:
            detail = "SoulX-Singer 独立 Python 运行时已丢失或断链"
        elif installed and not pinned:
            detail = "SoulX-Singer 代码或模型版本未固定到已验证版本"
        elif installed and not safe_checkpoint:
            detail = "SoulX-Singer checkpoint 尚未验证 weights_only 安全加载"
        elif installed:
            detail = "SoulX-Singer 文件存在，但尚未通过真实 SVS smoke test"
        else:
            detail = "缺少 SoulX-Singer 独立环境、官方 SVS 源码或 model.pt"
        return BackendStatus(
            self.backend_id,
            "SoulX-Singer 自动改词",
            installed,
            runnable,
            str(metadata.get("commit", "未验证")),
            detail,
        )

    def generate(
        self,
        request_file: Path,
        runner: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("SoulX-Singer 独立 worker 缺失")
        prefix = "OPENCOVER_PROGRESS "

        def on_line(line: str) -> None:
            if progress is None or not line.startswith(prefix):
                return
            try:
                event = json.loads(line[len(prefix):])
                progress(int(event["done"]), int(event["total"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                return

        run_checked_streaming(
            [str(self.runtime), "-X", "utf8", str(runner.resolve()), str(request_file.resolve())],
            self.root,
            on_line,
            timeout=7200,
        )

    def prepare_score(
        self,
        request_file: Path,
        runner: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("SoulX-Singer 自动构谱 worker 缺失")
        prefix = "OPENCOVER_SCORE_PROGRESS "

        def on_line(line: str) -> None:
            if progress is None or not line.startswith(prefix):
                return
            try:
                event = json.loads(line[len(prefix):])
                progress(int(event["done"]), int(event["total"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                return

        run_checked_streaming(
            [str(self.runtime), "-X", "utf8", str(runner.resolve()), str(request_file.resolve())],
            self.root,
            on_line,
            timeout=3600,
        )


class AceStepAdapter:
    """Pinned ACE-Step 1.5 package plus the official FlowEdit port."""

    backend_id = "ace_step"
    code_revision = "1b623443303d4816efd9d048fd0a8a8e3ac8243a"
    flowedit_revision = "ca1e85fe9430179831e6bc6be790c332190a3866"
    package_sha256 = "25402adb2a852a8792d0b562af7e9c7c5f84f35503542e0586fb6c033193e486"

    def __init__(self, root: Path):
        self.root = root

    @property
    def runtime(self) -> Path:
        return self.root / "python_embeded" / "python.exe"

    @property
    def checkpoints(self) -> Path:
        return self.root / "checkpoints"

    @property
    def source_root(self) -> Path:
        return self.root / "flowedit_source"

    @property
    def required_files(self) -> tuple[Path, ...]:
        return (
            self.source_root / "OFFICIAL_COMMIT.txt",
            self.source_root / "acestep" / "handler.py",
            self.source_root / "acestep" / "inference.py",
            self.source_root / "acestep" / "models" / "common" / "flow_edit.py",
            self.checkpoints / "vae" / "diffusion_pytorch_model.safetensors",
            self.checkpoints / "Qwen3-Embedding-0.6B" / "model.safetensors",
            self.checkpoints / "acestep-v15-turbo" / "model.safetensors",
            self.checkpoints / "acestep-v15-turbo" / "silence_latent.pt",
            self.checkpoints / "acestep-5Hz-lm-0.6B" / "model.safetensors",
        )

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        installed = self.runtime.is_file() and all(path.is_file() for path in self.required_files)
        runtime_available = installed and _python_launcher_available(self.runtime)
        pinned = (
            metadata.get("commit") == self.code_revision
            and metadata.get("flowedit_source_commit") == self.flowedit_revision
            and str(metadata.get("package_sha256", "")).lower() == self.package_sha256
            and metadata.get("model") == "acestep-v15-turbo"
        )
        runnable = runtime_available and pinned and metadata.get("smoke_test_passed") is True
        if runnable:
            detail = str(metadata.get("detail", "ACE-Step 原生 EDIT/FlowEdit 已通过真实 CUDA 推理"))
        elif installed and not runtime_available:
            detail = "ACE-Step 内嵌 Python 运行时不可执行"
        elif installed and not pinned:
            detail = "ACE-Step 源码、整合包摘要或模型版本尚未固定"
        elif installed:
            detail = str(metadata.get(
                "detail", "ACE-Step 文件已就绪，但尚未通过真实 CUDA 改词 smoke test",
            ))
        else:
            missing = sum(not path.is_file() for path in self.required_files)
            detail = f"ACE-Step 独立后端缺少 {missing} 个源码或模型文件"
        return BackendStatus(
            self.backend_id, "ACE-Step 1.5 原生 EDIT/FlowEdit", installed, runnable,
            str(metadata.get("flowedit_source_commit", "未验证")), detail,
        )

    def _environment(self) -> dict[str, str]:
        project_root = self.root.parents[1]
        workspace = project_root / "workspace"
        temp_dir = workspace / "temp" / "ace_step"
        cache_dir = workspace / "cache" / "ace_step_hf"
        triton_cache_dir = workspace / "cache" / "ace_step_triton"
        temp_dir.mkdir(parents=True, exist_ok=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        triton_cache_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        # The desktop launcher may set PYTHONPATH for OpenCover itself.  Never
        # leak that environment into ACE-Step's independent interpreter.
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.update({
            "TEMP": str(temp_dir),
            "TMP": str(temp_dir),
            "HF_HOME": str(cache_dir),
            "HF_HUB_CACHE": str(cache_dir / "hub"),
            "HF_XET_CACHE": str(cache_dir / "xet"),
            "TRITON_CACHE_DIR": str(triton_cache_dir),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "PYTHONPATH": str(self.root) + os.pathsep + env.get("PYTHONPATH", ""),
            "CUDA_MODULE_LOADING": "LAZY",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
        })
        return env

    def generate(
        self,
        request_file: Path,
        runner: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("ACE-Step 独立 worker 缺失")
        prefix = "OPENCOVER_ACE_PROGRESS "

        def on_line(line: str) -> None:
            if progress is None or not line.startswith(prefix):
                return
            try:
                event = json.loads(line[len(prefix):])
                progress(int(event["done"]), int(event["total"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                return

        run_checked_streaming(
            [str(self.runtime), "-X", "utf8", str(runner.resolve()), str(request_file.resolve())],
            self.root, on_line, timeout=14400, env=self._environment(),
        )
        request = json.loads(request_file.read_text(encoding="utf-8"))
        output = Path(str(request["output_path"]))
        if not output.is_file() or output.stat().st_size < 4096:
            raise RuntimeError("ACE-Step 没有生成有效音频")
        return output


class EspnetVisinger2Adapter:
    backend_id = "espnet_visinger2"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        runtime = _runtime_python(self.root)
        required = [
            self.root / "source" / "espnet2" / "bin" / "svs_inference.py",
            self.root / "frontend" / "resource" / "pinyin_dict.py",
            self.root / "model" / "exp" / "svs_train_visinger2_40singer_raw_phn_None_zh" / "config.yaml",
            self.root / "model" / "exp" / "svs_train_visinger2_40singer_raw_phn_None_zh" / "500epoch.pth",
            self.root / "runtime" / "Lib" / "site-packages" / "typeguard" / "__init__.py",
            self.root / "runtime" / "Lib" / "site-packages" / "pypinyin" / "__init__.py",
        ]
        installed = runtime.is_file() and all(path.is_file() for path in required)
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = str(metadata.get("detail", "44.1 kHz 中文乐谱模型已通过真实合成")) if runnable else (
            "VISinger2 文件存在但真实合成尚未通过" if installed else "缺少 VISinger2 独立环境、源码或权重"
        )
        return BackendStatus(
            self.backend_id, "VISinger2 乐谱歌声", installed, runnable,
            str(metadata.get("model_revision", metadata.get("source_commit", "未验证"))), detail,
        )

    def generate_batch(
        self, request_file: Path, runner: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("VISinger2 运行脚本缺失")
        prefix = "OPENCOVER_PROGRESS "

        def on_line(line: str) -> None:
            if progress is None or not line.startswith(prefix):
                return
            try:
                event = json.loads(line[len(prefix):])
                progress(int(event["done"]), int(event["total"]))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                return

        run_checked_streaming(
            [str(_runtime_python(self.root)), "-X", "utf8", str(runner), str(request_file)],
            self.root, on_line, timeout=7200,
        )
