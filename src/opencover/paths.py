from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


def project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AppPaths:
    root: Path
    workspace: Path
    weights: Path
    assets: Path
    config: Path
    external_backends: Path
    ffmpeg: Path

    @classmethod
    def discover(cls) -> "AppPaths":
        root = Path(os.environ.get("OPENCOVER_ROOT", project_root())).resolve()
        return cls(
            root=root,
            workspace=root / "workspace",
            weights=root / "weights",
            assets=root / "assets",
            config=root / "config",
            external_backends=root / "external_backends",
            ffmpeg=root / "ffmpeg",
        )

    def ensure(self) -> None:
        for path in (
            self.workspace / "outputs",
            self.workspace / "cache",
            self.workspace / "logs",
            self.workspace / "jobs",
            self.weights / "rvc" / "bundled",
            self.weights / "rvc" / "user_models",
            self.weights / "ddsp" / "bundled",
            self.weights / "ddsp" / "user_models",
            self.assets / "backgrounds",
            self.assets / "preview_sources",
            self.assets / "voice_avatars" / "placeholders",
            self.external_backends,
            self.ffmpeg,
        ):
            path.mkdir(parents=True, exist_ok=True)


def ffmpeg_path(root: Path) -> Path | None:
    local = root / "ffmpeg" / "bin" / "ffmpeg.exe"
    if local.is_file():
        return local
    nested = next((path for path in (root / "ffmpeg").glob("*/bin/ffmpeg.exe") if path.is_file()), None)
    if nested:
        return nested
    found = shutil.which("ffmpeg")
    return Path(found) if found else None
