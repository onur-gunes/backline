from __future__ import annotations

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from backline.api import create_app
from backline.config import Settings
from backline.schemas import StemInfo, VocalSpanInfo


def _make_ready_job(client, title: str = "Harbour Lights") -> str:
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


def test_health_reports_songbook_plugin_capability(client):
    body = client.get("/api/health").json()
    assert body["capabilities"] == ["songbook-plugin"]
    assert body["pluginApi"] == 1


def test_cors_allows_loopback_songbook_origins_on_any_port(client):
    for origin in (
        "http://localhost:8777",
        "http://127.0.0.1:8777",
        "https://localhost:9999",
    ):
        response = client.get("/api/health", headers={"Origin": origin})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin


def test_cors_allows_first_party_hosted_songbook_origins(client):
    for origin in (
        "https://dev.krakow-ukulele.pages.dev",
        "https://krakow-ukulele.pages.dev",
        "https://app-songbook.pages.dev",
        "https://songbook-3m7.pages.dev",
    ):
        response = client.options(
            "/api/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-private-network"] == "true"


def test_cors_rejects_unconfigured_origins(client):
    response = client.get(
        "/api/health", headers={"Origin": "https://songbook.example"}
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_cors_allows_configured_origin(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        host="127.0.0.1",
        port=0,
        device="cpu",
        default_model="htdemucs",
        max_upload_mb=10,
        open_browser=False,
        allowed_origins=("https://songbook.pages.dev",),
    )
    with TestClient(create_app(settings)) as client:
        response = client.get(
            "/api/health", headers={"Origin": "https://songbook.pages.dev"}
        )
        assert response.headers["access-control-allow-origin"] == (
            "https://songbook.pages.dev"
        )
        denied = client.get(
            "/api/health", headers={"Origin": "https://other.example"}
        )
        assert "access-control-allow-origin" not in denied.headers


def test_multipart_preflight_and_private_network_header(client):
    origin = "http://localhost:8777"
    response = client.options(
        "/api/jobs",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert response.headers["access-control-allow-headers"] == "content-type"
    assert response.headers["access-control-allow-private-network"] == "true"


def test_cors_headers_are_present_on_error_responses(client):
    origin = "http://localhost:8777"
    response = client.get(
        "/api/jobs/ffffffffffffffffffffffffffffffff",
        headers={"Origin": origin},
    )
    assert response.status_code == 404
    assert response.headers["access-control-allow-origin"] == origin


def test_job_stems_manifest_for_ready_job(client):
    job_id = _make_ready_job(client)
    response = client.get(f"/api/jobs/{job_id}/stems")
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == "backline.stems"
    assert body["version"] == 1
    assert body["title"] == "Harbour Lights"
    assert body["metadata"]["format"] == "backline.songbook"
    assert body["metadata"]["duration"] == 2.0
    assert body["metadata"]["vocalStart"] == 0.5
    assert body["metadata"]["vocalEnd"] == 1.5
    assert [stem["id"] for stem in body["stems"]] == ["vocals", "drums"]
    assert [stem["audio"] for stem in body["stems"]] == [
        "audio/vocals",
        "audio/drums",
    ]
    assert all(stem["gain"] == 1.0 for stem in body["stems"])


def test_job_stems_manifest_rejects_unready_and_unknown_jobs(client):
    store = client.app.state.store
    queued = store.create("Not Ready", "htdemucs", ".wav")
    assert client.get(f"/api/jobs/{queued.id}/stems").status_code == 409
    unknown = client.get("/api/jobs/ffffffffffffffffffffffffffffffff/stems")
    assert unknown.status_code == 404


def test_job_metadata_endpoint_matches_inline_metadata(client):
    job_id = _make_ready_job(client)
    response = client.get(f"/api/jobs/{job_id}/metadata")
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == "backline.songbook"
    assert body["title"] == "Harbour Lights"
    assert body["duration"] == 2.0
    assert body["vocalStart"] == 0.5
    assert body["vocalEnd"] == 1.5


def test_stem_audio_supports_cors_and_range_requests(client):
    job_id = _make_ready_job(client)
    origin = "http://localhost:8777"
    response = client.get(
        f"/api/jobs/{job_id}/audio/vocals",
        headers={"Origin": origin, "Range": "bytes=0-99"},
    )
    assert response.status_code == 206
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-range"].startswith("bytes 0-99/")
    assert len(response.content) == 100


def test_deleting_a_finished_job_removes_its_stems(client):
    job_id = _make_ready_job(client)
    response = client.delete(f"/api/jobs/{job_id}")
    assert response.status_code == 204
    assert client.get(f"/api/jobs/{job_id}/stems").status_code == 404
