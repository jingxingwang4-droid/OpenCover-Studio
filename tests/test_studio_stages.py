"""End-to-end desktop dispatch, cache integrity and timed song structure."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from opencover.core.artifacts import is_current, publish, restore
from opencover.core.files import read_json
from opencover.core.job_manager import JobManager
from opencover.core.job_stream import MAX_PACKET, lines
from opencover.lyrics.processing import parse_lyrics
from opencover.paths import ffmpeg_path
from opencover.pipelines.whole_cover import line_onsets
from opencover.storage.database import Database
from opencover.workers.yue2_runtime import structure_lyrics


@pytest.fixture
def manager(tmp_path, qtbot):
    db = Database(tmp_path / "workspace/studio.db")
    studio = JobManager(db, tmp_path)
    yield studio
    studio.cancel_all()
    qtbot.waitUntil(lambda: not studio.running(), timeout=8000)
    studio.deleteLater()
    db.close()


def _example(name: str) -> dict:
    return dict(input_path=name, engine="rvc", model_id="voice")


def test_queue_order_cancel_pending_launch_error_crash_then_recovery(manager, monkeypatch, qtbot):
    starts, ends = [], []
    manager.finished.connect(lambda jid, ok: ends.append((jid, ok)))

    def command(request):
        name = read_json(request)["input_path"]
        starts.append(name)
        if name == "bad":
            raise FileNotFoundError("文件不存在")
        code = (
            "import sys,json; "
            "print(json.dumps(dict(type='progress',value=25,stage='mix'))); "
            "print(json.dumps(dict(type='result',path='成品.wav'),ensure_ascii=False),end=''); "
            f"sys.exit({3 if name == 'crash' else 0})"
        )
        return sys.executable, ["-X", "utf8", "-u", "-c", code]

    monkeypatch.setattr(manager, "_command", command)
    ids = [manager.submit_original(_example(k)) for k in ("first", "cancel", "bad", "crash", "last")]
    assert [manager.position(i) for i in ids] == [0, 1, 2, 3, 4]
    assert manager.database.get_job(ids[-1])["status"] == "pending"
    manager.cancel(ids[1])
    assert manager.position(ids[2]) == 1
    qtbot.waitUntil(lambda: not manager.running(), timeout=15000)
    assert starts == ["first", "bad", "crash", "last"]
    assert sorted(ends) == sorted(zip(ids, [True, False, False, False, True], strict=True))
    jobs = [manager.database.get_job(i) for i in ids]
    assert [j["status"] for j in jobs] == ["completed", "cancelled", "failed", "failed", "completed"]
    assert jobs[3]["output_path"] is None
    assert jobs[4]["output_path"] == "成品.wav"
    assert not manager.buffers and not manager._results and not manager._errors


def test_cancel_all_reaps_only_own_worker_and_never_drains_queue(manager, monkeypatch, qtbot):
    starts = []

    def command(req):
        starts.append(req)
        return sys.executable, ["-u", "-c", "import time; time.sleep(20)"]

    monkeypatch.setattr(manager, "_command", command)
    ids = [manager.submit_original(_example(str(i))) for i in range(3)]
    qtbot.waitUntil(lambda: manager.processes[ids[0]].processId() > 0)
    manager.cancel_all()
    qtbot.waitUntil(lambda: not manager.running(), timeout=8000)
    assert len(starts) == 1
    assert all(manager.database.get_job(key)["status"] == "cancelled" for key in ids)


def test_utf8_split_and_diagnostic_memory_limit():
    buf = {}
    data = "汉字".encode()
    assert lines(buf, "a", data[:2]) == []
    assert lines(buf, "a", data[2:] + b"\r\n") == ["汉字"]
    long = lines(buf, "b", b"." * (MAX_PACKET + 1))
    assert len(long) == 1 and len(buf["b"]) <= MAX_PACKET


def test_replaced_stem_with_same_size_same_length_never_commits_partial_cache(tmp_path):
    audio = np.sin(np.arange(48000) * 0.11) * 0.3
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    sf.write(a, audio, 48000)
    sf.write(b, -audio, 48000)
    cache = tmp_path / "cache"
    files = {"lead.wav": a, "bed.wav": b}
    publish(cache, files)
    assert is_current(cache, tuple(files))
    previous = a.read_bytes()
    a.write_bytes(b"protected")
    stamp = (cache / "bed.wav").stat()
    (cache / "bed.wav").write_bytes(previous)
    os.utime(cache / "bed.wav", ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert not is_current(cache, tuple(files))
    assert not restore(cache, files)
    assert a.read_bytes() == b"protected"
    assert not list(tmp_path.glob("*.part.wav"))


def test_lrc_anchor_keeps_pickups_and_always_preserves_the_text():
    score = (
        "K:D\nM:4/4\nQ:1/4=75\n% Verse\nV:Vocal\nD2 E\n"
        "% Interlude\nV:Vocal\nz8\n% Chorus\nV:Vocal\nC2 D E F G A B c d e f g a\n"
    )
    lab = "0\t8\tverse\n8\t12\tinterlude\n12\t20\tchorus\n"
    text = "灯光\n雨声\n月色\n花香"
    timed = "[00:00.20]灯光\n[00:04]雨声\n[00:10.38]月色\n[00:15]花香"
    onsets = line_onsets(parse_lyrics(timed), parse_lyrics(text), 20)
    structured = structure_lyrics(text, score, onsets, lab)
    assert "[Verse]\n灯光\n雨声" in structured
    assert "[Chorus]\n月色\n花香" in structured
    assert line_onsets(parse_lyrics(timed), parse_lyrics(text), 10) == ()
    fallback = structure_lyrics(text, score)
    assert structure_lyrics(text, score, onsets, "no timing") == fallback
    assert [s for s in fallback.splitlines() if s and not s.startswith("[")] == text.splitlines()


def test_export_from_original_master_without_loading_model(manager, qtbot, monkeypatch, tmp_path):
    ffmpeg = ffmpeg_path(Path(__file__).resolve().parents[1])
    if not ffmpeg:
        pytest.skip("FFmpeg is required for export format checks")
    monkeypatch.setenv("PATH", str(ffmpeg.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    original = {**_example("source"), "kind": "lyric", "id": "prior", "options": {}}
    manager.database.create_job(original)
    master = manager.jobs_dir / "prior/audition/04_final_mix.wav"
    master.parent.mkdir(parents=True)
    sf.write(master, 0.25 * np.sin(np.arange(44100) * 0.103), 44100, subtype="PCM_24")
    manager.database.update_job("prior", status="completed", output_path=str(tmp_path / "deleted.mp3"))
    tasks = [manager.submit_export("prior", fmt) for fmt in ("flac", "mp3", "wav")]
    qtbot.waitUntil(lambda: not manager.running(), timeout=30000)
    for task, codec in zip(tasks, ("FLAC", "MP3", "WAV"), strict=True):
        row = manager.database.get_job(task)
        assert row["status"] == "completed", row["error"]
        audio = sf.info(row["output_path"])
        assert audio.format == codec and abs(audio.duration - 1) < 0.05
        if codec == "WAV":
            assert Path(row["output_path"]).read_bytes() == master.read_bytes()
        receipt = read_json(manager.jobs_dir / task / "validation.json")
        assert Path(receipt["source"]) == master and receipt["workflow"] == "export"
    again = manager.submit_export(tasks[1], "flac")
    qtbot.waitUntil(lambda: not manager.running(), timeout=20000)
    assert Path(manager.database.get_job(again)["input_path"]) == master


def test_conversion_fingerprint_matches_source_and_frozen_builds(monkeypatch):
    import importlib.util
    import types

    from opencover.core.files import module_hash

    def key(source_text, filename, embedded):
        code = compile(source_text, filename, "exec")
        loader = types.SimpleNamespace(
            get_source=lambda name: None if embedded else source_text, get_code=lambda name: code
        )
        with monkeypatch.context() as patch:
            patch.setattr(
                importlib.util, "find_spec", lambda name: types.SimpleNamespace(loader=loader)
            )
            return module_hash("test_converter")

    text = "def gain(v):\n    return v * 0.82\n"
    assert key(text, "dev.py", False) == key("# preface\n" + text, "bundle.py", True)
    assert key(text, "dev.py", False) != key(text.replace("0.82", "0.92"), "bundle.py", True)


@pytest.mark.parametrize(
    "engine,relative",
    [
        ("rvc", "source/rvc/modules/vc/pipeline.py"),
        ("ddsp", "DDSP-SVC/main_reflow.py"),
    ],
)
def test_conversion_invalidation_depends_on_sound_inputs_not_display_name(tmp_path, engine, relative):
    from opencover.models.schema import VoiceModel
    from opencover.pipelines.conversion import conversion_identity

    model = VoiceModel(id="example", display_name="声音", engine=engine, model_files=["weights.pt"])
    weight = model.directory(tmp_path / "weights") / "weights.pt"
    script = tmp_path / "external_backends" / engine / relative
    cmd = tmp_path / "converter.exe"
    for path in [weight, script, cmd]:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"initial")

    def key():
        return conversion_identity(tmp_path, model, cmd)

    original = key()
    model.display_name = "显示名"
    model.description = "界面说明"
    assert key() == original
    script.write_bytes(b"changed")
    changed = key()
    assert changed != original
    weight.write_bytes(b"another")
    voice = key()
    assert voice != changed
    cmd.write_bytes(b"updated binary")
    assert key() != voice
