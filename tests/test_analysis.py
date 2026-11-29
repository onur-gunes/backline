from __future__ import annotations

import numpy as np
import soundfile as sf

from backline.analysis import find_vocal_span


def write_audio(path, segments, rate: int = 44100) -> None:
    """Write (amplitude, seconds) segments as a mono WAV."""
    parts = []
    for amplitude, seconds in segments:
        frames = int(seconds * rate)
        parts.append(np.full(frames, amplitude, dtype=np.float32))
    sf.write(path, np.concatenate(parts), rate, subtype="PCM_24")


def test_finds_vocal_span_around_a_tone(tmp_path):
    path = tmp_path / "vocals.wav"
    write_audio(path, [(0.0, 1.0), (0.5, 2.0), (0.0, 1.0)])

    span = find_vocal_span(path)

    assert span.start is not None and span.end is not None
    assert 0.8 <= span.start <= 1.1
    assert 2.9 <= span.end <= 3.2
    assert span.confidence > 0.5


def test_silent_vocals_have_no_span(tmp_path):
    path = tmp_path / "silence.wav"
    write_audio(path, [(0.0, 2.0)])

    span = find_vocal_span(path)

    assert span.start is None
    assert span.end is None
    assert span.confidence == 0.0


def test_short_blip_is_ignored(tmp_path):
    path = tmp_path / "blip.wav"
    write_audio(path, [(0.0, 1.0), (0.5, 0.05), (0.0, 1.0)])

    span = find_vocal_span(path)

    assert span.start is None
    assert span.end is None


def test_gap_between_vocal_phrases_is_bridged(tmp_path):
    path = tmp_path / "phrases.wav"
    write_audio(
        path,
        [(0.0, 0.5), (0.5, 1.0), (0.0, 0.2), (0.5, 1.0), (0.0, 0.5)],
    )

    span = find_vocal_span(path)

    assert span.start is not None and span.end is not None
    assert span.start < 0.6
    assert span.end > 2.4
