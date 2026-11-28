from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf

from backline import mixer


def write_tone(path, value: float, seconds: float = 1.0, rate: int = 44100) -> None:
    frames = int(seconds * rate)
    data = np.full((frames, 2), value, dtype=np.float32)
    sf.write(path, data, rate, subtype="PCM_24")


def test_render_mix_mutes_and_sums(tmp_path):
    write_tone(tmp_path / "a.wav", 0.25)
    write_tone(tmp_path / "b.wav", 0.5)
    stems = {"a": tmp_path / "a.wav", "b": tmp_path / "b.wav"}

    out = mixer.render_mix(stems, tmp_path / "mix.wav", normalize=False)
    data, rate = sf.read(out, always_2d=True)

    assert rate == 44100
    assert data.shape[0] == 44100
    assert np.allclose(data, 0.75, atol=1e-4)

    muted = mixer.render_mix(stems, tmp_path / "muted.wav", muted=["b"], normalize=False)
    muted_data, _ = sf.read(muted, always_2d=True)
    assert np.allclose(muted_data, 0.25, atol=1e-4)


def test_render_mix_normalizes_peak(tmp_path):
    write_tone(tmp_path / "a.wav", 0.4)
    write_tone(tmp_path / "b.wav", 0.4)
    stems = {"a": tmp_path / "a.wav", "b": tmp_path / "b.wav"}

    out = mixer.render_mix(stems, tmp_path / "mix.wav", normalize=True)
    data, _ = sf.read(out, always_2d=True)
    peak_db = 20 * np.log10(float(np.max(np.abs(data))))
    assert -1.1 < peak_db <= -0.9


def test_render_mix_rejects_all_muted(tmp_path):
    write_tone(tmp_path / "a.wav", 0.2)
    with pytest.raises(ValueError):
        mixer.render_mix({"a": tmp_path / "a.wav"}, tmp_path / "x.wav", muted=["a"])


def test_gain_is_applied(tmp_path):
    write_tone(tmp_path / "a.wav", 0.5)
    out = mixer.render_mix(
        {"a": tmp_path / "a.wav"},
        tmp_path / "half.wav",
        gains={"a": 0.5},
        normalize=False,
    )
    data, _ = sf.read(out, always_2d=True)
    assert np.allclose(data, 0.25, atol=1e-4)


def test_analyze_reports_levels(tmp_path):
    write_tone(tmp_path / "a.wav", 0.5)
    peak_db, rms_db = mixer.analyze(tmp_path / "a.wav")
    assert peak_db == pytest.approx(-6.02, abs=0.1)
    assert rms_db == pytest.approx(-6.02, abs=0.1)


def test_compute_peaks_normalized(tmp_path):
    write_tone(tmp_path / "a.wav", 0.3)
    peaks = mixer.compute_peaks(tmp_path / "a.wav", buckets=100)
    assert 0 < len(peaks) <= 100
    assert max(peaks) == pytest.approx(1.0)


def test_probe_audio(tmp_path):
    write_tone(tmp_path / "a.wav", 0.1, seconds=2.0)
    duration, rate = mixer.probe_audio(tmp_path / "a.wav")
    assert rate == 44100
    assert duration == pytest.approx(2.0, abs=0.01)


def test_safe_filename():
    assert mixer.safe_filename("AC/DC — Back in Black") == "AC DC Back in Black - backing"
    assert mixer.safe_filename("   ") == "Track - backing"
