"""Compare the streaming mixer with an independent full-buffer loudness measurement."""

from __future__ import annotations

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf

from opencover.audio import mixing
from opencover.audio.processing import AudioError, mix_tracks


def stem(path, data, rate):
    sf.write(path, data, rate, subtype="FLOAT")
    return path


@pytest.mark.parametrize("rate", [8000, 11025, 22050, 44100, 48000])
@pytest.mark.parametrize("channels,output_channels", [(1, 1), (1, 2), (2, 2)])
def test_loudness_includes_filter_history_and_zero_filled_tail(
    tmp_path, monkeypatch, rate, channels, output_channels
):
    monkeypatch.setattr(mixing, "BLOCK", 6007)
    random = np.random.default_rng(167)
    size = rate * 3 + rate // 16
    data = random.normal(0, 0.032, (size, channels)).astype("float32")
    # Exercise both loudness gates, a partially filled final window and a channel imbalance.
    data[:rate] *= 0.001
    data[rate : rate + rate // 2] = 0
    if channels == 2:
        data[:, 1] *= 0.17
    path = stem(tmp_path / "stem.wav", data, rate)
    padding = rate // 5
    with sf.SoundFile(path) as src:
        actual = mixing._loudness(src, len(data) + padding, output_channels)
    reference = np.pad(np.broadcast_to(data, (size, output_channels)), ((0, padding), (0, 0)))
    expected = pyln.Meter(rate).integrated_loudness(reference)
    assert actual == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize(
    "name,gains", [("均衡", (0.92, 0.82)), ("人声更突出", (1, 0.70)), ("伴奏更突出", (0.72, 1))]
)
@pytest.mark.parametrize("long_voice", [True, False])
def test_whole_song_limiter_and_independent_channels(tmp_path, monkeypatch, name, gains, long_voice):
    rate = 44100
    frames = rate * 4 + 2301
    size = frames if long_voice else frames - 8001
    other = frames if not long_voice else frames - 11001
    rng = np.random.default_rng(124)
    v = rng.normal(0, 0.08, (size, 1)).astype("float32")
    bed = rng.normal(0, 0.03, (other, 2)).astype("float32")
    v[size - 7] = 3.2
    bed[other - 12, 1] = -2.8
    voice_path = stem(tmp_path / "voice.wav", v, rate)
    bed_path = stem(tmp_path / "bed.wav", bed, rate)
    gains_used = {}
    output = tmp_path / "mixed.wav"
    monkeypatch.setattr(mixing, "BLOCK", 8209)
    mix_tracks(voice_path, bed_path, output, name, gain_report=gains_used)
    mixed, sr = sf.read(output, always_2d=True)
    assert sr == rate and mixed.shape == (frames, 2)
    v = np.pad(np.repeat(v, 2, axis=1), ((0, frames - size), (0, 0)))
    bed = np.pad(bed, ((0, frames - other), (0, 0)))
    meter = pyln.Meter(rate)
    v_gain = 10 ** ((-18 - meter.integrated_loudness(v)) / 20)
    b_gain = 10 ** ((-20 - meter.integrated_loudness(bed)) / 20)
    v *= v_gain
    bed *= b_gain
    full = v * gains[0] + bed * gains[1]
    limiter = 0.98 / float(np.abs(full).max())
    assert limiter < 1
    np.testing.assert_allclose(mixed, full * limiter, rtol=0, atol=2**-22)
    assert gains_used == pytest.approx(
        dict(vocal_gain=v_gain * gains[0] * limiter, accompaniment_gain=b_gain * gains[1] * limiter),
        rel=1e-6,
    )


@pytest.mark.parametrize("length", [511, 3200, 4096])
def test_silent_and_sub_window_stems_are_finite(tmp_path, length):
    track = stem(tmp_path / "short.wav", np.zeros(length), 8000)
    out = tmp_path / "result.wav"
    gains = {}
    mix_tracks(track, track, out, gain_report=gains)
    result, _ = sf.read(out)
    assert len(result) == length and not result.any()
    assert gains == {"vocal_gain": 0.92, "accompaniment_gain": 0.82}


def test_validate_before_publish_even_if_second_write_fails(tmp_path, monkeypatch):
    track = stem(tmp_path / "track.wav", np.ones(12000) * 0.2, 8000)
    old = tmp_path / "previous.wav"
    old.write_bytes(b"previous")
    monkeypatch.setattr(mixing, "BLOCK", 7000)
    original = sf.SoundFile.write

    def fail_after_one(self, data):
        if self.tell() > 0:
            raise OSError("full disk")
        original(self, data)

    monkeypatch.setattr(sf.SoundFile, "write", fail_after_one)
    with pytest.raises(OSError, match="full disk"):
        mix_tracks(track, track, old)
    assert old.read_bytes() == b"previous"
    assert not list(tmp_path.glob("*.part.wav"))


def test_invalid_mix_never_replaces_a_stem_or_existing_result(tmp_path):
    a = stem(tmp_path / "a.wav", np.ones(8090) * 0.1, 8000)
    b = stem(tmp_path / "b.wav", np.full(8090, np.nan), 8000)
    c = stem(tmp_path / "c.wav", np.ones(9000), 16000)
    previous = a.read_bytes()
    with pytest.raises(AudioError, match="覆盖"):
        mix_tracks(a, c, a)
    assert previous == a.read_bytes()
    out = tmp_path / "final.wav"
    with pytest.raises(AudioError, match="无效"):
        mix_tracks(a, b, out)
    with pytest.raises(AudioError, match="采样率"):
        mix_tracks(a, c, out)
    assert not out.exists()
