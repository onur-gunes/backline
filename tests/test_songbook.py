from __future__ import annotations

import json

from backline import songbook
from backline.schemas import Job, VocalSpanInfo


def make_job(**overrides) -> Job:
    data = {
        "id": "a" * 32,
        "filename": "source.wav",
        "title": "Harbour Lights",
        "model": "htdemucs",
        "duration": 213.456,
        "sample_rate": 44100,
        "vocal_span": VocalSpanInfo(
            start=8.213, end=205.32, confidence=0.82, threshold_db=-34.2
        ),
    }
    data.update(overrides)
    return Job(**data)


def test_metadata_describes_the_rendered_track(tmp_path):
    audio = tmp_path / "backing.wav"
    audio.write_bytes(b"not really audio")

    data = songbook.build_metadata(make_job(), audio)

    assert data["format"] == "backline.songbook"
    assert data["version"] == 1
    assert data["title"] == "Harbour Lights"
    assert data["audio"] == "backing.wav"
    assert data["duration"] == 213.456
    assert data["vocalStart"] == 8.213
    assert data["vocalEnd"] == 205.32
    assert data["vocalConfidence"] == 0.82
    assert data["sampleRate"] == 44100


def test_metadata_without_vocals_uses_nulls(tmp_path):
    audio = tmp_path / "backing.wav"
    audio.write_bytes(b"x")

    data = songbook.build_metadata(make_job(vocal_span=None), audio)

    assert data["vocalStart"] is None
    assert data["vocalEnd"] is None
    assert data["vocalConfidence"] == 0.0


def test_write_metadata_creates_a_sidecar(tmp_path):
    audio = tmp_path / "backing.wav"
    audio.write_bytes(b"x")
    target = tmp_path / "backing.json"

    written = songbook.write_metadata(target, make_job(), audio)

    assert written == target
    assert json.loads(target.read_text())["audio"] == "backing.wav"
