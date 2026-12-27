"""User-visible studio behaviours with populated local data and native Qt media."""

import json

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QPushButton

from opencover.audio.cover_timing import _articulation_start, vocal_span
from opencover.config import Settings
from opencover.core.files import read_json
from opencover.core.hardware_detector import HardwareInfo
from opencover.models.schema import VoiceModel
from opencover.paths import AppPaths
from opencover.pipelines.requests import LyricCoverRequest, PreflightError
from opencover.storage.database import Database
from opencover.ui.lyrics_editor import EditorPair
from opencover.ui.main_window import MainWindow
from opencover.ui.playback import AudioPlayer
from opencover.ui.widgets import VoiceCard
from opencover.workers import preview_worker
from opencover.workers.yue2_runtime import Job, generation_request


def sound(path, duration=1.4, rate=44100, frequency=270.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(round(rate * duration)) / rate
    sf.write(path, 0.15 * np.sin(t * 2 * np.pi * frequency), rate)
    return path


def install_voice(root):
    m = VoiceModel(
        id="voice",
        display_name="示例音色",
        engine="rvc",
        model_files=["voice.pth"],
        preview="preview.wav",
        preview_source="uploaded",
        description="本地测试",
    )
    d = m.directory(root / "weights")
    d.mkdir(parents=True)
    (d / "voice.pth").write_bytes(b"not used for inference")
    (d / "model.json").write_text(m.model_dump_json(), encoding="utf8")
    sound(d / "preview.wav")
    return d


@pytest.fixture
def populated(tmp_path, qtbot):
    p = AppPaths(
        tmp_path,
        *[
            tmp_path / k
            for k in ("workspace", "weights", "assets", "config", "external_backends", "ffmpeg")
        ],
    )
    p.ensure()
    install_voice(tmp_path)
    db = Database(p.workspace / "records.db")
    source = sound(tmp_path / "原曲.wav")
    out = sound(tmp_path / "新版本.wav", frequency=460)
    db.create_job(
        dict(
            id="prior",
            kind="lyric",
            input_path=str(source),
            engine="native",
            model_id="yue2_native",
            options=dict(
                original_lyrics="窗边\n雨声",
                new_lyrics="窗边\n风声",
                performance_seed=651,
                generator="yue2",
            ),
        )
    )
    db.update_job("prior", status="completed", output_path=str(out), progress=100)
    w = MainWindow(
        p,
        Settings(minimize_to_tray=False),
        HardwareInfo("Windows", "cpu", 16, "Test", 8, "1", "12", None, "标准"),
        db,
    )
    qtbot.addWidget(w)
    w.show()
    for player in w.findChildren(AudioPlayer):
        player.output.setMuted(True)
    yield w
    for player in w.findChildren(AudioPlayer):
        player.set_source(None)
    w.close()
    db.close()


def test_existing_library_and_small_window(populated, qtbot):
    w = populated
    w.resize(900, 620)
    w.navigate("音色管理")
    page = w.pages["音色管理"]
    cards = page.findChildren(VoiceCard)
    assert len(cards) == 1 and not w.grab().isNull()
    assert "试听" in [b.text() for b in cards[0].findChildren(QPushButton)]
    cards[0].selected.emit("voice")
    orig = w.pages["原词翻唱"]
    assert w.stack.currentWidget() == orig
    assert orig.voice.currentData() == "voice" and orig.sample.name == "preview.wav"
    assert "示例" in orig.title.text()
    w.navigate("音色训练")
    count = w.pages["音色训练"].batch
    count.setValue(count.minimum())
    assert not count.steppers[0].isEnabled()
    count.steppers[1].click()
    assert count.value() == count.minimum() + 1 and count.steppers[0].isEnabled()


def test_preview_players_keep_position_across_source_and_converted(populated, qtbot):
    w = populated
    w.show_job("prior")
    page = w.pages["任务记录"]
    deck = page.player
    qtbot.waitUntil(lambda: bool(deck.position.peaks) and deck.player.duration() > 1000)
    deck.player.setPosition(580)
    for button, expected in [(page.original, "原曲.wav"), (page.output, "新版本.wav")]:
        button.click()
        qtbot.waitUntil(lambda: deck._resume is None and deck.player.duration() > 1000)
        assert deck.path.name == expected
        assert abs(deck.player.position() - 580) < 75 and not deck.playing()
    # Loading successive selections should discard old asynchronous waveforms.
    deck.position._update(deck.position.ticket - 1, (99,))
    assert deck.position.peaks != (99,)


def test_lyric_rerun_changes_performance_only_on_explicit_new_take(populated, monkeypatch):
    w = populated
    w.show_job("prior")
    page = w.pages["任务记录"]
    payloads = []
    page.rerun_requested.disconnect(w.rerun_job)
    page.rerun_requested.connect(payloads.append)
    before = w.database.get_job("prior")
    assert page.rerun.text() == "再唱一版"
    monkeypatch.setattr("opencover.ui.history.secrets.randbelow", lambda n: 650)
    page.rerun.click()
    assert payloads[0]["options"]["performance_seed"] == 652
    assert page._rerun_payload(before)["options"]["performance_seed"] == 651
    assert w.database.get_job("prior") == before
    assert payloads[0]["options"]["new_lyrics"] == "窗边\n风声"
    assert len(w.database.list_jobs()) == 1


def test_lrc_metadata_undo_and_matching_changed_lyric(qtbot):
    pair = EditorPair(QPushButton("识别"))
    qtbot.addWidget(pair)
    pair.show()
    pair.original.setPlainText("[ti:示例]\n[ar:演唱者]\n[00:01]春风吹过\n\n[00:03]船靠岸")
    pair.new.setPlainText("春风吹过\n船离岸")
    pair.update_comparison()
    assert pair.summary.text() == "共 2 行，已修改 1 行"
    pair.next_change()
    assert pair.original.textCursor().blockNumber() == 4
    assert pair.new.textCursor().blockNumber() == 1
    assert "离" in [x.cursor.selectedText() for x in pair.new.extraSelections()]
    pair.copy.click()
    assert pair.new.toPlainText() == pair.original.toPlainText()
    pair.new.undo()
    pair.update_comparison()
    assert pair.new.toPlainText() == "春风吹过\n船离岸"
    pair.new.replace_text("春风 吹过\n船靠岸")
    pair.update_comparison()
    assert not pair.new.changed
    pair.new.moveCursor(QTextCursor.MoveOperation.End)
    pair.new.insertPlainText("\n晚霞")
    pair.update_comparison()
    assert "相差的 1 行" in pair.summary.text()
    assert pair.jump.isHidden()


def test_recognition_preserves_an_edit_while_running(populated, qtbot):
    lyric = populated.pages["改词翻唱 Beta"]
    source = populated.paths.root / "原曲.wav"
    lyric.drop.set_path(source)
    lyric.begin_recognition("test", str(source))
    lyric.new.setPlainText("我刚刚写的新词")
    assert not lyric.finish_recognition("test", "新的识别结果")
    assert lyric.new.toPlainText() == "我刚刚写的新词"
    lyric.new.clear()
    lyric.begin_recognition("second", str(source))
    lyric.editors.update_comparison()
    qtbot.wait(160)
    assert lyric.finish_recognition("second", "自动识别")
    assert lyric.original.toPlainText() == lyric.new.toPlainText() == "自动识别"


@pytest.mark.parametrize("seed", [-1, 0, True, 1.4, 2**31, "1"])
def test_seed_range_is_checked_before_dispatch(seed):
    with pytest.raises(PreflightError, match="演唱版本"):
        LyricCoverRequest.from_payload(
            dict(input_path="local.wav", engine="native", options=dict(performance_seed=seed)), None
        )


def test_seed_and_lyric_spaces_reach_the_external_provider(tmp_path):
    song = sound(tmp_path / "local.wav")
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps(
            dict(
                backend_dir=str(tmp_path),
                input_path=str(song),
                work_dir=str(tmp_path),
                lyrics="春风 吹过 月台",
                duration=26,
                output_path=str(tmp_path / "out.wav"),
                seed=182,
            )
        ),
        encoding="utf8",
    )
    job = Job.read(request)
    params = generation_request(job, "")
    assert params["seed"] == 182 and "春风 吹过 月台" in params["lyrics"]


