from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from opencover.audio.cover_timing import fit_arrangement, vocal_span
from opencover.audio.processing import ffmpeg_path
from opencover.core.files import write_json
from opencover.pipelines.whole_cover import (
    ARTIFACTS,
    publish_artifacts,
    reuse_artifacts,
    verify_render,
)


def stem(path: Path, length: float, start: float, end: float, rate: int = 48000):
    t = np.arange(round(length * rate)) / rate
    x = 0.25 * np.sin(2 * np.pi * 390 * t) * ((t > start) & (t < end))
    sf.write(path, np.column_stack((x, x * 0.8)), rate, subtype="PCM_24")
    return path


@pytest.mark.parametrize(("start", "end", "length"), [(0.3, 3.72, 6), (1.25, 4.31, 4.9), (0.1, 3.3, 3.5)])
def test_fits_vocal_edges_without_losing_stereo_or_changing_pitch(tmp_path, start, end, length):
    ffmpeg = ffmpeg_path(Path(__file__).resolve().parents[1])
    if not ffmpeg:
        pytest.skip("no ffmpeg")
    original = stem(tmp_path / "original.wav", 5, 0.8, 4, 44100)
    rendered = stem(tmp_path / "render.wav", length, start, end)
    out = tmp_path / "final.wav"
    fit_arrangement(rendered, original, rendered, 5, out, ffmpeg)
    audio, rate = sf.read(out)
    assert rate == 48000 and audio.shape == (240000, 2)
    assert not np.allclose(audio[:, 0], audio[:, 1])
    assert np.allclose(vocal_span(out), vocal_span(original), atol=0.045)
    freq = np.argmax(abs(np.fft.rfft(audio[rate : rate * 3, 0]))) / 2
    assert abs(freq - 390) < 2


def test_extreme_timing_and_silence_cannot_be_exported(tmp_path):
    reference = stem(tmp_path / "original.wav", 5, 0.8, 4)
    for end in (0, 1):
        generated = stem(tmp_path / "bad.wav", 5, 0.2, end)
        with pytest.raises(RuntimeError, match="偏差过大|未检测"):
            fit_arrangement(generated, reference, generated, 5, tmp_path / "out.wav", Path("no-ffmpeg"))
        assert not (tmp_path / "out.wav").exists()


def test_full_generation_reuse_needs_all_artifacts_and_valid_receipt(tmp_path):
    src, cache, dest = tmp_path / "work", tmp_path / "cache", tmp_path / "dest"
    src.mkdir()
    stem(src / "audio.wav", 1, 0.15, 0.8)
    (src / "score.abc").write_text("K:C", encoding="utf8")
    receipt = {"truncated": {"abc": False, "semantic": False}, "seconds": 1}
    write_json(src / "run.json", receipt)
    publish_artifacts(src, cache, ARTIFACTS)
    assert reuse_artifacts(cache, dest, ARTIFACTS)
    assert verify_render(dest) == 1
    for name in ARTIFACTS:
        (cache / name).write_bytes(b"invalid")
        assert not reuse_artifacts(cache, dest, ARTIFACTS)
        publish_artifacts(src, cache, ARTIFACTS)
    receipt["truncated"]["semantic"] = True
    write_json(src / "run.json", receipt)
    publish_artifacts(src, cache, ARTIFACTS)
    assert not reuse_artifacts(cache, dest, ARTIFACTS)


def test_repeated_phrase_is_cut_between_rests():
    from opencover.pipelines.lyric_synthesis import choose_take

    sr=44100
    x = np.arange(round(sr*2.4))/sr
    phrase = .15*np.sin(2*np.pi*255*x) * ((x > .1) & (x<2.26))
    track = np.tile(phrase,4).reshape(-1,1)
    a,b = choose_take(track,sr,2.28)
    assert a > .5*sr and b < len(track) - .5*sr
    assert 2.15 < (b-a)/sr < 2.4
    assert np.max(np.abs(track[a:a+100]))==0
    assert np.max(np.abs(track[b-100:b]))==0


def test_worker_rejects_retired_segment_requests(tmp_path):
    from opencover.workers.yue2_runtime import Job

    req = tmp_path / "request.json"
    write_json(req, {"items": []})
    with pytest.raises(ValueError, match="整段"):
        Job.read(req)


@pytest.mark.parametrize("seconds", [4, 12, 29.75, 160])
def test_worker_includes_each_supplied_line_once_even_for_short_inputs(tmp_path, seconds):
    from opencover.workers.yue2_runtime import Job, generation_request

    lyrics = "窗边有光\n船上有风\n巷里有灯"
    job = Job(tmp_path, tmp_path / "src.wav", tmp_path, lyrics, seconds, tmp_path / "out.wav", None)
    params = generation_request(job, "K:C\n% Verse\nV:Vocal\nC2 D E F\n% Chorus\nV:Vocal\nA2 B c d\n")
    sung = [line for line in params["lyrics"].splitlines() if line and not line.startswith("[")]
    assert sung == lyrics.splitlines()
    assert params["semantic_sampling"]["max_tokens"] > seconds * 25
