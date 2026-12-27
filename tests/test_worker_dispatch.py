"""Offline checks for source, bundled and historical per-worker task entry points."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QProcess

from opencover.core.files import file_hash, read_json, write_json
from opencover.core.job_manager import JobManager
from opencover.core.worker_protocol import WorkerEvent
from opencover.pipelines.validation import PreflightError
from opencover.storage.database import Database
from opencover.workers import preview_worker, runner

ROOT = Path(__file__).resolve().parents[1]


def cached_resource(root: Path) -> Path:
    cached = root / "downloads/demo.bin"
    cached.parent.mkdir()
    cached.write_bytes(b"offline bytes")
    item = {
        "resource_id": "demo",
        "name": "示例资源",
        "download_url": "https://example.invalid/demo.bin",
        "file_size": cached.stat().st_size,
        "sha256": file_hash(cached),
        "install_directory": "components/demo.bin",
    }
    write_json(root / "config/resource_manifest.yaml", {"resources": [item]})
    return cached


def test_real_source_process_and_packaged_entry_agree(qtbot, tmp_path, monkeypatch):
    root = tmp_path / "本地工程"
    root.mkdir()
    binary = cached_resource(root)
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    manager = JobManager(Database(root / "jobs.sqlite"), root)
    events = []
    manager.event.connect(lambda jid, event: events.append(event))
    with qtbot.waitSignal(manager.finished, timeout=30000) as done:
        job_id = manager.submit_resource("demo", install=False)
    assert done.args == [job_id, True]
    assert not manager.running() and not manager.processes and not manager.buffers
    saved = manager.database.get_job(job_id)
    assert saved["status"] == "completed" and saved["output_path"] == str(binary)
    job = root / "workspace/jobs" / job_id
    assert read_json(job / "request.json")["kind"] == "resource"
    assert "process_exit=0 success=True" in (job / "worker.log").read_text(encoding="utf-8")
    assert events[-1] == WorkerEvent(type="result", path=str(binary))
    # Run the script passed to PyInstaller without building or installing a new EXE.
    process = subprocess.run(
        [sys.executable, str(ROOT / "worker_entry.py"), str(job / "request.json")],
        cwd=root,
        capture_output=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert process.returncode == 0, process.stderr
    assert [WorkerEvent.parse_line(x) for x in process.stdout.decode("utf-8").splitlines()] == events


@pytest.mark.parametrize(
    "kind", ["original", "lyric", "lyric_recognition", "training", "preview", "resource"]
)
def test_all_handlers_have_one_exit_protocol(tmp_path, monkeypatch, kind):
    handler, _ = runner._handler(kind)
    assert callable(handler)
    request = tmp_path / "request.json"
    write_json(request, {"kind": kind, "root": str(tmp_path)})
    events = []

    def send(event_type, **data):
        events.append(WorkerEvent(type=event_type, **data))

    def fail(job):
        assert job.directory == tmp_path and job.root == tmp_path
        job.report("test", 50, "已读入")
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(sys.modules[handler.__module__], "execute", fail)
    assert runner.run_worker(str(request), send=send) == 1
    assert [e.type for e in events] == ["status", "progress", "error"]
    assert events[-1].code == "CUDA_OOM"


def test_native_lyric_worker_uses_pipeline_preflight_once_and_skips_registry(tmp_path, monkeypatch):
    from opencover.workers import lyric_cover_worker

    def fail_lookup(*args):
        pytest.fail("native job queried the voice registry")

    calls = []

    def run(self, request, job, report):
        assert request.voice is None and request.generator == "yue2"
        calls.append(request)
        raise PreflightError("歌词缺失")

    monkeypatch.setattr(runner.WorkerJob, "voice", fail_lookup)
    monkeypatch.setattr(lyric_cover_worker.LyricCoverPipeline, "preflight", fail_lookup)
    monkeypatch.setattr(lyric_cover_worker.LyricCoverPipeline, "run", run)
    request = tmp_path / "request.json"
    write_json(request, {"root": str(tmp_path), "engine": "native", "input_path": "歌曲.wav"})
    events = []
    monkeypatch.setattr(lyric_cover_worker, "emit", lambda t, **kw: events.append((t, kw)))
    assert lyric_cover_worker.main(str(request)) == 2
    assert len(calls) == 1
    assert events[-1] == ("error", {"code": "PREFLIGHT_FAILED", "message": "歌词缺失"})


@pytest.mark.parametrize(
    "payload,expected",
    [
        ([], "BAD_REQUEST"),
        ({"kind": "unknown"}, "BAD_KIND"),
        ({"kind": "resource"}, "BAD_REQUEST"),
    ],
)
def test_bad_worker_request_has_one_structured_error(tmp_path, payload, expected):
    request = tmp_path / "request.json"
    write_json(request, payload)
    events = []
    assert runner.run_worker(str(request), send=lambda t, **kw: events.append((t, kw["code"]))) == 2
    assert events == [("error", expected)]


def test_failed_submission_leaves_no_queued_job(qapp, tmp_path, monkeypatch):
    manager = JobManager(Database(tmp_path / "state.sqlite"), tmp_path)
    with pytest.raises(TypeError):
        manager.submit_original({"not_serializable": object()})
    assert not manager.database.list_jobs()
    assert not list(manager.jobs_dir.iterdir())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(FileNotFoundError, match="OpenCoverStudioWorker.exe"):
        manager.submit_resource("missing")
    (row,) = manager.database.list_jobs()
    assert row["status"] == "failed" and "无法启动" in row["error"]
    assert not manager.processes and not manager.database.has_active_jobs()


@pytest.mark.parametrize("state", ["running", "cancelled", "failed", "completed"])
def test_terminal_events_and_final_packet_without_newline(qapp, tmp_path, state):
    manager = JobManager(Database(tmp_path / "state.sqlite"), tmp_path)
    manager.database.create_job(
        dict(id="active", kind="original", input_path="a", engine="rvc", model_id="b")
    )
    manager.database.update_job("active", status=state)
    manager.processes["active"] = QProcess(manager)
    manager.buffers["active"] = b""
    events = []
    manager.event.connect(lambda jid, event: events.append(event))
    packet = json.dumps({"type": "result", "path": "任务.wav"}, ensure_ascii=False).encode()
    manager._consume("active", "stdout", b'{"type":"result"}\n' + packet)
    detail = "中文诊断".encode()
    manager._consume("active", "stderr", detail[:1])
    manager._consume("active", "stderr", detail[1:])
    manager._done("active", 0)
    row = manager.database.get_job("active")
    if state == "running":
        assert row["status"] == "completed" and row["output_path"] == "任务.wav"
        assert [evt.type for evt in events] == ["result"]
    else:
        assert row["status"] == state and row["output_path"] is None
        assert not events
    assert "中文诊断" in (manager.jobs_dir / "active/worker.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("existing", [True, False])
def test_preview_commit_rolls_back_on_metadata_error(tmp_path, monkeypatch, existing):
    model = tmp_path / "voice"
    model.mkdir()
    metadata = model / "model.json"
    write_json(metadata, {"preview_source": "uploaded"})
    preview = model / "preview.wav"
    if existing:
        preview.write_bytes(b"previous")
    generated = tmp_path / "candidate.wav"
    generated.write_bytes(b"new")

    def fail(*args):
        raise OSError("metadata write failed")

    monkeypatch.setattr(preview_worker, "write_json", fail)
    with pytest.raises(OSError, match="metadata"):
        preview_worker._publish_preview(generated, model, "source.wav")
    assert read_json(metadata) == {"preview_source": "uploaded"}
    assert preview.exists() == existing
    if existing:
        assert preview.read_bytes() == b"previous"
    assert not list(tmp_path.glob("*.previous.wav"))


def test_corrupt_cache_is_preserved_but_never_installed(tmp_path):
    binary = cached_resource(tmp_path)
    binary.write_bytes(b"bad")
    request = tmp_path / "request.json"
    write_json(request, {"kind": "resource", "root": str(tmp_path), "model_id": "demo"})
    errors = []
    assert runner.run_worker(str(request), send=lambda t, **kw: errors.append((t, kw))) == 1
    assert errors[-1][1]["code"] == "RESOURCE_ERROR"
    assert binary.read_bytes() == b"bad" and not (tmp_path / "components").exists()


def test_worker_crash_after_result_does_not_publish_success(qapp, tmp_path):
    manager = JobManager(Database(tmp_path / "state.sqlite"), tmp_path)
    manager.database.create_job(
        dict(id="job", kind="lyric_recognition", input_path="a", engine="vocalparse", model_id="vocalparse")
    )
    manager.processes["job"] = QProcess(manager)
    seen = []
    manager.event.connect(lambda jid, event: seen.append(event))
    manager._consume("job", "stdout", b'{"type":"result","path":"out.txt"}\n')
    manager._done("job", 3)
    assert not seen
    row = manager.database.get_job("job")
    assert row["status"] == "failed" and row["output_path"] is None
    assert not manager._results


def test_preflight_failure_from_real_source_worker_preserves_diagnostic(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    manager = JobManager(Database(tmp_path / "state.sqlite"), tmp_path)
    events = []
    manager.event.connect(lambda jid, event: events.append(event))
    with qtbot.waitSignal(manager.finished, timeout=30000) as done:
        job_id = manager.submit_lyric_recognition(str(tmp_path / "不存在.wav"))
    assert done.args == [job_id, False]
    row = manager.database.get_job(job_id)
    assert row["status"] == "failed" and "输入音频不存在" in row["error"]
    assert events[-1].code == "PREFLIGHT_FAILED"
    assert not manager.running() and not manager.database.has_active_jobs()


def test_legacy_app_switch_uses_common_dispatcher(tmp_path, monkeypatch):
    import runpy

    entry = runpy.run_path(str(Path(__file__).resolve().parents[1] / "app.py"))
    request = str(tmp_path / "请求.json")
    monkeypatch.setattr(sys, "argv", ["app.py", "--worker", request])
    seen = []
    monkeypatch.setattr(runner, "run_worker", lambda path: seen.append(path) or 2)
    assert entry["dispatch"]() == 2
    assert seen == [request]
