"""Build the local desktop app against this project's existing E-drive resources.

This installs a local EXE, not a portable distribution of backend environments.
"""

import hashlib
import json
import os
import subprocess
import sys
import wave
from datetime import datetime
from pathlib import Path

GUI = "OpenCoverStudio.exe"
WORKER = "OpenCoverStudioWorker.exe"
RUNTIME = "_opencover_runtime"


def _move(source: Path, target: Path, root: Path) -> None:
    """Both sides must be real paths within this installation, on the same volume."""
    base = root.resolve(strict=True)
    for p in (source, target):
        resolved = p.resolve()
        if resolved == base or not resolved.is_relative_to(base) or resolved != p.absolute():
            raise RuntimeError(f"拒绝移动越界目录或链接 {p}")
    if target.exists():
        raise FileExistsError(target)
    source.rename(target)


def install(root: Path, dist: Path, backup: Path):
    """Keep a recoverable previous install. Put the launchable GUI in place last."""
    root = root.resolve(strict=True)
    if not dist.resolve().is_relative_to(root / "workspace" / "local_app_build"):
        raise RuntimeError("未找到本次本机构建目录")
    if not backup.resolve().is_relative_to(root / "workspace" / "source_backups"):
        raise RuntimeError("备份位置必须在项目备份目录内")
    sources = {
        GUI: dist / "OpenCoverStudio" / GUI,
        RUNTIME: dist / "OpenCoverStudio" / RUNTIME,
        WORKER: dist / WORKER,
    }
    if not sources[RUNTIME].is_dir() or any(not sources[n].is_file() for n in (GUI, WORKER)):
        raise FileNotFoundError("构建产物不完整")
    backup.mkdir(parents=True, exist_ok=False)
    previous = []
    installed = []
    try:
        for name in (GUI, WORKER, RUNTIME):
            if (root / name).exists():
                _move(root / name, backup / name, root)
                previous.append(name)
        for name in (RUNTIME, WORKER, GUI):
            _move(sources[name], root / name, root)
            installed.append(name)
    except BaseException:
        for name in reversed(installed):
            _move(root / name, sources[name], root)
        for name in reversed(previous):
            _move(backup / name, root / name, root)
        raise


def source_digest(root: Path) -> str:
    """A GUI and its separate worker must be built from the same source snapshot."""
    digest = hashlib.sha256()
    sources = [
        root / "app.py",
        root / "worker_entry.py",
        *sorted((root / "src/opencover").rglob("*.py")),
    ]
    for file in sources:
        digest.update(file.relative_to(root).as_posix().encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def verify_worker(work: Path, env: dict[str, str]) -> dict:
    """Exercise the exact staged worker and its JSON protocol without a model or live DB."""
    folder = work / "worker-check"
    folder.mkdir()
    source = folder / "离线校验.wav"
    with wave.open(str(source), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(b"\x00\x20" + bytes(31998))
    payload = {
        "kind": "export",
        "root": str(folder),
        "input_path": str(source),
        "options": {"output_format": "wav"},
    }
    request = folder / "request.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    result = subprocess.run(
        [str(work / "dist" / WORKER), str(request)],
        cwd=folder,
        env=env,
        timeout=90,
        check=True,
        stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    events = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line]
    if (
        not events
        or events[-1].get("type") != "result"
        or any(e.get("type") == "error" for e in events)
    ):
        raise RuntimeError("工作进程未能正常导出音频")
    output = Path(events[-1]["path"]).resolve(strict=True)
    if output.parent != folder / "workspace/outputs" or source.read_bytes() != output.read_bytes():
        raise RuntimeError("工作进程导出校验失败")
    return {"events": len(events), "verified_wav": True}


def main():
    root = Path(__file__).resolve().parents[1]
    initial = source_digest(root)
    # Keep an interrupted build and the previous installation intact.
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    work = root / "workspace" / "local_app_build" / stamp
    print("BUILD_DIR " + str(work), flush=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        directory = work / "tmp" / name
        directory.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(directory)
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYINSTALLER_CONFIG_DIR"] = str(work / "pyinstaller_cache")
    # An inherited tool PATH can contain Poppler/libheif ICU and CRT DLLs.
    # Those are incompatible with Qt's Windows ICU imports. Resolve build
    # dependencies from this Python/Qt installation and Windows only.
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    os.environ["PATH"] = os.pathsep.join(
        map(
            str,
            [
                windows / "System32",
                windows,
                Path(sys.executable).parent,
                root / ".venv/Lib/site-packages/PySide6",
            ],
        )
    )
    runtimes = [
        "yue2_runtime.py",
        "alignment_runtime.py",
        "rvc_batch_runtime.py",
        "vocalparse_runtime.py",
        "rvc_training_runtime.py",
    ]
    common = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--paths",
        str(root / "src"),
        "--specpath",
        str(work / "spec"),
        "--distpath",
        str(work / "dist"),
    ]
    for name in runtimes:
        common += ["--add-data", str(root / "src/opencover/workers" / name) + os.pathsep + "workers"]
    gui = common + [
        "--workpath",
        str(work / "gui"),
        "--windowed",
        "--onedir",
        "--contents-directory",
        "_opencover_runtime",
        "--name",
        "OpenCoverStudio",
    ]
    icon = root / "build/图标.ico"
    if icon.is_file():
        gui += ["--icon", str(icon)]
    subprocess.run(gui + [str(root / "app.py")], cwd=root, check=True)
    # The launcher sets TEMP under the active project, including after relocation.
    subprocess.run(
        common
        + [
            "--workpath",
            str(work / "worker"),
            "--console",
            "--onefile",
            "--name",
            "OpenCoverStudioWorker",
            str(root / "worker_entry.py"),
        ],
        cwd=root,
        check=True,
    )
    backup = root / "workspace/source_backups" / ("local_app_" + stamp)
    print("BACKUP_DIR " + str(backup), flush=True)
    # Prove the staged EXE can paint all pages before touching the previous runtime.
    probe = work / "desktop-check"
    env = dict(os.environ, OPENCOVER_ROOT=str(root), QT_QPA_PLATFORM="offscreen")
    subprocess.run(
        [str(work / "dist" / "OpenCoverStudio" / GUI), "--check-ui", str(probe)],
        cwd=root,
        env=env,
        timeout=90,
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    record = json.loads((probe / "verified.json").read_text(encoding="utf-8"))
    if not record.get("frozen") or not record.get("pages"):
        raise RuntimeError("本机桌面构建检查失败")
    worker_check = verify_worker(work, env)
    if source_digest(root) != initial:
        raise RuntimeError("构建期间源码发生变化，已保留上一个版本，请重新构建")
    install(root, work / "dist", backup)
    manifest = {
        "kind": "local_project_install",
        "portable": False,
        "source_sha256": initial,
        "ui_pages": record["pages"],
        "worker_check": worker_check,
        "root": str(root),
        "built_at": datetime.now().isoformat(),
        "executables": {},
    }
    for name in ("OpenCoverStudio.exe", "OpenCoverStudioWorker.exe"):
        path = root / name
        manifest["executables"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    (work / "installed.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("INSTALLED " + str(root / "OpenCoverStudio.exe"), flush=True)


if __name__ == "__main__":
    main()
