from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from backline import stems as stems_mod
from backline.schemas import Job, StemInfo, VocalSpanInfo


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


def make_stems() -> list[StemInfo]:
    return [
        StemInfo(
            name="vocals", label="Vocals", file="stems/vocals.flac",
            peak_db=-10.0, rms_db=-20.0,
        ),
        StemInfo(
            name="drums", label="Drums", file="stems/drums.flac",
            peak_db=-12.0, rms_db=-18.0,
        ),
        StemInfo(
            name="bass", label="Bass", file="stems/bass.flac",
            peak_db=-15.0, rms_db=-22.0,
        ),
    ]


def test_build_manifest_has_required_fields():
    job = make_job()
    data = stems_mod.build_manifest(job, make_stems(), {}, [], "songbook.json")
    assert data["format"] == "backline.stems"
    assert data["version"] == 1
    assert data["title"] == "Harbour Lights"
    assert data["metadata"] == "songbook.json"
    assert len(data["stems"]) == 3


def test_build_manifest_stem_fields():
    job = make_job()
    data = stems_mod.build_manifest(
        job, make_stems(), {"vocals": 0.8, "drums": 1.0}, ["vocals"], None
    )
    first = data["stems"][0]
    assert first["id"] == "vocals"
    assert first["label"] == "Vocals"
    assert first["role"] == "vocals"
    assert first["audio"] == "vocals.wav"
    assert first["gain"] == 0.8
    assert first["muted"] is True
    second = data["stems"][1]
    assert second["gain"] == 1.0
    assert "muted" not in second


def test_build_manifest_defaults_label():
    job = make_job()
    stems = [
        StemInfo(
            name="other", label="Other", file="stems/other.flac",
            peak_db=-10.0, rms_db=-20.0,
        ),
    ]
    data = stems_mod.build_manifest(job, stems, {}, [], None)
    assert data["stems"][0]["label"] == "Other"


def test_build_manifest_caps_at_32():
    job = make_job()
    many = [
        StemInfo(
            name=f"stem{i}", label=f"Stem {i}", file=f"stems/stem{i}.flac",
            peak_db=-10.0, rms_db=-20.0,
        )
        for i in range(40)
    ]
    data = stems_mod.build_manifest(job, many, {}, [], None)
    assert len(data["stems"]) == stems_mod.MAX_STEMS


def test_export_stem_bundle_writes_manifest_and_wavs(tmp_path):
    job = make_job()
    job.stems = make_stems()
    stem_paths = {}
    for stem in make_stems():
        source = tmp_path / stem.file
        source.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(source), np.full((4410, 2), 0.1, dtype=np.float32), 44100)
        stem_paths[stem.name] = source

    manifest_path, written = stems_mod.export_stem_bundle(
        tmp_path / "bundle",
        job,
        stem_paths,
        {"vocals": 0.5},
        [],
        metadata_filename="songbook.json",
    )

    assert manifest_path.name == "backline.stems.json"
    assert len(written) == 3
    assert all(p.suffix == ".wav" for p in written)
    assert {p.name for p in written} == {"vocals.wav", "drums.wav", "bass.wav"}

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["format"] == "backline.stems"
    assert manifest["metadata"] == "songbook.json"
    assert manifest["stems"][0]["gain"] == 0.5
    assert manifest["stems"][0]["audio"] == "vocals.wav"

    # Each written WAV is readable and matches the source.
    for p in written:
        data, rate = sf.read(str(p), always_2d=True)
        assert data.shape == (4410, 2)
        assert rate == 44100


def test_export_stem_bundle_prefixes_every_file(tmp_path):
    job = make_job()
    job.stems = make_stems()
    stem_paths = {}
    for stem in make_stems():
        source = tmp_path / stem.file
        source.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(source), np.full((4410, 2), 0.1, dtype=np.float32), 44100)
        stem_paths[stem.name] = source

    manifest_path, written = stems_mod.export_stem_bundle(
        tmp_path / "bundle", job, stem_paths, {}, [], prefix="export-1-"
    )

    assert manifest_path.name == "export-1-backline.stems.json"
    assert {p.name for p in written} == {
        "export-1-vocals.wav",
        "export-1-drums.wav",
        "export-1-bass.wav",
    }
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert {s["audio"] for s in manifest["stems"]} == {
        "export-1-vocals.wav",
        "export-1-drums.wav",
        "export-1-bass.wav",
    }


def test_export_stem_bundle_raises_without_audio(tmp_path):
    job = make_job()
    job.stems = make_stems()
    with pytest.raises(ValueError):
        stems_mod.export_stem_bundle(tmp_path / "bundle", job, {}, {}, [])


def test_export_stem_bundle_respects_muted(tmp_path):
    job = make_job()
    job.stems = make_stems()
    stem_paths = {}
    for stem in make_stems():
        source = tmp_path / stem.file
        source.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(source), np.full((4410, 2), 0.1, dtype=np.float32), 44100)
        stem_paths[stem.name] = source

    manifest_path, _ = stems_mod.export_stem_bundle(
        tmp_path / "bundle",
        job,
        stem_paths,
        {},
        ["vocals"],
        None,
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["stems"][0]["muted"] is True
    assert "muted" not in manifest["stems"][1]
