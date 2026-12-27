"""Stage the two private editions. Never copy the development workspace or any song."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import wave
import zipfile
from pathlib import Path

from build_private_v02 import ROOT, copytree, fix_faiss, portable_runtime
from portable_yue2 import stage_yue2, verify_yue2
from verify_private_v02 import clean_env, run

WORK = ROOT / "workspace/release_03"
COMMON = WORK / "payload/common"
FULL = WORK / "payload/full"
LITE = ("uvr5", "rvc", "ddsp", "rvc_training", "msst")
EXTRA = ("vocalparse", "alignment")
EDITION = {"lite": "简洁版", "full": "完整版"}


def copy_backend(name: str, folder: Path):
    print("Staging", name, flush=True)
    source = ROOT / "external_backends" / name
    dest = folder / "external_backends" / name
    dest.mkdir(parents=True, exist_ok=False)
    ignore = shutil.ignore_patterns(
        ".git",
        ".github",
        ".env",
        "node_modules",
        "__pycache__",
        ".cache",
        ".pytest_cache",
        ".ruff_cache",
        "*.pyc",
        "*.pyo",
        "*.log",
        "*.egg-link",
        "direct_url.json",
        "__editable__*",
        ".ipynb_checkpoints",
        "pyvenv.cfg",
        "*.ipynb",
        "logs",
        "wandb",
        "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956*",
        "Reverb_HQ_By_FoxJoy.onnx",
    )
    shutil.copytree(source, dest, dirs_exist_ok=True, ignore=ignore)
    if (source / "runtime").is_dir():
        portable_runtime(source / "runtime", dest / "runtime")
        assert (dest / "runtime/python.exe").is_file()


def common():
    COMMON.mkdir(parents=True, exist_ok=False)
    for folder in ("assets", "config", "ffmpeg"):
        shutil.copytree(
            ROOT / folder,
            COMMON / folder,
            ignore=shutil.ignore_patterns(
                "audio",
                "test_source",
                "jingque_first_line.wav",
                "*.log",
                "__pycache__",
                ".git",
            ),
        )
    for engine in ("rvc", "ddsp"):
        for collection in ("bundled", "user_models"):
            rel = Path("weights") / engine / collection
            for model in (ROOT / rel).glob("*/model.json"):
                if model.parent.name == "toyokawa_sakiko_ddsp":
                    continue
                copytree(model.parent, COMMON / rel / model.parent.name)
    for backend in LITE:
        copy_backend(backend, COMMON)
    fix_faiss(COMMON)
    (COMMON / "external_backends/rvc/.env").write_bytes(
        b"weight_root=models\nweight_uvr5_root=\nindex_root=models\nrmvpe_root=models\n"
        b"hubert_path=models/hubert_base.pt\nsave_uvr_path=../../workspace/outputs\nTEMP=../../workspace/temp/rvc\npretrained=\n"
    )
    print("Shared resources ready", flush=True)


def extra():
    for backend in EXTRA:
        copy_backend(backend, FULL)
    print("Recognition and alignment ready", flush=True)


def yue():
    path = FULL / "external_backends/yue2"
    stage_yue2(ROOT / "external_backends/yue2", path, portable_runtime)
    report = verify_yue2(path)
    (WORK / "yue").mkdir(exist_ok=True)
    (WORK / "yue/verification.json").write_text(
        json.dumps(report, indent=2), encoding="utf8"
    )


APP = WORK / "payload/OpenCoverStudio"
DEST = ROOT / "release/_private"


def relocate(source: Path, dest: Path):
    for path in (source, dest):
        path.resolve().relative_to((WORK / "payload").resolve())
    if source.is_symlink() or dest.exists():
        raise ValueError(str(dest))
    source.rename(dest)


def prepare(edition):
    full = edition == "full"
    if not full and not APP.exists():
        relocate(COMMON, APP)
    if not (APP / "external_backends/rvc").is_dir():
        raise RuntimeError("Run common and lite first")
    if full:
        for engine in (*EXTRA, "yue2"):
            rel = Path("external_backends") / engine
            if not (APP / rel).is_dir():
                relocate(FULL / rel, APP / rel)
        (APP / "LYRIC_EDITION").write_text("YuE2", encoding="utf8")
    else:
        if (APP / "LYRIC_EDITION").exists():
            raise RuntimeError("Cannot reuse a full build as lite")
        for file in (
            "OpenCoverStudio.exe",
            "OpenCoverStudioWorker.exe",
            "THIRD_PARTY_NOTICES.md",
            "RESOURCE_SOURCES.md",
            "LICENSE",
        ):
            shutil.copy2(ROOT / file, APP / file)
        shutil.copytree(
            ROOT / "_opencover_runtime", APP / "_opencover_runtime", dirs_exist_ok=True
        )
        (APP / "PRIVATE_EDITION").write_text("v0.3", encoding="utf8")
        (APP / "启动.cmd").write_text(
            '@echo off\ncd /d "%~dp0"\nset "OPENCOVER_ROOT=%CD%"\n'
            'set "TEMP=%CD%\\workspace\\temp"\nset "TMP=%TEMP%"\n'
            'if not exist "%TEMP%" mkdir "%TEMP%"\n'
            'set "PYTHONPATH="\nset "PYTHONHOME="\nstart "" "OpenCoverStudio.exe"\n',
            encoding="ascii",
        )
    for path in [
        *APP.glob("external_backends/*/backend.json"),
        *APP.glob("weights/*/*/*/model.json"),
    ]:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if path.name == "backend.json":
            for key in (
                "evidence",
                "smoke_test",
                "input",
                "output",
                "test_input",
                "preview_source_audio",
                "device",
            ):
                data.pop(key, None)
            if data.get("backend") == "vocalparse":
                data["runtime"] = "runtime/python.exe"
                data["detail"] = "已安装离线歌词识别组件，生成后请校对原词。"
        elif (
            str(data.get("source")).startswith("local:")
            or str(data.get("source"))[1:2] == ":"
        ):
            data["source"] = "Local user model"
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
    info = {
        "version": "0.3",
        "edition": edition,
        "backends": sorted(
            p.name for p in (APP / "external_backends").iterdir() if p.is_dir()
        ),
    }
    (APP / "PACKAGE_INFO.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    feature = (
        "改词翻唱：选原曲，校对原词，写下新词，选择音色。YuE2 会重唱全曲，伴奏会重新编配，导出时长自动对齐原曲。"
        if full
        else "本版包含原词翻唱、音色管理及训练。需要改词翻唱时，请使用完整版。"
    )
    (APP / "请先阅读.txt").write_text(
        f"OpenCover Studio v0.3 · {EDITION[edition]}\n\n"
        "1. 使用新版 7-Zip 完整解压到短路径，例如 D:\\OpenCoverStudio。两个版本请分开解压。\n"
        "2. 使用 Windows 64 位系统和支持 CUDA 13 的 NVIDIA 显卡驱动，双击“启动.cmd”。\n"
        "3. 原词翻唱：选一首本地歌曲，选音色，点击开始。完成后在任务记录中试听或打开文件夹。\n"
        f"4. {feature}\n\n"
        "成品保存在 workspace\\outputs。更新前请保留作品和自己导入的音色。\n"
        "仅限个人本地使用。请使用有权处理的音源和音色，遵守随附的第三方许可，不要公开分发模型。\n",
        encoding="utf-8-sig",
    )


def check(edition):
    if edition == "full":
        worker = APP / "_opencover_runtime/workers/yue2_runtime.py"
        if not worker.is_file():
            raise FileNotFoundError(worker)
    proof = WORK / "checks" / edition
    proof.mkdir(parents=True, exist_ok=True)
    env = clean_env(APP)
    env.update(QT_QPA_PLATFORM="offscreen", QT_LOGGING_RULES="qt.multimedia.*=false")
    env.pop("OPENCOVER_ROOT", None)
    folder = APP / "workspace"
    run(
        [APP / "OpenCoverStudio.exe", "--check-ui", folder / "ui"],
        APP,
        env,
        proof / "ui.log",
    )
    with wave.open(str(folder / "校验.wav"), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(b"\x00\x20" + bytes(31998))
    req = folder / "request.json"
    req.write_text(
        json.dumps(
            {
                "kind": "export",
                "root": str(APP),
                "input_path": str(folder / "校验.wav"),
                "options": {"output_format": "wav"},
            }
        ),
        encoding="utf8",
    )
    events = run(
        [APP / "OpenCoverStudioWorker.exe", req], APP, env, proof / "worker.log"
    )
    event = json.loads(events.strip().splitlines()[-1])
    if (
        event["type"] != "result"
        or Path(event["path"]).read_bytes() != (folder / "校验.wav").read_bytes()
    ):
        raise ValueError("WAV check failed")
    print(edition, "GUI and worker OK", flush=True)
    for backend in LITE if edition == "lite" else (*EXTRA, "yue2"):
        if backend == "rvc_training":
            continue  # uses RVC's interpreter
        python = APP / "external_backends" / backend / "runtime/python.exe"
        code = (
            "import torch,sys,pathlib; "
            "assert pathlib.Path(sys.prefix).resolve().is_relative_to(pathlib.Path.cwd()); "
            "print(sys.executable,torch.__version__,float(torch.ones(4,device='cuda').sum()))"
        )
        run([python, "-I", "-B", "-c", code], APP, env, proof / f"{backend}.log")
        print(backend, "CUDA OK", flush=True)
    if folder.resolve().parent != APP.resolve():
        raise ValueError("Unexpected workspace")
    folder.rename(proof / "workspace")


def archive(edition):
    return DEST / f"OpenCoverStudio_v0.3_{EDITION[edition]}.zip"


def sevenzip(*args):
    exe = os.environ.get("OPENCOVER_7Z", "7z")
    subprocess.run(
        [exe, *args, "-bd", "-mmt=8", "-sccUTF-8"], cwd=APP.parent, check=True
    )


def verify(edition):
    path = archive(edition)
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        files = [
            APP.name + "/" + name
            for name in (
                "OpenCoverStudio.exe",
                "启动.cmd",
                "请先阅读.txt",
                "OpenCoverStudioWorker.exe",
                "PRIVATE_EDITION",
                "PACKAGE_INFO.json",
                "assets/品牌图标.jpg",
            )
        ]
        if not names.issuperset(files) or len(names) != len(z.filelist):
            raise ValueError("Invalid entries " + str(set(files) - names))
        if any(
            not p.startswith(APP.name + "/")
            or p.startswith(APP.name + "/workspace/")
            or "/.git/" in p
            or p.endswith(("/pyvenv.cfg", "/direct_url.json"))
            for p in names
        ):
            raise ValueError("Unexpected development files")
        info = json.loads(z.read(APP.name + "/PACKAGE_INFO.json"))
        expected = set(LITE) | (set(EXTRA) | {"yue2"} if edition == "full" else set())
        if (
            set(info["backends"]) != expected
            or info["edition"] != edition
            or (APP.name + "/LYRIC_EDITION" in names) != (edition == "full")
        ):
            raise ValueError("Incorrect edition")
        for name in expected:
            if f"{APP.name}/external_backends/{name}/backend.json" not in names:
                raise ValueError(name)
        info.update(
            entries=len(names),
            bytes=path.stat().st_size,
            unpacked=sum(p.file_size for p in z.filelist),
        )
    sevenzip("t", str(path))
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    info["sha256"] = h.hexdigest()
    (WORK / f"{edition}.json").write_text(json.dumps(info, indent=2), encoding="utf8")
    print(path, info, flush=True)


def pack(edition):
    DEST.mkdir(parents=True, exist_ok=True)
    target = archive(edition)
    partial = WORK / target.name
    if target.exists() or partial.exists():
        raise FileExistsError(target)
    prepare(edition)
    check(edition)
    inputs = [APP.name]
    if edition == "full":
        # Add only the extra components and the three edition-specific files.
        shutil.copyfile(archive("lite"), partial)
        inputs = [f"{APP.name}/external_backends/{e}" for e in (*EXTRA, "yue2")]
        inputs.extend(
            f"{APP.name}/{f}"
            for f in ("PACKAGE_INFO.json", "LYRIC_EDITION", "请先阅读.txt")
        )
    sevenzip("a", "-tzip", "-mx=1", "-mcu=on", str(partial), *inputs)
    partial.rename(target)
    verify(edition)


def main():
    actions = {
        "common": common,
        "extra": extra,
        "yue": yue,
        "lite": lambda: pack("lite"),
        "full": lambda: pack("full"),
        "verify-lite": lambda: verify("lite"),
        "verify-full": lambda: verify("full"),
    }
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=actions)
    args = parser.parse_args()
    tmp = WORK / "tmp"
    tmp.mkdir(exist_ok=True, parents=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(tmp)
    actions[args.action]()


if __name__ == "__main__":
    main()
