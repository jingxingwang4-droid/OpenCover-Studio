"""Exercise the desktop pipelines' shared stages without loading a model."""

from itertools import permutations
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
import soundfile as sf

from opencover.adapters.base import BackendStatus
from opencover.core import files
from opencover.pipelines import separation
from opencover.pipelines.lyric_plan import EditPlan, lyric_issues
from opencover.pipelines.requests import LyricCoverRequest, changed_line_count, lyric_options
from opencover.pipelines.validation import PreflightError

RATE = 44100
LINES = "[00:00][end:00:00.50]窗边有光\n[00:00.50][end:00:01]船上有风"
PARTIAL = "窗边有光\n巷里有灯"
WHOLE = "桥头有雨\n巷里有灯"


@pytest.fixture
def split(tmp_path, monkeypatch):
    source = tmp_path / "原曲.wav"
    sf.write(source, np.random.default_rng(8).uniform(-0.2, 0.2, RATE), RATE)
    model = tmp_path / "fixture.onnx"
    model.write_bytes(b"fixture")

    def fake_uvr(normalized, folder):
        samples, rate = sf.read(normalized)
        folder.mkdir(parents=True)
        # A realistic truncated analysis stem and a fake bed that is actually the lead.
        sf.write(folder / "vocals.wav", samples[:-450], rate)
        sf.write(folder / "total_vocals.wav", samples, rate)
        sf.write(folder / "other.wav", samples * 0.25, rate)

    uvr = Mock(model_paths=(model,), pipeline_id="fixture")
    uvr.status.return_value = BackendStatus("uvr5", "UVR5", True, True, "test", "")
    uvr.separate.side_effect = fake_uvr
    normalize = Mock(side_effect=lambda src, dst, ffmpeg: files.atomic_copy(src, dst))
    monkeypatch.setattr(separation, "normalize_input", normalize)

    def run(purpose, job=None, msst=None):
        return separation.separate(
            source,
            tmp_path / (job or purpose),
            tmp_path / "cache",
            tmp_path / "ffmpeg",
            uvr,
            lambda *args: None,
            purpose=purpose,
            msst=msst,
        )

    return run, uvr, normalize


@pytest.mark.parametrize("order", list(permutations(("original", "recognize", "lyric"))))
def test_one_separation_in_any_order_and_guard_is_job_local(split, tmp_path, order):
    run, uvr, normalize = split
    tracks = {purpose: run(purpose) for purpose in order}
    raw = tracks["original"]
    assert len({item.directory for item in tracks.values()}) == 1
    assert sf.info(raw.vocals).frames == RATE - 450
    assert sf.info(raw.mix).frames == sf.info(raw.total).frames == sf.info(raw.bed).frames == RATE
    assert raw.bed == tracks["recognize"].bed
    assert np.max(np.abs(sf.read(raw.bed)[0])) > 0.04
    raw_hash = files.file_hash(raw.bed)
    for job, item in (("lyric", tracks["lyric"]), ("repeat", run("lyric", "repeat"))):
        assert item.bed.is_relative_to(tmp_path / job)
        assert files.read_json(item.bed.with_name("guard.json"))["muted"] is True
        assert not np.any(sf.read(item.bed)[0])
    assert files.file_hash(raw.bed) == raw_hash
    assert not (raw.directory / "guard.json").exists()
    uvr.separate.assert_called_once()
    normalize.assert_called_once()


@pytest.mark.parametrize("purpose", ["lyric", "recognize"])
def test_uvr_unavailable_never_uses_msst_or_an_old_cache(split, purpose):
    run, uvr, normalize = split
    run("original")
    uvr.status.return_value = BackendStatus("uvr5", "UVR5", False, False, "", "缺少分离模型")
    fallback = Mock()
    with pytest.raises(RuntimeError, match="UVR5.*缺少分离模型"):
        run(purpose, msst=fallback)
    assert not fallback.mock_calls
    uvr.separate.assert_called_once()
    normalize.assert_called_once()


@pytest.mark.parametrize("track", ["bed", "total", "mix"])
def test_lyric_rejects_one_missing_frame_in_mix_stems_and_repairs_the_cache(split, track):
    run, uvr, _ = split
    raw = run("original")
    raw.verify(lyric=True)
    path = getattr(raw, track)
    samples, rate = sf.read(path)
    sf.write(path, samples[:-1], rate)
    with pytest.raises(RuntimeError, match="长度不一致"):
        raw.verify(lyric=True)
    repaired = run("lyric")
    repaired.verify(lyric=True)
    assert sf.info(path).frames == RATE
    assert uvr.separate.call_count == 2


def test_cache_key_includes_separator_weights(split):
    run, uvr, _ = split
    before = run("original")
    uvr.model_paths[0].write_bytes(b"new model content")
    after = run("recognize")
    assert before.directory != after.directory
    assert uvr.separate.call_count == 2


@pytest.mark.parametrize(
    "timed,reason",
    [
        ("[00:00]窗边有光\n[00:01]船上有风", "超出"),
        ("[00:00]窗边有光\n[00:00.50][end:00:00.50]船上有风", "时间戳"),
        ("[00:00][end:00:00.70]窗边有光\n[00:00.50]船上有风", "重叠"),
        ("[00:00]窗边有光船上有风", "行数"),
    ],
)
def test_alignment_rejects_invalid_or_lost_line_boundaries(tmp_path, timed, reason):
    request = LyricCoverRequest(tmp_path / "mix.wav", "native", None, LINES, PARTIAL)
    with pytest.raises(ValueError, match=reason):
        EditPlan.build(request, timed, tmp_path / "vocals.wav", 1)


