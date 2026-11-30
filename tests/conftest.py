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
