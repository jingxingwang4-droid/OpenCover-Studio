from __future__ import annotations

import re
import shutil
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse

import yaml

from opencover.core.download_manager import (
    DownloadError,
    download_file,
    publish_file,
    safe_extract_zip,
)
from opencover.core.files import file_hash as sha256
from opencover.core.worker_protocol import emit
from opencover.workers.runner import WorkerJob, run_worker


def cache_path(root: Path, item: dict[str, object]) -> Path:
    url_name = Path(unquote(urlparse(str(item["download_url"])).path)).name
    suffix = "".join(Path(url_name).suffixes[-2:]) or ".download"
    identity = str(item["resource_id"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", identity) or not re.fullmatch(
        r"(?:\.[a-zA-Z0-9_-]+){1,2}", suffix
    ):
        raise DownloadError("资源名称或下载后缀不合法")
    filename = Path(identity + suffix)
    if filename.is_reserved():
        raise DownloadError("资源名称是系统保留名称")
    return root / "downloads" / filename


def install_resource(root: Path, item: dict[str, object], archive: Path) -> Path:
    relative = Path(str(item["install_directory"]))
    if relative.is_absolute() or ".." in relative.parts:
        raise DownloadError("资源清单安装路径越界")
    destination = (root / relative).resolve()
    if root != destination and root not in destination.parents:
        raise DownloadError("资源清单安装路径越界")
    if archive.suffix.lower() == ".zip":
        if destination.exists() and any(
            destination.iterdir() if destination.is_dir() else [destination]
        ):
            raise DownloadError("安装目录非空；为避免覆盖，请先备份后手动处理或使用检测功能")
        safe_extract_zip(archive, destination)
        return destination
    if not relative.suffix:
        raise DownloadError(
            "该资源还需要模型元数据或专用安装步骤；已完成下载，但拒绝把裸文件冒充可用组件"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if sha256(destination) == sha256(archive):
            return destination
        raise DownloadError("安装目标已存在且哈希不同，不会覆盖")
    with TemporaryDirectory(prefix=".install-", dir=destination.parent) as temp:
        staged = Path(temp) / destination.name
        shutil.copy2(archive, staged)
        return publish_file(staged, destination)


def execute(job: WorkerJob) -> Path:
    manifest = yaml.safe_load((job.root / "config/resource_manifest.yaml").read_text(encoding="utf-8"))
    resources = {item["resource_id"]: item for item in manifest["resources"]}
    item = resources.get(str(job.payload["model_id"]))
    if item is None:
        raise DownloadError("资源清单中找不到该资源")
    url = str(item.get("download_url") or "")
    if not url.startswith(("https://", "http://")):
        raise DownloadError("资源没有经核验的 HTTP/HTTPS 下载地址")
    target = cache_path(job.root, item)
    target.parent.mkdir(parents=True, exist_ok=True)
    expected_hash = str(item.get("sha256") or "").lower()
    expected_size = int(item.get("file_size") or 0) or None
    started = time.monotonic()
    previous = target.with_suffix(target.suffix + ".part")
    baseline = previous.stat().st_size if previous.is_file() else 0

    def progress(done: int, total: int | None) -> None:
        nonlocal baseline
        if done < baseline:
            baseline = 0
        elapsed = max(time.monotonic() - started, 0.1)
        speed = (done - baseline) / elapsed / 1024**2
        percent = min(90, int(done * 90 / total)) if total else 5
        remain = f" / {total / 1024**2:.1f} MiB" if total else ""
        job.report("download", percent, f"已下载 {done / 1024**2:.1f}{remain}，{speed:.1f} MiB/s")

    if target.is_file():
        if target.stat().st_size == 0 or (expected_size and target.stat().st_size != expected_size):
            raise DownloadError(f"下载缓存大小不符，已保留原文件：{target}")
        if expected_hash and sha256(target) != expected_hash:
            raise DownloadError(f"下载缓存 SHA256 不符，已保留原文件：{target}")
        job.send("status", message="已复用现有下载文件")
    else:
        job.send("status", message=f"正在下载：{item['name']}")
        download_file(
            url,
            target,
            expected_sha256=expected_hash or None,
            expected_size=expected_size,
            progress=progress,
        )
    job.send("progress", stage="verify", value=92)
    result = target
    if job.payload.get("options", {}).get("install", True):
        job.send("status", message="正在安装资源")
        result = install_resource(job.root, item, target)
    job.send("progress", stage="install", value=100)
    return result


def main(request_file: str) -> int:
    return run_worker(request_file, "resource", emit)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
