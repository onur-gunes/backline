from __future__ import annotations

from urllib.parse import unquote

import numpy as np
import pytest
import soundfile as sf

from backline.schemas import StemInfo, VocalSpanInfo


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["device"] == "CPU"
    assert body["default_model"] == "htdemucs"


def test_models(client):
    models = client.get("/api/models").json()
    keys = {model["key"] for model in models}
    assert keys == {"htdemucs", "htdemucs_ft", "htdemucs_6s"}
    assert any(model["recommended"] for model in models)


def test_empty_library(client):
    assert client.get("/api/jobs").json() == []


def test_unknown_job(client):
    response = client.get("/api/jobs/ffffffffffffffffffffffffffffffff")
    assert response.status_code == 404


def test_rejects_unsupported_upload(client):
    response = client.post(
        "/api/jobs",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"model": "htdemucs"},
    )
    assert response.status_code == 415


def test_rejects_unknown_model(client):
    response = client.post(
        "/api/jobs",
        files={"file": ("song.mp3", b"not-really-mp3", "audio/mpeg")},
        data={"model": "nope"},
    )
    assert response.status_code == 400


def test_export_writes_songbook_metadata(client):
    store = client.app.state.store
    job = store.create("Harbour Lights", "htdemucs", ".wav")
    rate = 44100
    frames = rate * 2
    stems = []
    for name, label in (("vocals", "Vocals"), ("other", "Other")):
        path = store.stems_dir(job.id) / f"{name}.wav"
        sf.write(path, np.full((frames, 2), 0.1, dtype=np.float32), rate)
        stems.append(
            StemInfo(
                name=name,
                label=label,
                file=f"stems/{name}.wav",
                peak_db=-20.0,
                rms_db=-20.0,
            )
        )

    job.status = "ready"
    job.duration = 2.0
    job.sample_rate = rate
    job.stems = stems
    job.vocal_span = VocalSpanInfo(
        start=0.5, end=1.5, confidence=0.9, threshold_db=-30.0
    )
    store.save(job)

    response = client.post(
        f"/api/jobs/{job.id}/exports",
        json={"muted": ["vocals"], "format": "wav"},
    )
    assert response.status_code == 201
    export = response.json()
    assert export["metadata_file"].endswith(".json")
    assert export["metadata_filename"] == "Harbour Lights - songbook (Remove vocals).json"
    assert export["filename"] == "Harbour Lights - backing (Remove vocals).wav"

    metadata = client.get(
        f"/api/jobs/{job.id}/exports/{export['id']}/metadata"
    )
    assert metadata.status_code == 200
    body = metadata.json()
    assert body["format"] == "backline.songbook"
    assert body["audio"] == export["filename"]
    assert body["duration"] == pytest.approx(2.0, abs=0.01)
    assert body["vocalStart"] == 0.5
    assert body["vocalEnd"] == 1.5


def test_export_with_stems_writes_manifest_and_wavs(client, tmp_path):
    store = client.app.state.store
    job = store.create("Harbour Lights", "htdemucs", ".wav")
    rate = 44100
    frames = rate * 2
    infos = []
    for name, label in (("vocals", "Vocals"), ("drums", "Drums")):
        path = store.stems_dir(job.id) / f"{name}.wav"
        sf.write(path, np.full((frames, 2), 0.1, dtype=np.float32), rate)
        infos.append(
            StemInfo(
                name=name,
                label=label,
                file=f"stems/{name}.wav",
                peak_db=-20.0,
                rms_db=-20.0,
            )
        )
    job.status = "ready"
    job.duration = 2.0
    job.sample_rate = rate
    job.stems = infos
    job.vocal_span = VocalSpanInfo(
        start=0.5, end=1.5, confidence=0.9, threshold_db=-30.0
    )
    store.save(job)

    response = client.post(
        f"/api/jobs/{job.id}/exports",
        json={"muted": ["vocals"], "format": "wav", "stems": True},
    )
    assert response.status_code == 201
    export = response.json()
    assert export["stems_file"] is not None
    assert export["stems_filename"] == "Harbour Lights - stems.json"
    # The files on disk carry the song name, not an internal stamp.
    assert export["filename"] == "Harbour Lights - backing (Remove vocals).wav"
    assert export["metadata_filename"] == "Harbour Lights - songbook (Remove vocals).json"

    # Manifest downloadable.
    manifest = client.get(
        f"/api/jobs/{job.id}/exports/{export['id']}/stems"
    )
    assert manifest.status_code == 200
    body = manifest.json()
    assert body["format"] == "backline.stems"
    assert body["version"] == 1
    assert body["title"] == "Harbour Lights"
    assert body["metadata"] == export["metadata_filename"]
    assert {s["audio"] for s in body["stems"]} == {
        "Harbour Lights - stems - vocals.wav",
        "Harbour Lights - stems - drums.wav",
    }
    assert body["stems"][0]["gain"] == 1.0
    assert body["stems"][0]["muted"] is True
    assert body["stems"][1].get("muted") is not True

    # Individual stem audio downloadable.
    for stem in body["stems"]:
        audio = client.get(
            f"/api/jobs/{job.id}/exports/{export['id']}/stems/{stem['id']}"
        )
        assert audio.status_code == 200
        assert audio.headers["content-type"].startswith("audio/")
        # Names carry the song title, so Starlette sends an RFC 5987 filename*.
        disposition = audio.headers["content-disposition"]
        assert unquote(disposition.split("filename*=utf-8''")[-1]) == stem["audio"]

    # The files exist in a folder named after the song.
    job_dir = store.job_dir(job.id)
    export_dir = job_dir / "exports" / "Harbour Lights"
    assert export["file"] == "exports/Harbour Lights/Harbour Lights - backing (Remove vocals).wav"
    assert (job_dir / export["stems_file"]).is_file()
    for name in {"Harbour Lights - stems - vocals.wav", "Harbour Lights - stems - drums.wav"}:
        assert (export_dir / name).is_file()
    # Nothing is left loose in the exports folder itself.
    assert [p.name for p in (job_dir / "exports").iterdir()] == ["Harbour Lights"]


