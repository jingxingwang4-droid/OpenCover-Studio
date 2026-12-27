from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from opencover.audio.processing import ffmpeg_path, mix_tracks
from opencover.core.files import file_hash, write_json
from opencover.models.schema import VoiceModel
from opencover.pipelines import lyric_cover
from opencover.pipelines.conversion import match_vocal_timeline, native_vocal
from opencover.pipelines.requests import LyricCoverRequest


def tone(frames, rate=44100):
    return 0.1 * np.sin(2 * np.pi * 440 * np.arange(frames) / rate)


@pytest.mark.parametrize("delta", [-882, 0, 264])
def test_match_tail_keeps_stereo_samples_at_their_original_positions(tmp_path, delta):
    frames = 88200
    source, track = tmp_path / "source.wav", tmp_path / "voice.wav"
    sf.write(source, tone(frames), 44100)
    signal = tone(frames + delta)
    sf.write(track, np.column_stack([signal, -signal]), 44100, subtype="PCM_24")
    before, _ = sf.read(track)
    match_vocal_timeline(track, source)
    after, rate = sf.read(track)
    assert (rate, after.shape, sf.info(track).subtype) == (44100, (frames, 2), "PCM_24")
    kept = min(len(before), frames)
    np.testing.assert_array_equal(after[:kept], before[:kept])
    assert not np.any(after[kept:])


@pytest.mark.parametrize("rate,frames", [(48000, 48000), (44100, 39689), (44100, 48511)])
def test_reject_large_drift_or_wrong_rate_without_rewriting(tmp_path, rate, frames):
    source, track = tmp_path / "source.wav", tmp_path / "voice.wav"
    sf.write(source, tone(44100), 44100)
    sf.write(track, tone(frames, rate), rate)
    before = track.read_bytes()
    with pytest.raises(RuntimeError, match="采样率|100ms"):
        match_vocal_timeline(track, source)
    assert track.read_bytes() == before


def test_final_line_can_end_at_last_sample_after_short_conversion_and_cache_hit(tmp_path, monkeypatch):
    source, bed = tmp_path / "total_vocals.wav", tmp_path / "other.wav"
    sf.write(source, tone(44100), 44100)
    sf.write(bed, tone(44100) * 0.1, 44100)
    voice = VoiceModel(id="test", display_name="Test", engine="ddsp", model_files=["test.pt"])
    weights = voice.directory(tmp_path / "weights")
    weights.mkdir(parents=True)
    (weights / "test.pt").write_bytes(b"fixture")
    pipeline = lyric_cover.LyricCoverPipeline(tmp_path)
    request = LyricCoverRequest(source, "ddsp", voice, "原", "新", generator="yue2")
    calls = []

    def fake_convert(source, target, *args, **kwargs):
        calls.append(source)
        sf.write(target, tone(44100 - 882), 44100)

    monkeypatch.setattr(pipeline.ddsp, "convert", fake_convert)
    monkeypatch.setattr(
        "opencover.pipelines.conversion.restore_detail",
        lambda voice, raw, src, dest, ffmpeg: dest.write_bytes(raw.read_bytes()),
    )
    for number in range(2):
        job = tmp_path / str(number)
        (job / "audition").mkdir(parents=True)
        converted = pipeline._convert(
            request, [], [], 1.0, job, lambda *args: None, reference_vocal=source
        )
        final = job / "audition/04_final_mix.wav"
        mix_tracks(converted, bed, final)
        assert all(sf.info(path).frames == 44100 for path in (converted, final))
        if number == 0:
            cached = next((tmp_path / "workspace/cache/voice_conversion").glob("*/converted.wav"))
            assert sf.info(cached).frames == 44100
            # Emulate a valid, checksummed cache from a converter with a short tail.
            sf.write(cached, tone(44100 - 135), 44100)
            write_json(cached.with_name("complete.json"), {"sha256": file_hash(cached)})
    assert len(calls) == 1


@pytest.mark.parametrize("rate,pitch", [(44100, -3), (48000, 4), (48000, -5)])
def test_native_pitch_preserves_source_rate_and_exact_frames(tmp_path, rate, pitch):
    ffmpeg = ffmpeg_path(Path(__file__).resolve().parents[1])
    if not ffmpeg:
        pytest.skip("FFmpeg unavailable")
    source = tmp_path / "input.wav"
    target = tmp_path / "audition/shifted.wav"
    frames = 2 * rate + 135
    sf.write(source, tone(frames, rate), rate)
    native_vocal(source, target, pitch, ffmpeg)
    output, output_rate = sf.read(target)
    assert (output_rate, len(output)) == (rate, frames)
    center = output[rate // 2 : rate // 2 + rate, 0]
    peak_hz = np.argmax(np.abs(np.fft.rfft(center)))
    assert peak_hz == pytest.approx(440 * 2 ** (pitch / 12), abs=2)
