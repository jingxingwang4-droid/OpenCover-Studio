"""Local source separation adapters and their isolated process settings."""

from __future__ import annotations

import os
from pathlib import Path

from opencover.core.files import atomic_copy

from .base import BackendStatus, BackendUnavailable, run_checked
from .runtime import (
    _marker,
    _python_launcher_available,
    _runtime_python,
    _venv_base_available,
)


class MSSTAdapter:
    backend_id = "msst"

    def __init__(self, root: Path):
        self.root = root

    def status(self) -> BackendStatus:
        exe, script = (
            _runtime_python(self.root),
            self.root / "Music-Source-Separation-Training" / "inference.py",
        )
        installed = exe.is_file() and script.is_file()
        metadata = _marker(self.root)
        runnable = installed and metadata.get("smoke_test_passed") is True
        detail = (
            "MDX23C 已通过真实分离"
            if runnable
            else (
                "源码/环境存在但尚未通过真实分离 smoke test"
                if installed
                else "未安装 MSST 代码、环境和分离模型"
            )
        )
        return BackendStatus(
            "msst", "MSST", installed, runnable, str(metadata.get("commit", "未验证")), detail
        )

    def separate(
        self, input_dir: Path, output_dir: Path, model_type: str, config: Path, checkpoint: Path
    ) -> Path:
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        args = [
            str(_runtime_python(self.root)),
            "inference.py",
            "--model_type",
            model_type,
            "--config_path",
            str(config),
            "--start_check_point",
            str(checkpoint),
            "--input_folder",
            str(input_dir),
            "--store_dir",
            str(output_dir),
            "--device_ids",
            "0",
            "--disable_detailed_pbar",
        ]
        run_checked(args, self.root / "Music-Source-Separation-Training")
        wavs = list(output_dir.rglob("*.wav"))
        if not wavs:
            raise RuntimeError("MSST 没有生成分轨")
        return output_dir


