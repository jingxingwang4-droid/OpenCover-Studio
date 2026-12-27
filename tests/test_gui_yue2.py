"""All lyric submissions use the same whole-clip YuE2 workflow."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from opencover.adapters.base import BackendStatus
from opencover.config import Settings
from opencover.core.job_manager import JobManager
from opencover.models.registry import ModelRegistry
from opencover.models.schema import VoiceModel
from opencover.paths import AppPaths
from opencover.pipelines import lyric_cover
from opencover.storage.database import Database
from opencover.ui.main_window import ComponentPage, LyricPage, MainWindow

ORIGINAL = "[00:00.00]树上有云\n[00:03.00]山下有风"
PARTIAL = "树上有云\n桥边有船"
WHOLE = "窗边微亮\n桥边有船"
WORKFLOW = "YuE2 全曲重唱，重新编配伴奏。导出时长与原曲一致。"


def test_component_page_lists_yue2_only_with_lyrics(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCOVER_ROOT", str(tmp_path))
    paths = AppPaths.discover()
    paths.ensure()
    database = Database(paths.workspace / "test.db")
    jobs = JobManager(database, paths.root)
    page = ComponentPage(paths, jobs, database)
    qtbot.addWidget(page)
    names = [page.table.item(i, 0).text() for i in range(page.table.rowCount())]
    assert "YuE2" in names
    assert not any(name.startswith(("GAME", "DiffSinger", "YingMusic")) for name in names)
    paths.config.mkdir(exist_ok=True)
    resources = [
        {"backend": name, "name": name, "download_url": "https://example.invalid/model"}
        for name in ("game", "diffsinger", "yingmusic", "yue2", "rvc")
    ]
    (paths.config / "resource_manifest.yaml").write_text(
        json.dumps({"resources": resources}), encoding="utf-8"
    )
    assert [item["backend"] for item in page._resources()] == ["yue2", "rvc"]
    page.include_lyric_components = False
    page.refresh()
    assert "YuE2" not in [page.table.item(i, 0).text() for i in range(page.table.rowCount())]
    assert [item["backend"] for item in page._resources()] == ["rvc"]


@pytest.fixture
def lyric(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCOVER_ROOT", str(tmp_path))
    paths = AppPaths.discover()
    paths.ensure()
    pipeline = lyric_cover.LyricCoverPipeline(paths.root)
    missing = set()

    def status(name):
        return BackendStatus(name, name.upper(), True, name not in missing, "test", "未就绪")

    # Keep the production dependency rules and simulate only installed components.
    for name in ("uvr5", "yue2", "rvc", "ddsp"):
        monkeypatch.setattr(getattr(pipeline, name), "status", lambda key=name: status(key))
    monkeypatch.setattr(lyric_cover, "LyricCoverPipeline", lambda root: pipeline)
    page = LyricPage(ModelRegistry(paths.weights), paths, Settings())
    qtbot.addWidget(page)
    page.drop.path = tmp_path / "待翻唱.wav"
    return page, missing


@pytest.mark.parametrize("lyrics", [ORIGINAL, "树上有云，\n山下有风。", PARTIAL, WHOLE])
def test_native_route_always_sings_the_whole_track(lyric, lyrics):
    page, _ = lyric
    submitted = []
    page.start_requested.connect(submitted.append)
    assert page.generator_label.text() == "YuE2"
    assert page.voice.currentData() == "yue2_native"
    assert not hasattr(page, "strategy")
    assert "完整的新歌词" in page.new.placeholderText()
    assert page.workflow_note.text() == WORKFLOW
    page.original.setPlainText(ORIGINAL)
    page.new.setPlainText(lyrics)
    assert page.workflow_note.text() == WORKFLOW
    page.pitch.setCurrentIndex(page.pitch.findData(-2))
    page.output_format.setCurrentText("FLAC")
    page.start.click()
    payload = submitted[-1]
    assert payload["model_id"] == "yue2_native"
    assert payload["options"]["generator"] == "yue2"
    assert payload["options"]["original_lyrics"] == ORIGINAL
    assert payload["options"]["new_lyrics"] == lyrics
    assert payload["options"]["pitch"] == -2
    assert payload["options"]["output_format"] == "flac"
    assert "strategy" not in payload["options"]

    page.new.clear()
    assert page.voice.currentData() == "yue2_native"
    assert page.workflow_note.text() == WORKFLOW


@pytest.mark.parametrize("lyrics", [ORIGINAL, PARTIAL, WHOLE])
def test_native_rewrite_requires_uvr5_even_without_remixing(lyric, lyrics):
    page, missing = lyric
    missing.add("uvr5")
    page._refresh_generator_state()
    page.new.setPlainText(lyrics)
    page.apply_recognized_lyrics(ORIGINAL)
    assert not page.start.isEnabled()
    assert "UVR5" in page.note.text()
    assert "ALIGNMENT" not in page.note.text()
    page.balance.setCurrentText("人声更突出")
    assert not page.start.isEnabled()
    assert "UVR5" in page.note.text()
    assert "ALIGNMENT" not in page.note.text()
    missing.remove("uvr5")
    page.balance.setCurrentText("均衡")
    page._refresh_generator_state()
    assert page.start.isEnabled()
    missing.add("yue2")
    page._refresh_generator_state()
    assert not page.start.isEnabled()
    assert "YUE2" in page.note.text()


@pytest.mark.parametrize("engine", ["rvc", "ddsp"])
def test_voice_conversion_keeps_selected_voice_and_requires_uvr5(lyric, monkeypatch, engine):
    page, missing = lyric
    voices = [
        VoiceModel(id=name, display_name=name, engine=engine, model_files=["voice.pth"], recommended_pitch=3)
        for name in ("one", "two")
    ]
    monkeypatch.setattr(page.registry, "selectable", lambda selected: voices)
    monkeypatch.setattr(page.registry, "get", lambda voice_id: voices[1])
    submitted = []
    page.start_requested.connect(submitted.append)
    page.original.setPlainText(ORIGINAL)
    page.new.setPlainText(WHOLE)
    missing.add("uvr5")
    page.engine.setCurrentIndex(page.engine.findData(engine))
    assert not page.start.isEnabled()
    assert "UVR5" in page.note.text()
    page.voice.setCurrentIndex(1)
    missing.clear()
    page._refresh_generator_state()
    page.new.setPlainText(PARTIAL)
    page.start.click()
    assert submitted[-1]["model_id"] == "two"
    assert submitted[-1]["options"]["generator"] == "yue2"
    assert "strategy" not in submitted[-1]["options"]
    page.new.setPlainText(WHOLE)
    assert page.voice.currentData() == "two"
    page.start.click()
    assert submitted[-1]["engine"] == engine
    assert submitted[-1]["model_id"] == "two"
    assert submitted[-1]["options"]["generator"] == "yue2"
    assert submitted[-1]["options"]["pitch"] == 3
    page.engine.setCurrentIndex(page.engine.findData("native"))
    assert page.voice.currentData() == "yue2_native"


def test_native_rerun_uses_current_voice_without_mutating_history(lyric, monkeypatch):
    page, _ = lyric
    pipeline = lyric_cover.LyricCoverPipeline(page.paths.root)
    requests = []
    monkeypatch.setattr(pipeline, "preflight", lambda request: requests.append(request))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    for kind in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, lambda parent, title, message: pytest.fail(message))
    submitted = []
    window = SimpleNamespace(
        private_edition=False,
        paths=page.paths,
        jobs=SimpleNamespace(submit_lyric=lambda payload: submitted.append(payload) or "rerun"),
        navigate=lambda _: None,
    )
    history = {
        "input_path": str(page.drop.path),
        "engine": "native",
        "model_id": "diffsinger_native",
        "options": {"original_lyrics": ORIGINAL, "new_lyrics": PARTIAL, "generator": "diffsinger"},
    }
    MainWindow.start_lyric_job(window, history)
    assert requests[0].generator == "yue2"
    assert submitted[0]["model_id"] == "yue2_native"
    assert submitted[0]["options"]["generator"] == "yue2"
    assert history["model_id"] == "diffsinger_native"
    assert history["options"]["generator"] == "diffsinger"
