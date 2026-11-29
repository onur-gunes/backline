from __future__ import annotations

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backline.api import create_app
from backline.config import Settings
from backline.schemas import StemInfo, VocalSpanInfo


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        host="127.0.0.1",
        port=0,
        device="cpu",
        default_model="htdemucs",
        max_upload_mb=10,
        open_browser=False,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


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
    assert export["metadata_filename"] == "Harbour Lights - songbook.json"

    metadata = client.get(
        f"/api/jobs/{job.id}/exports/{export['id']}/metadata"
    )
    assert metadata.status_code == 200
    body = metadata.json()
    assert body["format"] == "backline.songbook"
    assert body["duration"] == pytest.approx(2.0, abs=0.01)
    assert body["vocalStart"] == 0.5
    assert body["vocalEnd"] == 1.5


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