def test_early_sustained_instrument_needs_evidence_before_reanchoring(tmp_path):
    rate = 24000
    t = np.arange(42 * rate) / rate
    pad = 0.16 * np.sin(2 * np.pi * 370 * t) * ((t > 3) & (t < 38))
    mix = tmp_path / "stem.wav"
    sf.write(mix, pad, rate)
    raw, end = vocal_span(mix)
    assert raw == pytest.approx(3, abs=0.08)
    assert _articulation_start(mix, raw, end, 11.9) == raw  # Don't move a pure sustained note.
    transient = np.random.default_rng(11).standard_normal(len(t)) * 0.043 * ((t >= 12) & (t < 12.29))
    sf.write(mix, pad + transient, rate)
    assert _articulation_start(mix, raw, end, 11.9) == pytest.approx(12, abs=0.13)
    assert _articulation_start(mix, raw, end, 5) == raw  # no corroboration near the supplied timestamp


@pytest.mark.parametrize("rate,scale", [(44100, 1), (44100, 0.4), (48000, 0.7)])
def test_copied_preview_is_never_published(tmp_path, monkeypatch, rate, scale):
    folder = install_voice(tmp_path)
    previous = (folder / "preview.wav").read_bytes()
    old_manifest = read_json(folder / "model.json")
    source = sound(tmp_path / "assets/preview_sources/neutral_melody.wav")

    def copied(root, req, src, target, *args, **kwargs):
        t = np.arange(round(1.4 * rate)) / rate
        a = scale * 0.15 * np.sin(t * 2 * np.pi * 270)
        sf.write(target, np.column_stack([a, a]), rate, subtype="PCM_24")

    monkeypatch.setattr(preview_worker, "convert_voice", copied)
    monkeypatch.setattr(preview_worker, "emit", lambda *a, **kw: None)
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps(dict(root=str(tmp_path), model_id="voice", input_path=str(source))), encoding="utf8"
    )
    assert preview_worker.main(str(request)) != 0
    assert previous == (folder / "preview.wav").read_bytes()
    assert old_manifest == read_json(folder / "model.json")