class UVR5Adapter:
    """Headless UVR5 chain: total vocals, lead-vocal split, then de-reverb."""

    backend_id = "uvr5"
    pipeline_id = "uvr5-voc-ft-5hp-karaoke-anvuew-dereverb-v2"
    vocal_model_name = "UVR-MDX-NET-Voc_FT.onnx"
    lead_model_name = "5_HP-Karaoke-UVR.pth"
    dereverb_model_name = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
    dereverb_config_name = "dereverb_mel_band_roformer_anvuew.yaml"

    def __init__(self, root: Path, ffmpeg_bin: Path):
        self.root = root
        self.ffmpeg_bin = ffmpeg_bin

    @property
    def runtime(self) -> Path:
        return _runtime_python(self.root)

    @property
    def audio_separator_package(self) -> Path:
        return self.root / "runtime" / "Lib" / "site-packages" / "audio_separator"

    @property
    def model_dir(self) -> Path:
        return self.root / "models_runtime"

    @property
    def model_paths(self) -> tuple[Path, ...]:
        return (
            self.model_dir / self.vocal_model_name,
            self.model_dir / self.lead_model_name,
            self.model_dir / self.dereverb_model_name,
            self.model_dir / self.dereverb_config_name,
        )

    def status(self) -> BackendStatus:
        metadata = _marker(self.root)
        installed = (
            self.runtime.is_file()
            and self.audio_separator_package.is_dir()
            and self.ffmpeg_bin.is_dir()
            and all(path.is_file() and path.stat().st_size > 1024 for path in self.model_paths)
        )
        runtime_available = (
            installed
            and _venv_base_available(self.runtime)
            and _python_launcher_available(self.runtime)
        )
        runnable = (
            runtime_available
            and metadata.get("smoke_test_passed") is True
            and metadata.get("pipeline_id") == self.pipeline_id
        )
        if runnable:
            detail = str(metadata.get("detail", "UVR5 三阶段主唱分离与强去混响已通过真实测试"))
        elif installed and not runtime_available:
            detail = "UVR5 Python 运行时已丢失或断链，请修复组件后重试"
        elif installed:
            detail = "UVR5 文件存在，但尚未通过三阶段真实分离测试"
        else:
            detail = "缺少 UVR5 独立环境、总人声/主唱拆分模型或强去混响模型"
        return BackendStatus(
            self.backend_id,
            "UVR5 推荐分离",
            installed,
            runnable,
            str(metadata.get("version", metadata.get("commit", "未验证"))),
            detail,
        )

    def _environment(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PATH"] = str(self.ffmpeg_bin) + os.pathsep + env.get("PATH", "")
        return env

    def _run_model(self, source: Path, output_dir: Path, model_name: str) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        args = [
            str(self.runtime),
            "-X",
            "utf8",
            "-c",
            "from audio_separator.utils.cli import main; main()",
            str(source),
            "-m",
            model_name,
            "--model_file_dir",
            str(self.model_dir),
            "--output_dir",
            str(output_dir),
            "--output_format",
            "WAV",
            "--sample_rate",
            "44100",
            "--mdx_segment_size",
            "256",
            "--mdx_overlap",
            "0.5",
            "--mdxc_overlap",
            "8",
            "--mdxc_batch_size",
            "1",
            "--vr_window_size",
            "320",
            "--vr_aggression",
            "10",
            "--vr_enable_tta",
            "--vr_high_end_process",
            "--use_soundfile",
            "--log_level",
            "info",
        ]
        run_checked(args, self.root, timeout=7200, env=self._environment())

    @staticmethod
    def _model_stem(output_dir: Path, stem: str, model_name: str) -> Path | None:
        """Select this stage's stem even when input filenames contain old stem labels."""
        model_token = Path(model_name).stem
        return next(
            (path for path in output_dir.glob("*.wav") if f"_({stem})_{model_token}" in path.name),
            None,
        )

    def split_mix(self, input_audio: Path, stage1: Path) -> tuple[Path, Path]:
        """Return all sung parts and the bed, without filtering harmonies."""
        status = self.status()
        if not status.runnable:
            raise BackendUnavailable(status.detail)
        self._run_model(input_audio, stage1, self.vocal_model_name)
        source_vocals = self._model_stem(stage1, "Vocals", self.vocal_model_name)
        source_other = self._model_stem(stage1, "Instrumental", self.vocal_model_name)
        if source_vocals is None or source_other is None:
            raise RuntimeError("UVR5 第一阶段未生成预期的人声/伴奏轨")
        return source_vocals, source_other

    def separate(self, input_audio: Path, output_dir: Path) -> Path:
        source_vocals, source_other = self.split_mix(input_audio, output_dir / "stage1_total_vocals")
        stage2 = output_dir / "stage2_lead_vocal"
        stage3 = output_dir / "stage3_dereverb"
        self._run_model(source_vocals, stage2, self.lead_model_name)
        lead_vocals = self._model_stem(stage2, "Vocals", self.lead_model_name)
        backing_vocals = self._model_stem(stage2, "Instrumental", self.lead_model_name)
        if lead_vocals is None or backing_vocals is None:
            raise RuntimeError("UVR5 第二阶段未生成预期的主唱/和声轨")
        self._run_model(lead_vocals, stage3, self.dereverb_model_name)
        dry_vocals = next(stage3.glob("*_(No Reverb)_*.wav"), None)
        if dry_vocals is None:
            dry_vocals = next(stage3.glob("*_(noreverb)_*.wav"), None)
        if dry_vocals is None:
            dry_vocals = next(stage3.glob("*_(Dry)_*.wav"), None)
        if dry_vocals is None:
            raise RuntimeError("UVR5 第三阶段未生成去混响主唱")
        for source, target_name in (
            (dry_vocals, "vocals.wav"),
            (source_other, "other.wav"),
            (source_vocals, "total_vocals.wav"),
            (backing_vocals, "backing_vocals.wav"),
        ):
            target = output_dir / target_name
            atomic_copy(source, target)
        return output_dir