def _ready_stem_job(client, title: str = "Harbour Lights") -> str:
    store = client.app.state.store
    job = store.create(title, "htdemucs", ".wav")
    rate = 44100
    frames = rate * 2
    infos = []
    for name, label in (("vocals", "Vocals"), ("drums", "Drums")):
        path = store.stems_dir(job.id) / f"{name}.wav"
        sf.write(path, np.full((frames, 2), 0.1, dtype=np.float32), rate)
        infos.append(
            StemInfo(
                name=name,
                label=label,
                file=f"stems/{name}.wav",
                peak_db=-20.0,
                rms_db=-20.0,
            )
        )
    job.status = "ready"
    job.duration = 2.0
    job.sample_rate = rate
    job.stems = infos
    job.vocal_span = VocalSpanInfo(
        start=0.5, end=1.5, confidence=0.9, threshold_db=-30.0
    )
    store.save(job)
    return job.id


def test_two_stem_exports_do_not_share_files(client):
    job_id = _ready_stem_job(client)
    first = client.post(
        f"/api/jobs/{job_id}/exports",
        json={"muted": ["vocals"], "format": "wav", "stems": True},
    ).json()
    second = client.post(
        f"/api/jobs/{job_id}/exports",
        json={"muted": ["drums"], "format": "wav", "stems": True},
    ).json()

    assert first["stems_file"] != second["stems_file"]

    # The first export still serves its own manifest and its own mute state.
    body = client.get(f"/api/jobs/{job_id}/exports/{first['id']}/stems").json()
    muted = {s["id"]: s.get("muted", False) for s in body["stems"]}
    assert muted == {"vocals": True, "drums": False}
    assert body["metadata"] == first["metadata_filename"]

    for export in (first, second):
        for stem in body["stems"]:
            audio = client.get(
                f"/api/jobs/{job_id}/exports/{export['id']}/stems/{stem['id']}"
            )
            assert audio.status_code == 200

def test_repeated_export_gets_a_numbered_name(client):
    job_id = _ready_stem_job(client)
    payload = {"muted": ["vocals"], "format": "wav", "stems": True}
    first = client.post(f"/api/jobs/{job_id}/exports", json=payload).json()
    second = client.post(f"/api/jobs/{job_id}/exports", json=payload).json()

    assert first["file"] == (
        "exports/Harbour Lights/Harbour Lights - backing (Remove vocals).wav"
    )
    assert second["file"] == (
        "exports/Harbour Lights/Harbour Lights - backing (Remove vocals) (2).wav"
    )
    assert first["filename"] == "Harbour Lights - backing (Remove vocals).wav"
    assert second["filename"] == "Harbour Lights - backing (Remove vocals) (2).wav"
    assert second["metadata_filename"] == (
        "Harbour Lights - songbook (Remove vocals) (2).json"
    )
    assert second["stems_filename"] == "Harbour Lights - stems (2).json"

    # The first export's manifest still points at its own sidecar.
    body = client.get(f"/api/jobs/{job_id}/exports/{first['id']}/stems").json()
    assert body["metadata"] == first["metadata_filename"]
    assert {s["audio"] for s in body["stems"]} == {
        "Harbour Lights - stems - vocals.wav",
        "Harbour Lights - stems - drums.wav",
    }


def test_app_shell_is_a_pwa(client):
    page = client.get("/")
    assert page.status_code == 200
    assert 'rel="manifest"' in page.text
    assert 'id="install-app"' in page.text

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    body = manifest.json()
    assert body["name"] == "Backline"
    assert body["display"] == "standalone"
    assert body["start_url"] == "/"
    assert {icon["sizes"] for icon in body["icons"]} >= {"192x192", "512x512"}

    worker = client.get("/sw.js")
    assert worker.status_code == 200
    assert worker.headers["service-worker-allowed"] == "/"
    assert worker.headers["cache-control"] == "no-cache"
    assert "javascript" in worker.headers["content-type"]
    assert "backline-shell" in worker.text

    for name in ("icon-192.png", "icon-512.png", "icon-maskable-512.png"):
        icon = client.get(f"/static/icons/{name}")
        assert icon.status_code == 200
        assert icon.headers["content-type"] == "image/png"
