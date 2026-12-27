"""Resumable local resource downloads and staged archive installation."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import Event
from typing import Callable

import requests


class DownloadError(RuntimeError):
    pass


CHUNK = 1 << 20
RESERVE = 512 * CHUNK


def safe_extract_zip(
    archive: Path,
    destination: Path,
    *,
    max_total: int = 20 * 1024**3,
    max_ratio: int = 200,
    max_entries: int = 100_000,
) -> None:
    """Preflight the entire ZIP, then publish only the CRC-verified tree."""
    destination = destination.resolve()
    with zipfile.ZipFile(archive) as handle:
        entries = handle.infolist()
        if len(entries) > max_entries:
            raise DownloadError("压缩包文件数量超过限制")
        total = sum(item.file_size for item in entries)
        if total > max_total:
            raise DownloadError("压缩包解压后体积超过限制")
        seen = set()
        for item in entries:
            if (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise DownloadError("压缩包包含符号链接，已拒绝解压")
            parts = PurePosixPath(item.filename.replace("\\", "/")).parts
            if (
                not parts
                or item.filename.startswith(("/", "\\"))
                or any(
                    part == ".."
                    or ":" in part
                    or part.rstrip(" .") != part
                    or PureWindowsPath(part).is_reserved()
                    for part in parts
                )
            ):
                raise DownloadError("压缩包包含路径穿越或无效文件名")
            key = tuple(part.casefold() for part in parts)
            if key in seen:
                raise DownloadError("压缩包包含重复的目标名称")
            seen.add(key)
            if item.file_size > max(1, item.compress_size) * max_ratio:
                raise DownloadError("压缩比异常，疑似压缩炸弹")
            target = (destination / Path(*parts)).resolve()
            if destination not in target.parents:
                raise DownloadError("解压目标越界")
        if not any(not z.is_dir() for z in entries):
            raise DownloadError("压缩包不包含文件")
        destination.parent.mkdir(exist_ok=True, parents=True)
        if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
            raise DownloadError("安装目录非空，已保留原文件")
        if shutil.disk_usage(destination.parent).free < total + RESERVE:
            raise DownloadError("磁盘空间不足，解压后至少需要保留 512 MiB")
        with TemporaryDirectory(prefix=".install-", dir=destination.parent) as temp:
            unpacked = Path(temp) / "package"
            handle.extractall(unpacked)
            # Windows rename requires an absent destination. rmdir refuses
            # non-empty directories if new files appeared while extracting.
            existed = destination.exists()
            if existed:
                destination.rmdir()
            try:
                unpacked.rename(destination)
            except OSError:
                if existed:
                    destination.mkdir(exist_ok=True)
                raise


def _check_cancel(cancel: Event | None):
    if cancel and cancel.is_set():
        raise DownloadError("下载已取消")


def _total(response: requests.Response, offset: int) -> int | None:
    """Validate a range before opening the partial file in append mode."""
    length = response.headers.get("content-length")
    if length is not None and not str(length).isdecimal():
        raise DownloadError("服务器返回的文件长度无效")
    if response.headers.get("content-encoding", "identity").lower() not in ("", "identity"):
        raise DownloadError("服务器未按请求返回原始资源数据")
    if response.status_code == 200:
        return int(length) if length is not None else None
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""), re.I)
    if not match:
        raise DownloadError("断点续传响应缺少有效的内容范围")
    start, end, total = map(int, match.groups())
    if (
        start != offset
        or not start <= end < total
        or (length is not None and int(length) != end - start + 1)
    ):
        raise DownloadError("断点续传响应位置不匹配，已保留此前下载的数据")
    return total


def publish_file(partial: Path, target: Path):
    """Publish without clobbering a file created by another process."""
    try:
        if os.name == "nt":
            partial.rename(target)
        else:
            os.link(partial, target)
            partial.unlink()
    except FileExistsError as exc:
        raise DownloadError("不会覆盖已存在文件") from exc
    return target


def download_file(
    url: str,
    target: Path,
    *,
    expected_sha256: str | None = None,
    progress: Callable[[int, int | None], None] | None = None,
    cancel: Event | None = None,
    expected_size: int | None = None,
    retries: int = 2,
) -> Path:
    if not url.lower().startswith(("https://", "http://")):
        raise DownloadError("只允许 HTTP/HTTPS 下载")
    _check_cancel(cancel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise DownloadError("不会覆盖已存在文件")
    partial = target.with_suffix(target.suffix + ".part")
    if partial.is_symlink() or (partial.exists() and not partial.is_file()):
        raise DownloadError("下载临时文件路径无效")
    downloaded = partial.stat().st_size if partial.exists() else 0
    if expected_size and downloaded > expected_size:
        raise DownloadError("此前下载的数据超过目标大小，请检查临时文件")
    digest = hashlib.sha256()
    if downloaded:
        with partial.open("rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                _check_cancel(cancel)
                digest.update(chunk)
        if (
            expected_sha256
            and digest.hexdigest() == expected_sha256.lower()
            and (not expected_size or expected_size == downloaded)
        ):
            return publish_file(partial, target)
        if expected_size and downloaded == expected_size:
            # A complete but unverified part gets a new full response.
            downloaded = 0
    if expected_size and shutil.disk_usage(target.parent).free < expected_size - downloaded + RESERVE:
        raise DownloadError("磁盘空间不足，安装前至少保留 512 MiB 余量")
    restart = False
    for attempt in range(retries + 1):
        _check_cancel(cancel)
        headers = {"User-Agent": "OpenCoverStudio/0.2", "Accept-Encoding": "identity"}
        if downloaded:
            headers["Range"] = f"bytes={downloaded}-"
        try:
            with requests.get(
                url, headers=headers, stream=True, timeout=(15, 60), allow_redirects=True
            ) as response:
                code = response.status_code
                if code == 416 and downloaded and not restart:
                    restart = True
                    downloaded = 0
                    raise requests.HTTPError("服务器无法续传，重新请求完整文件")
                if code in (408, 429) or code >= 500:
                    raise requests.HTTPError(f"HTTP {code}")
                if code not in {200, 206}:
                    raise DownloadError(f"HTTP {code}")
                if "text/html" in response.headers.get("content-type", "").lower():
                    raise DownloadError("服务器返回了网页而不是资源文件")
                if code == 200:
                    downloaded = 0
                total = _total(response, downloaded)
                if expected_size and total is not None and total != expected_size:
                    raise DownloadError(
                        f"服务器文件大小与清单不符，应为 {expected_size} 字节，实际为 {total} 字节"
                    )
                total = total if total is not None else expected_size
                if not downloaded:
                    digest = hashlib.sha256()
                with partial.open("ab" if downloaded else "wb") as handle:
                    for block in response.iter_content(CHUNK):
                        _check_cancel(cancel)
                        if not block:
                            continue
                        if total is not None and downloaded + len(block) > total:
                            raise DownloadError("服务器发送的数据超过目标大小")
                        handle.write(block)
                        digest.update(block)
                        downloaded += len(block)
                        if progress:
                            progress(downloaded, total)
            _check_cancel(cancel)
            if not downloaded or (total is not None and downloaded != total):
                raise requests.ConnectionError("文件没有下载完整")
            if expected_sha256 and digest.hexdigest() != expected_sha256.lower():
                partial.unlink(missing_ok=True)
                raise DownloadError("SHA256 校验失败")
            return publish_file(partial, target)
        except requests.RequestException as exc:
            if attempt >= retries:
                raise DownloadError(str(exc)) from exc
            delay = min(2**attempt, 4)
            if cancel:
                cancel.wait(delay)
            else:
                time.sleep(delay)
    raise DownloadError("下载重试次数无效")
