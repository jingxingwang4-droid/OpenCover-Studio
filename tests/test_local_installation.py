"""Local updates must keep the current installation usable on any failed step."""

import hashlib
import importlib.util
import zipfile
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from opencover.core import download_manager as downloads
from opencover.workers.resource_worker import cache_path

URL = "https://example.invalid/model.bin"
DATA = b"model bytes"
SHA = hashlib.sha256(DATA).hexdigest()


def response(body, *, code=200, length=None, span=None, disconnect=False):
    reply = requests.Response()
    reply.status_code = code
    reply.headers["Content-Length"] = str(len(body) if length is None else length)
    if span:
        reply.headers["Content-Range"] = span

    def iterate(chunk_size):
        yield body
        if disconnect:
            raise requests.ConnectionError("disconnected")

    reply.iter_content = iterate
    reply.close = Mock()
    return reply


def test_resume_after_disconnect(tmp_path, monkeypatch):
    get = Mock(
        side_effect=[
            response(DATA[:4], length=len(DATA), disconnect=True),
            response(DATA[4:], code=206, span="bytes 4-10/11"),
        ]
    )
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(downloads.time, "sleep", lambda *_: None)
    progress = []
    target = tmp_path / "测试.bin"
    result = downloads.download_file(
        URL,
        target,
        expected_size=11,
        expected_sha256=SHA,
        progress=lambda a, b: progress.append((a, b)),
    )
    assert result == target and target.read_bytes() == DATA
    assert progress == [(4, 11), (11, 11)]
    assert "Range" not in get.call_args_list[0].kwargs["headers"]
    assert get.call_args_list[1].kwargs["headers"]["Range"] == "bytes=4-"
    assert not (tmp_path / "测试.bin.part").exists()


@pytest.mark.parametrize("span", [None, "bytes 3-9/11", "bytes 4-11/11", "bytes 4-9/11"])
def test_invalid_resume_never_appends(tmp_path, monkeypatch, span):
    part = tmp_path / "voice.bin.part"
    part.write_bytes(DATA[:4])
    get = Mock(return_value=response(DATA[4:], code=206, span=span))
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(downloads.DownloadError, match="断点续传"):
        downloads.download_file(URL, tmp_path / "voice.bin")
    assert part.read_bytes() == DATA[:4]
    assert not (tmp_path / "voice.bin").exists()


@pytest.mark.parametrize("reject", [True, False])
def test_server_without_range_support_restarts_cleanly(tmp_path, monkeypatch, reject):
    part = tmp_path / "voice.bin.part"
    part.write_bytes(b"old")
    replies = [response(b"", code=416)] if reject else []
    get = Mock(side_effect=[*replies, response(DATA)])
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(downloads.time, "sleep", lambda *_: None)
    target = downloads.download_file(URL, tmp_path / "voice.bin", expected_sha256=SHA)
    assert target.read_bytes() == DATA
    assert not part.exists()
    if reject:
        assert "Range" not in get.call_args.kwargs["headers"]


def test_cancelled_download_resumes_from_verified_bytes(tmp_path, monkeypatch):
    done = Event()
    get = Mock(return_value=response(DATA))
    monkeypatch.setattr(requests, "get", get)
    target = tmp_path / "voice.bin"
    with pytest.raises(downloads.DownloadError, match="已取消"):
        downloads.download_file(URL, target, progress=lambda *_: done.set(), cancel=done)
    assert not target.exists()
    assert (tmp_path / "voice.bin.part").read_bytes() == DATA
    downloads.download_file(URL, target, expected_sha256=SHA, expected_size=len(DATA))
    get.assert_called_once()
    assert target.read_bytes() == DATA


def test_target_created_while_downloading_is_preserved(tmp_path, monkeypatch):
    monkeypatch.setattr(requests, "get", Mock(return_value=response(DATA)))
    target = tmp_path / "voice.bin"
    with pytest.raises(downloads.DownloadError, match="不会覆盖"):
        downloads.download_file(URL, target, progress=lambda *_: target.write_bytes(b"user"))
    assert target.read_bytes() == b"user"


def test_corrupt_final_entry_does_not_publish_earlier_files(tmp_path):
    archive = tmp_path / "resources.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr("settings", b"settings")
        z.writestr("voice", DATA)
    archive.write_bytes(archive.read_bytes().replace(DATA, DATA[::-1]))
    target = tmp_path / "model"
    with pytest.raises(zipfile.BadZipFile):
        downloads.safe_extract_zip(archive, target)
    assert not target.exists()
    assert not list(tmp_path.glob(".install-*"))


@pytest.mark.parametrize("name", ["../demo", "CON", "demo/unsafe", "name.ext"])
def test_download_cache_only_uses_plain_resource_ids(tmp_path, name):
    with pytest.raises(downloads.DownloadError):
        cache_path(tmp_path, {"resource_id": name, "download_url": URL})


@pytest.fixture
def installation(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "build_local_app", Path(__file__).resolve().parents[1] / "scripts" / "build_local_app.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path.resolve()
    dist = root / "workspace/local_app_build/test/dist"
    backup = root / "workspace/source_backups/previous"
    contents = [module.GUI, module.WORKER, module.RUNTIME + "/qt.dll"]
    for name in contents:
        for parent, version in (
            (root, b"old"),
            (dist if name == module.WORKER else dist / "OpenCoverStudio", b"new"),
        ):
            path = parent / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(version)
    return module, root, dist, backup, contents


@pytest.mark.parametrize("failure", [1, 2, 3, 4, 5, 6])
def test_interrupted_upgrade_restores_previous_version(installation, monkeypatch, failure):
    module, root, dist, backup, contents = installation
    move = module._move
    calls = 0

    def interrupt_once(src, dest, base):
        nonlocal calls
        calls += 1
        if calls == failure:
            raise PermissionError("locked")
        move(src, dest, base)

    monkeypatch.setattr(module, "_move", interrupt_once)
    with pytest.raises(PermissionError):
        module.install(root, dist, backup)
    for name in contents:
        assert (root / name).read_bytes() == b"old"
        folder = dist if name == module.WORKER else dist / "OpenCoverStudio"
        assert (folder / name).read_bytes() == b"new"


def test_successful_upgrade_keeps_previous_version(installation):
    module, root, dist, backup, contents = installation
    module.install(root, dist, backup)
    for name in contents:
        assert (root / name).read_bytes() == b"new"
        assert (backup / name).read_bytes() == b"old"
