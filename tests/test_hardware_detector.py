from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from opencover.core.hardware_detector import _memory_profile, detect_hardware


def test_legacy_vram_ranges_select_reduced_memory_profiles() -> None:
    assert _memory_profile(3.0) == "极低"
    assert _memory_profile(4.0) == "低"
    assert _memory_profile(6.0) == "标准"
    assert _memory_profile(8.0) == "标准"


def test_legacy_nvidia_metadata_and_cuda_smoke_are_detected(monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    torch_python = tmp_path / "python.exe"
    torch_python.write_bytes(b"test runtime")

    monkeypatch.setattr(
        "opencover.core.hardware_detector.shutil.which",
        lambda name: "C:\\Windows\\System32\\nvidia-smi.exe" if name == "nvidia-smi" else None,
    )

    def fake_run(arguments, **kwargs):  # type: ignore[no-untyped-def]
        command = " ".join(map(str, arguments))
        if "--query-gpu=name,memory.total,driver_version" in command:
            return SimpleNamespace(stdout="NVIDIA GeForce GTX 1060, 6144, 472.12\n")
        if "--query-gpu=compute_cap" in command:
            return SimpleNamespace(stdout="6.1\n")
        if str(torch_python) in command:
            return SimpleNamespace(stdout=json.dumps({"ok": True, "cap": [6, 1], "fp16": True}) + "\n")
        return SimpleNamespace(stdout="NVIDIA-SMI 472.12    CUDA Version: 11.4\n")

    monkeypatch.setattr("opencover.core.hardware_detector.subprocess.run", fake_run)
    result = detect_hardware(torch_python=str(torch_python), workspace=str(tmp_path))

    assert result.gpu == "NVIDIA GeForce GTX 1060"
    assert result.vram_gb == 6.0
    assert result.driver == "472.12"
    assert result.cuda_reported == "11.4"
    assert result.compute_capability == "6.1"
    assert result.memory_profile == "标准"
    assert result.cuda_smoke is True
    assert result.fp16_supported is True
