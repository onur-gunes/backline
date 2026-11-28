from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backline.api import create_app
from backline.config import Settings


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
