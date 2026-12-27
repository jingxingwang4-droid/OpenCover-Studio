"""Stage and check the two incompatible, offline Transformer stacks in the full edition."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable


MODELS = ("SheetSage2", "mert_pinned", "YuE2-3B", "YuE2-Vae")
REQUIRED = (
    "upstream/src/yue2/pipeline.py",
    "sheetdeps/transformers/__init__.py",
    "sheetadd/pkg_resources/__init__.py",
    "models/SheetSage2/modeling_sheetsage2.py",
    "models/mert_pinned/modeling_mert2.py",
    "models/YuE2-3B/qwen.tiktoken",
    "models/YuE2-3B/weights_manifest.json",
    "models/YuE2-Vae/weights_manifest.json",
    *(f"models/{name}/{file}" for name in MODELS for file in ("config.json", "model.safetensors")),
)
IGNORE = shutil.ignore_patterns(
    ".git",
    ".cache",
    ".pytest_cache",
    ".lock",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.log",
    "direct_url.json",
    "*.egg-link",
    "__editable__*",
    ".env",
    "pyvenv.cfg",
)


def _check_files(folder: Path) -> None:
    for rel in REQUIRED:
        path = folder / rel
        if not path.is_file() or not path.stat().st_size:
            raise FileNotFoundError(f"Missing YuE2 component: {path}")


def stage_yue2(
    source: Path,
    dest: Path,
    portable_runtime: Callable[[Path, Path], None],
) -> None:
    """Copy into a new external_backends/yue2; never copy mutable HF state or venv launchers."""
    source, dest = source.resolve(), dest.resolve()
    if dest.is_relative_to(source) or dest.exists():
        raise FileExistsError(f"Expected a fresh YuE2 staging directory: {dest}")
    _check_files(source)
    marker = json.loads((source / "backend.json").read_text(encoding="utf-8-sig"))
    dest.mkdir(parents=True)
    metadata = {k: marker[k] for k in ("commit", "version", "seed", "temperature") if k in marker}
    (dest / "backend.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    # In particular, retain wheel test/support subpackages that NumPy and SciPy import.
    for rel in ("upstream", "sheetdeps", "sheetadd", *(f"models/{name}" for name in MODELS)):
        shutil.copytree(source / rel, dest / rel, ignore=IGNORE)
    runtime = source / "runtime"
    target = dest / "runtime"
    if (runtime / "pyvenv.cfg").is_file():
        packages = Path("Lib/site-packages")
        shutil.copytree(runtime / packages, target / packages, ignore=IGNORE)
        portable_runtime(runtime, target)
    else:
        shutil.copytree(runtime, target, ignore=IGNORE)
    if (target / "pyvenv.cfg").exists() or not (target / "python.exe").is_file():
        raise RuntimeError("YuE2 needs standalone runtime/python.exe")
    _check_files(dest)


def _probe(backend: Path, phase: str) -> dict:
    """Run inside the staged Python only, with an empty hub cache and no music generation."""
    runtime = backend / "runtime"
    if not all(Path(prefix).resolve() == runtime for prefix in (sys.prefix, sys.base_prefix)):
        raise RuntimeError(f"YuE2 opened external Python: {sys.base_prefix}")
    if any(not Path(p).resolve().is_relative_to(runtime) for p in sys.path):
        raise RuntimeError(f"YuE2 has external search paths: {sys.path}")
    sheet = phase == "transcription"
    paths = [backend / "sheetdeps", backend] if sheet else [backend / "upstream/src"]
    sys.path[:0] = [str(p) for p in (*paths, backend / "sheetadd")]
    import torch
    import transformers

    parent = paths[0] if sheet else runtime
    if not Path(transformers.__file__).resolve().is_relative_to(parent):
        raise RuntimeError(f"Wrong Transformers installation for {phase}")
    models = backend / "models"
    result = {"torch": torch.__version__, "transformers": transformers.__version__}
    if sheet:
        from models.SheetSage2.modeling_sheetsage2 import SheetSage2Model

        # This exercises MERT's pinned local Python modules, hash check and adapter merge.
        model = SheetSage2Model.from_pretrained(
            str(models / "SheetSage2"),
            base_model_path=str(models / "mert_pinned"),
            local_files_only=True,
        )
        result["encoder"] = type(model.encoder).__name__
    else:
        import soundfile
        from yue2 import YuE2Pipeline
        from yue2.modeling_vae import YuE2VAE
        from yue2.modeling_yue2 import YuE2ForCausalLM

        # Pipeline construction checks both weight manifests and opens the local tokenizer.
        pipeline = YuE2Pipeline.from_pretrained(
            str(models / "YuE2-3B"),
            vae=str(models / "YuE2-Vae"),
            local_files_only=True,
            device="cpu",
            progress=False,
        )
        result.update(
            modules=[YuE2ForCausalLM.__name__, YuE2VAE.__name__],
            soundfile=soundfile.__version__,
            weights=pipeline.weights,
        )
    return result


def verify_yue2(dest: Path) -> dict:
    """Verify the staged backend without writing test files into the final archive."""
    dest = dest.resolve()
    _check_files(dest)
    interpreter = dest / "runtime/python.exe"
    report = {}
    with tempfile.TemporaryDirectory(prefix="yue2-check-") as tmp:
        env = {
            k: os.environ[k]
            for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
            if k in os.environ
        }
        windows = Path(env["SYSTEMROOT"])
        env.update(
            PATH=os.pathsep.join(map(str, [windows / "System32", windows])),
            TEMP=tmp,
            TMP=tmp,
            TMPDIR=tmp,
            USERPROFILE=tmp,
            HF_HOME=tmp,
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
            TORCH_HOME=tmp,
            XDG_CACHE_HOME=tmp,
            CUDA_VISIBLE_DEVICES="-1",
            OMP_NUM_THREADS="4",
            MKL_NUM_THREADS="4",
        )
        for phase in ("transcription", "generation"):
            proc = subprocess.run(
                [
                    str(interpreter),
                    "-I",
                    "-B",
                    "-X",
                    "utf8",
                    str(Path(__file__).resolve()),
                    str(dest),
                    phase,
                ],
                cwd=tmp,
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=300,
            )
            if proc.returncode:
                raise RuntimeError(f"YuE2 {phase} ({proc.returncode}): {proc.stderr[-3000:]}")
            report[phase] = json.loads(proc.stdout.strip().splitlines()[-1])
    return report


if __name__ == "__main__":
    print(json.dumps(_probe(Path(sys.argv[1]), sys.argv[2])))
