from __future__ import annotations

import io
import json
import time
import zipfile

import numpy as np
import soundfile as sf

from backline.batch import describe_mix, mix_label, resolve_mix
from backline.schemas import StemInfo, VocalSpanInfo

SIX_STEMS = ("vocals", "drums", "bass", "other", "guitar", "piano")
FOUR_STEMS = ("vocals", "drums", "bass", "other")


def make_ready_job(store, title: str, stems=FOUR_STEMS):
    job = store.create(title, "htdemucs", ".wav")
    rate = 44100
    frames = rate  # one second keeps rendering fast
    infos = []
    for name in stems:
        path = store.stems_dir(job.id) / f"{name}.wav"
        sf.write(path, np.full((frames, 2), 0.1, dtype=np.float32), rate)
        infos.append(
            StemInfo(
                name=name,
                label=name.title(),
                file=f"stems/{name}.wav",
                peak_db=-20.0,
                rms_db=-20.0,
            )
        )
    job.status = "ready"
    job.duration = 1.0
    job.sample_rate = rate
    job.stems = infos
    job.vocal_span = VocalSpanInfo(start=0.1, end=0.9, confidence=1.0)
    store.save(job)
    return job


def wait_for_batch(client, batch_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        batch = client.get(f"/api/batches/{batch_id}").json()
        if batch["status"] in ("done", "error"):
            return batch
        time.sleep(0.05)
    raise AssertionError(f"batch {batch_id} did not finish")


def test_resolve_mix_presets():
    assert resolve_mix("instrumental", SIX_STEMS) == ({}, ["vocals"])
    assert resolve_mix("no-vocals-guitar", SIX_STEMS) == (
        {},
        ["vocals", "guitar"],
    )
    # Four-stem models simply have no guitar stem to drop.
    assert resolve_mix("no-vocals-guitar", FOUR_STEMS) == ({}, ["vocals"])
    assert resolve_mix("no-guitar", SIX_STEMS) == ({}, ["guitar"])
    assert resolve_mix("no-guitar", FOUR_STEMS) == ({}, [])
    assert resolve_mix("rhythm", SIX_STEMS) == (
        {},
        ["vocals", "other", "guitar", "piano"],
    )
    assert resolve_mix("all", FOUR_STEMS) == ({}, [])


def test_mix_labels():
    assert mix_label("instrumental") == "Remove vocals"
    assert mix_label("no-vocals-guitar") == "Remove vocals and guitar"
    assert mix_label("no-guitar") == "Remove guitar"
    assert mix_label("rhythm") == "Drums and bass"
    assert mix_label("all") == "Full mix"
    assert mix_label("custom") == "Custom mix"
    assert mix_label("nonsense") == "Custom mix"


def test_describe_mix_from_levels():
    assert describe_mix({}, [], SIX_STEMS) == "Full mix"
    assert describe_mix({}, ["vocals"], SIX_STEMS) == "Remove vocals"
    assert describe_mix({}, ["vocals", "guitar"], SIX_STEMS) == (
        "Remove vocals and guitar"
    )
    assert describe_mix({}, ["guitar"], SIX_STEMS) == "Remove guitar"
    assert describe_mix({}, ["vocals", "other", "guitar", "piano"], SIX_STEMS) == (
        "Drums and bass"
    )
    # A hand-tweaked level is no longer the preset it resembles.
    assert describe_mix({"drums": 0.5}, [], SIX_STEMS) == "Custom mix"
    assert describe_mix({"drums": 1.0}, ["vocals"], SIX_STEMS) == "Remove vocals"


def test_resolve_mix_custom_levels():
    gains, muted = resolve_mix(
        "custom",
        FOUR_STEMS,
        gains={"drums": 0.5, "vocals": 0.2, "bogus": 3.0},
        muted=["vocals"],
    )
    assert gains == {"drums": 0.5, "vocals": 0.2}
    assert muted == ["vocals"]


def test_resolve_mix_rejects_all_muted():
    try:
        resolve_mix("custom", ["vocals", "drums"], muted=["vocals", "drums"])
    except ValueError as exc:
        assert "mutes every stem" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


def test_batch_defaults(client):
    body = client.get("/api/batches/defaults").json()
    assert body["output_dir"].endswith("batch")
    keys = {preset["key"] for preset in body["presets"]}
    assert {"instrumental", "no-vocals-guitar", "no-guitar", "rhythm", "all"} <= keys


def test_batch_exports_audio_and_metadata(client, tmp_path):
    store = client.app.state.store
    output_dir = tmp_path / "batch-out"
    first = make_ready_job(store, "First Song")
    second = make_ready_job(store, "Second Song")

    response = client.post(
        "/api/batches",
        json={
            "job_ids": [first.id, second.id],
            "preset": "instrumental",
            "format": "wav",
            "output_dir": str(output_dir),
        },
    )
    assert response.status_code == 201
    batch = wait_for_batch(client, response.json()["id"])

    assert batch["status"] == "done"
    assert [item["status"] for item in batch["items"]] == ["done", "done"]
    first_audio = batch["items"][0]["audio_filename"]
    first_meta = batch["items"][0]["metadata_filename"]
    assert first_audio == "First Song/First Song - backing (Remove vocals).wav"
    assert first_meta == "First Song/First Song - songbook (Remove vocals).json"

    folders = sorted(path.name for path in output_dir.iterdir() if path.is_dir())
    assert folders == ["First Song", "Second Song"]
    saved = sorted(path.name for path in (output_dir / "First Song").iterdir())
    assert saved == [
        "First Song - backing (Remove vocals).wav",
        "First Song - songbook (Remove vocals).json",
    ]
    # Library jobs queued into a batch are not touched.
    assert store.maybe_get(first.id) is not None
    assert store.maybe_get(second.id) is not None

    audio = client.get(f"/api/batches/{batch['id']}/items/0/audio")
    assert audio.status_code == 200
    assert audio.headers["content-type"].startswith("audio/")

    metadata = client.get(f"/api/batches/{batch['id']}/items/0/metadata")
    assert metadata.status_code == 200
    body = metadata.json()
    assert body["format"] == "backline.songbook"
    assert body["title"] == "First Song"
    assert body["audio"] == "First Song - backing (Remove vocals).wav"

    archive = client.get(f"/api/batches/{batch['id']}/zip")
    assert archive.status_code == 200
    assert archive.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
        names = set(zf.namelist())
    assert first_audio in names
    assert first_meta in names


def test_batch_with_stems_writes_manifest_and_wavs(client, tmp_path):
    store = client.app.state.store
    output_dir = tmp_path / "batch-out"
    first = make_ready_job(store, "First Song")

    response = client.post(
        "/api/batches",
        json={
            "job_ids": [first.id],
            "preset": "instrumental",
            "format": "wav",
            "stems": True,
            "output_dir": str(output_dir),
        },
    )
    assert response.status_code == 201
    batch = wait_for_batch(client, response.json()["id"])
    assert batch["status"] == "done"
    item = batch["items"][0]
    assert item["status"] == "done"
    assert item["stems_filename"] is not None

    folder = output_dir / item["audio_filename"].split("/")[0]
    assert (output_dir / item["stems_filename"]).is_file()

    manifest = json.loads((output_dir / item["stems_filename"]).read_text())
    assert manifest["format"] == "backline.stems"
    assert manifest["version"] == 1
    assert manifest["title"] == "First Song"
    assert manifest["metadata"] == item["metadata_filename"].split("/")[-1]
    stem_names = {s["audio"] for s in manifest["stems"]}
    assert "vocals.wav" in stem_names
    # Vocals muted by the instrumental preset.
    vocals = next(s for s in manifest["stems"] if s["id"] == "vocals")
    assert vocals["muted"] is True
    # Stem WAVs exist next to the manifest.
    for audio_name in stem_names:
        assert (folder / audio_name).is_file()

    # Stems endpoint serves the manifest.
    stems_resp = client.get(
        f"/api/batches/{batch['id']}/items/0/stems"
    )
    assert stems_resp.status_code == 200
    assert stems_resp.json()["format"] == "backline.stems"

    # ZIP includes stems.
    archive = client.get(f"/api/batches/{batch['id']}/zip")
    assert archive.status_code == 200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
        zip_names = set(zf.namelist())
    assert item["stems_filename"] in zip_names
    song_folder = item["audio_filename"].split("/")[0]
    for audio_name in stem_names:
        assert f"{song_folder}/{audio_name}" in zip_names


def test_batch_discards_ephemeral_jobs(client, tmp_path):
    store = client.app.state.store
    output_dir = tmp_path / "batch-out"
    job = make_ready_job(store, "Temporary Song")
    job.ephemeral = True
    store.save(job)

    response = client.post(
        "/api/batches",
        json={
            "job_ids": [job.id],
            "preset": "instrumental",
            "format": "wav",
            "output_dir": str(output_dir),
        },
    )
    assert response.status_code == 201
    batch = wait_for_batch(client, response.json()["id"])

    assert batch["status"] == "done"
    assert batch["items"][0]["status"] == "done"
    assert store.maybe_get(job.id) is None
    files = sorted(path.name for path in (output_dir / "Temporary Song").iterdir())
    assert files == [
        "Temporary Song - backing (Remove vocals).wav",
        "Temporary Song - songbook (Remove vocals).json",
    ]


def test_ephemeral_jobs_hidden_from_library(client):
    store = client.app.state.store
    job = make_ready_job(store, "Hidden Song")
    job.ephemeral = True
    store.save(job)

    jobs = client.get("/api/jobs").json()
    assert job.id not in [item["id"] for item in jobs]


def test_batch_rejects_unsupported_upload(client):
    response = client.post(
        "/api/batches/upload",
        files=[("files", ("notes.txt", b"hello", "text/plain"))],
        data={"preset": "instrumental"},
    )
    assert response.status_code == 415


def test_batch_requires_jobs(client):
    response = client.post("/api/batches", json={"job_ids": []})
    assert response.status_code == 400


def test_unknown_batch(client):
    response = client.get("/api/batches/" + "f" * 32)
    assert response.status_code == 404
