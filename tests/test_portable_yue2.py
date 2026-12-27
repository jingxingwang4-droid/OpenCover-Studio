"""Checks for the private full edition, using tiny dummy files instead of model weights."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def portable(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import portable_yue2

    return portable_yue2


@pytest.fixture
def source(tmp_path, portable):
    root = tmp_path / "开发环境"
    for rel in (
        *portable.REQUIRED,
        "hf/token",
        "runtime/Scripts/python.exe",
        "runtime/Lib/site-packages/numpy/tests/test_support.py",
        "runtime/Lib/site-packages/example.dist-info/direct_url.json",
        "runtime/Lib/site-packages/__editable__.pth",
        "sheetdeps/.lock",
        "sheetadd/__pycache__/tmp.pyc",
        "models/old/model.safetensors",
    ):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"dummy")
    (root / "runtime/pyvenv.cfg").write_text("home = old-home", encoding="utf-8")
    (root / "backend.json").write_text(
        json.dumps({"commit": "abc", "version": "3B", "experiment": "private"}),
        encoding="utf-8",
    )
    return root


def test_stage_yue2_preserves_offline_modules_and_strips_development_files(
    portable, source, tmp_path
):
    target = tmp_path / "独立版 03" / "external_backends" / "yue2"

    def install_python(venv, runtime):
        assert venv == source / "runtime"
        assert (runtime / "Lib/site-packages/numpy/tests/test_support.py").is_file()
        (runtime / "python.exe").write_bytes(b"standalone")

    portable.stage_yue2(source, target, install_python)
    assert (target / "runtime/python.exe").read_bytes() == b"standalone"
    assert json.loads((target / "backend.json").read_text()) == {"commit": "abc", "version": "3B"}
    assert set(p.name for p in (target / "models").iterdir()) == set(portable.MODELS)
    for rel in (
        "runtime/pyvenv.cfg",
        "runtime/Scripts",
        "hf",
        "sheetdeps/.lock",
        "sheetadd/__pycache__",
    ):
        assert not (target / rel).exists()
    assert not list(target.rglob("direct_url.json"))
    assert not list(target.rglob("__editable__*"))
    with pytest.raises(FileExistsError):
        portable.stage_yue2(source, target, install_python)
    assert (source / "runtime/pyvenv.cfg").read_text() == "home = old-home"


def test_stage_yue2_requires_local_mert_before_copy(portable, source, tmp_path):
    (source / "models/mert_pinned/model.safetensors").unlink()
    destination = tmp_path / "missing"
    with pytest.raises(FileNotFoundError, match="mert_pinned"):
        portable.stage_yue2(source, destination, lambda *_: None)
    assert not destination.exists()
