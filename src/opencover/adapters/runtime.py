"""Runtime discovery shared by the app and its external Python workers."""

from __future__ import annotations

import json
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Callable


def worker_script(root: Path, filename: str) -> Path:
    """Resolve one script consistently, including PyInstaller onefile bundles."""
    paths = [root / "src/opencover/workers", root / "_internal/workers", root / "_opencover_runtime/workers"]
    if getattr(sys, "_MEIPASS", None):
        paths.insert(0, Path(sys._MEIPASS) / "workers")
    return next((folder / filename for folder in paths if (folder / filename).is_file()), paths[0] / filename)


def progress_reader(callback: Callable[[int, int], None] | None) -> Callable[[str], None]:
    prefix = "OPENCOVER_PROGRESS "

    def read(line: str) -> None:
        if not callback or not line.startswith(prefix):
            return
        try:
            data = json.loads(line[len(prefix) :])
            done, total = int(data["done"]), int(data["total"])
        except (TypeError, KeyError, ValueError, OverflowError):
            return
        if 0 <= done <= total and total > 0:
            callback(done, total)

    return read


def _runtime_python(root: Path) -> Path:
    candidates = [
        root / "python.exe",
        root / "runtime" / "python.exe",
        root / "runtime" / "Scripts" / "python.exe",
    ]
    return next((path for path in candidates if path.is_file()), candidates[-1])


def _venv_base_available(runtime: Path) -> bool:
    """Return false when a uv/venv launcher points at a deleted base Python."""
    config = runtime.parent.parent / "pyvenv.cfg"
    if not config.is_file():
        return True
    try:
        home = next(
            line.split("=", 1)[1].strip()
            for line in config.read_text(encoding="utf-8-sig").splitlines()
            if line.partition("=")[0].strip().lower() == "home"
        )
    except (OSError, StopIteration):
        return False
    base = Path(home)
    return base.is_dir() and any(
        candidate.is_file() for candidate in (base / "python.exe", base / "Scripts" / "python.exe")
    )


@lru_cache(maxsize=32)
def _probe_python_launcher(path: str, size: int, modified_ns: int) -> bool:
    del size, modified_ns  # They intentionally invalidate the cache when a launcher is repaired.
    try:
        result = subprocess.run(
            [path, "--version"],
            capture_output=True,
            check=False,
            shell=False,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _python_launcher_available(runtime: Path) -> bool:
    try:
        stat = runtime.stat()
    except OSError:
        return False
    return _probe_python_launcher(str(runtime), stat.st_size, stat.st_mtime_ns)


def _marker(root: Path) -> dict[str, object]:
    try:
        data = json.loads((root / "backend.json").read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}