def test_validation_reports_mixed_timestamps_and_unknown_strategy(tmp_path):
    request = LyricCoverRequest(
        tmp_path / "mix.wav", "native", None, LINES, "[00:00]窗边有光\n巷里有灯", strategy="未定义"
    )
    issues = lyric_issues(request)
    assert any("新歌词" in issue and "时间戳" in issue for issue in issues)
    assert any("适配策略" in issue for issue in issues)


@pytest.mark.parametrize(
    "options,reason",
    [
        ([], "选项"),
        ({"pitch": True}, "整数"),
        ({"pitch": 1.5}, "整数"),
        ({"pitch": "1.5"}, "整数"),
        ({"generator": "unknown"}, "YuE2"),
        ({"midi_path": "manual.mid"}, "自动生成"),
    ],
)
def test_malformed_options_are_rejected_during_request_parsing(options, reason):
    with pytest.raises(PreflightError, match=reason):
        LyricCoverRequest.from_payload(
            {"input_path": "mix.wav", "engine": "native", "options": options}, None
        )


@pytest.mark.parametrize(
    "target,changed",
    [(LINES, 0), ("窗边，有光！\n船上有风", 0), (PARTIAL, 1), (WHOLE, 2)],
)
def test_replay_always_resings_full_input_and_counts_text_edits(tmp_path, monkeypatch, target, changed):
    from opencover.pipelines import lyric_cover

    options = {"generator": "diffsinger", "original_lyrics": LINES, "new_lyrics": target, "pitch": "-2"}
    payload = {"input_path": "mix.wav", "engine": "native", "options": options}
    assert lyric_options(payload) == {**options, "generator": "yue2"}
    request = LyricCoverRequest.from_payload(payload, None)
    assert request.generator == "yue2" and request.pitch == -2
    assert payload["options"]["generator"] == "diffsinger"
    assert changed_line_count(LINES, target) == changed
    pipeline = lyric_cover.LyricCoverPipeline(tmp_path)
    monkeypatch.setattr(pipeline, "preflight", lambda req: [])
    calls = []

    def capture(owner, req, job, ffmpeg, report):
        calls.append((owner, req.original_lyrics, req.new_lyrics))
        return job / "recording.wav"

    monkeypatch.setattr(lyric_cover, "render_whole_cover", capture)
    pipeline.run(request, tmp_path)
    assert calls == [(pipeline, LINES, target)]
    assert pipeline.required_adapters("native") == (pipeline.yue2, pipeline.uvr5)


@pytest.mark.parametrize("target", ["", "桥头有雨"])
def test_incomplete_lyrics_are_rejected_before_render(tmp_path, target):
    request = LyricCoverRequest(tmp_path / "mix.wav", "native", None, LINES, target)
    assert any("行数" in problem for problem in lyric_issues(request))


def test_interrupted_copy_keeps_prior_audio_and_removes_partial(tmp_path, monkeypatch):
    target = tmp_path / "cached.wav"
    target.write_bytes(b"valid")

    def interrupt(source, partial):
        partial.write_bytes(b"incomplete")
        assert target.read_bytes() == b"valid"
        raise OSError("disk full")

    monkeypatch.setattr(files.shutil, "copy2", interrupt)
    with pytest.raises(OSError, match="disk full"):
        files.atomic_copy(tmp_path / "new.wav", target)
    assert target.read_bytes() == b"valid"
    assert list(tmp_path.iterdir()) == [target]


def test_failed_json_replace_preserves_prior_marker_and_removes_partial(tmp_path, monkeypatch):
    target = tmp_path / "complete.json"
    files.write_json(target, {"status": "旧"})

    def deny(partial, destination):
        assert destination == target and files.read_json(partial) == {"status": "新"}
        raise PermissionError("busy")

    monkeypatch.setattr(Path, "replace", deny)
    with pytest.raises(PermissionError, match="busy"):
        files.write_json(target, {"status": "新"})
    assert files.read_json(target) == {"status": "旧"}
    assert list(tmp_path.iterdir()) == [target]


def test_full_song_allows_english_interjections_without_changing_the_words(tmp_path):
    original = "[00:10]风吹过窗边\n[00:12]Oh 等一等\n[00:16]Oh"
    target = "风吹过桥边\nOh 等一等\nOh"
    req = LyricCoverRequest(tmp_path / "mix.wav", "native", None, original, target)
    assert lyric_issues(req) == []
    assert req.new_lyrics == target
    assert changed_line_count(original, target) == 1


@pytest.mark.parametrize("bad", ["...", "！！！", "123", "三2一"])
def test_empty_or_unsupported_sung_lines_fail_preflight(tmp_path, bad):
    req = LyricCoverRequest(tmp_path / "mix.wav", "native", None, LINES, f"灯火\n{bad}")
    assert any("新歌词第2行" in s for s in lyric_issues(req))


def test_full_song_keeps_rare_ideographs_without_rewriting_user_text(tmp_path):
    req = LyricCoverRequest(tmp_path / "mix.wav", "native", None, "云\n雨", "龘\n𠮷")
    assert lyric_issues(req) == []
    assert req.new_lyrics == "龘\n𠮷"
    assert changed_line_count(req.original_lyrics, req.new_lyrics) == 2
