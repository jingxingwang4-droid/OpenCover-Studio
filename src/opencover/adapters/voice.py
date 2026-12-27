"""RVC and DDSP backend processes. Neither imports model code in the host."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Callable

from opencover.core.files import atomic_copy, digest, file_hash, file_identity

from .base import BackendStatus, BackendUnavailable, run_checked, run_checked_streaming
from .runtime import (
    _marker,
    _runtime_python,
    progress_reader,
)


def voice_runtime_identity(backend: Path, engine: str) -> str:
    """Identify installed conversion code and shared models without loading them."""
    if engine == "rvc":
        scripts = (
            "source/rvc/wrapper/cli/cli.py",
            "source/rvc/modules/vc/modules.py",
            "source/rvc/modules/vc/pipeline.py",
        )
        weights = ("models/hubert_base.pt", "models/rmvpe.pt")
    elif engine == "ddsp":
        scripts = ("DDSP-SVC/main_reflow.py",)
        weights = ()
    else:
        raise ValueError("音色转换引擎无效")
    return digest(
        _marker(backend).get("commit"),
        [(name, file_hash(backend / name)) for name in scripts if (backend / name).is_file()],
        [file_identity(backend / name) for name in weights if (backend / name).is_file()],
    )


def _faiss_safe_index(index: Path) -> Path:
    """Return an ASCII-only cached path for FAISS on Windows when needed."""
    resolved = index.resolve()
    try:
        str(resolved).encode("ascii")
        return resolved
    except UnicodeEncodeError:
        pass
    digest = file_hash(resolved)
    cache_dir = Path(tempfile.gettempdir()) / "OpenCoverStudio" / "faiss"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{digest}.index"
    if (
        not cached.is_file()
        or cached.stat().st_size != resolved.stat().st_size
        or file_hash(cached) != digest
    ):
        atomic_copy(resolved, cached)
    return cached


class RVCAdapter:
    backend_id = "rvc"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        exe = _runtime_python(self.root)
        metadata = _marker(self.root)
        installed = (
            exe.is_file()
            and (self.root / "source").is_dir()
            and (self.root / "models" / "hubert_base.pt").is_file()
            and (self.root / "models" / "rmvpe.pt").is_file()
        )
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = (
            "独立 CLI 环境已通过 smoke test"
            if runnable
            else (
                "环境存在但尚未通过真实推理 smoke test"
                if installed
                else "缺少 RVC CLI、HuBERT 或 RMVPE 文件"
            )
        )
        return BackendStatus(
            "rvc", "RVC", installed, runnable, str(metadata.get("commit", "未验证")), detail
        )

    def _environment(self) -> dict[str, str]:
        """Resolve RVC resources from this copy instead of a build-machine .env."""
        project_root = (
            self.root.parent.parent
            if self.root.parent.name == "external_backends"
            else self.root.parent
        )
        model_root = (self.root / "models").resolve()
        workspace = project_root / "workspace"
        temp_dir = workspace / "temp" / "rvc"
        output_dir = workspace / "outputs"
        temp_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.update(
            {
                "weight_root": str(model_root),
                "weight_uvr5_root": "",
                "index_root": str(model_root),
                "rmvpe_root": str(model_root),
                "hubert_path": str(model_root / "hubert_base.pt"),
                "save_uvr_path": str(output_dir.resolve()),
                "TEMP": str(temp_dir.resolve()),
                "TMP": str(temp_dir.resolve()),
            }
        )
        ffmpeg_root = project_root / "ffmpeg"
        ffmpeg_bin = next(
            (path for path in ffmpeg_root.glob("*/bin") if (path / "ffmpeg.exe").is_file()),
            None,
        )
        if ffmpeg_bin is not None:
            env["PATH"] = str(ffmpeg_bin.resolve()) + os.pathsep + env.get("PATH", "")
        return env

    def convert(
        self,
        input_audio: Path,
        output_audio: Path,
        model: Path,
        pitch: int,
        index: Path | None = None,
        *,
        f0_method: str = "rmvpe",
        index_rate: float = 0.75,
        protect: float = 0.33,
        rms_mix_rate: float = 0.25,
    ) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        usable_index = _faiss_safe_index(index) if index else None
        args = [
            str(_runtime_python(self.root).resolve()),
            "-m",
            "rvc.wrapper.cli.cli",
            "infer",
            "-m",
            str(model.resolve()),
            "-i",
            str(input_audio.resolve()),
            "-o",
            str(output_audio.resolve()),
            "-fu",
            str(pitch),
            "-fm",
            f0_method,
            "-ir",
            str(index_rate if usable_index else 0),
            "-rmr",
            str(rms_mix_rate),
            "-p",
            str(protect),
        ]
        # TEMP can also contain Chinese characters. FAISS needs an ASCII
        # basename relative to the child cwd, even when its cache is on E:.
        working_directory = self.root
        if usable_index:
            working_directory = usable_index.parent
            args += ["-if", usable_index.name]
        output_audio.parent.mkdir(parents=True, exist_ok=True)
        result = run_checked(args, working_directory, env=self._environment())
        if result is not None and usable_index and index_rate > 0:
            diagnostic = (result.stdout or "") + (result.stderr or "")
            if "Traceback (most recent call last)" in diagnostic:
                raise RuntimeError(
                    "RVC 索引推理异常，拒绝把无索引回退结果当作成功：" + diagnostic[-2000:]
                )
        if not output_audio.is_file() or output_audio.stat().st_size < 1024:
            raise RuntimeError("RVC 没有生成有效输出")
        return output_audio

    def convert_batch(
        self,
        request_file: Path,
        runner: Path,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        if not runner.is_file():
            raise BackendUnavailable("RVC 分段运行脚本缺失")
        on_line = progress_reader(progress)
        request = json.loads(request_file.read_text(encoding="utf-8"))
        working_directory = self.root
        usable_index = _faiss_safe_index(Path(request["index"])) if request.get("index") else None
        if usable_index:
            working_directory = usable_index.parent
            request["index"] = usable_index.name
        request["model"] = str(Path(request["model"]).resolve())
        request["items"] = [
            {
                **item,
                "input": str(Path(item["input"]).resolve()),
                "output": str(Path(item["output"]).resolve()),
            }
            for item in request["items"]
        ]
        # Never rewrite the task's original request; concurrent invocations get
        # independent transport files and all paths survive the index cwd change.
        prepared = request_file.with_name(f".{request_file.stem}.{uuid.uuid4().hex}.json")
        try:
            prepared.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            result = run_checked_streaming(
                [
                    str(_runtime_python(self.root).resolve()),
                    "-X",
                    "utf8",
                    str(runner.resolve()),
                    str(prepared.resolve()),
                ],
                working_directory,
                on_line,
                timeout=7200,
                env=self._environment(),
            )
            if usable_index and float(request.get("index_rate", 0)) > 0:
                diagnostic = (result.stdout or "") + (result.stderr or "")
                if "Traceback (most recent call last)" in diagnostic:
                    raise RuntimeError(
                        "RVC 索引推理异常，拒绝把无索引回退结果当作成功：" + diagnostic[-2000:]
                    )
        finally:
            prepared.unlink(missing_ok=True)


class DDSPAdapter:
    backend_id = "ddsp"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        exe, script = _runtime_python(self.root), self.root / "DDSP-SVC" / "main_reflow.py"
        installed = exe.is_file() and script.is_file()
        metadata = _marker(self.root)
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = (
            "main_reflow.py 已通过真实推理"
            if runnable
            else ("环境存在但尚未通过真实推理 smoke test" if installed else "未安装官方 DDSP-SVC 环境")
        )
        return BackendStatus(
            "ddsp", "DDSP-SVC", installed, runnable, str(metadata.get("commit", "未验证")), detail
        )

    def _environment(self) -> dict[str, str]:
        project_root = self.root.parents[1]
        temp_dir = project_root / "workspace" / "temp" / "ddsp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.update({"TEMP": str(temp_dir), "TMP": str(temp_dir)})
        return env

    def convert(
        self,
        input_audio: Path,
        output_audio: Path,
        model: Path,
        pitch: int,
        config: Path | None = None,
        *,
        f0_method: str = "rmvpe",
        f0_min: float = 50,
        f0_max: float = 1100,
        threshold_db: float = -60,
    ) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        output_audio.parent.mkdir(parents=True, exist_ok=True)
        args = [
            str(_runtime_python(self.root)),
            "main_reflow.py",
            "-i",
            str(input_audio),
            "-m",
            str(model),
            "-o",
            str(output_audio),
            "-k",
            str(pitch),
            "-id",
            "1",
            "-pe",
            f0_method,
            "-fmin",
            str(f0_min),
            "-fmax",
            str(f0_max),
            "-th",
            str(threshold_db),
        ]
        run_checked(args, self.root / "DDSP-SVC", env=self._environment())
        if not output_audio.is_file() or output_audio.stat().st_size < 1024:
            raise RuntimeError("DDSP-SVC 没有生成有效输出")
        return output_audio
