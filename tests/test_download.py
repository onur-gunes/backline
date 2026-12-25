from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from backline import download


def test_download_audio_runs_ytdlp_with_mp3_options(tmp_path, monkeypatch):
    calls = []

    def fake_run(command, cwd, capture_output, text, timeout):
        calls.append((command, Path(cwd)))
        assert Path(cwd).is_dir()
        (Path(cwd) / "Song Title.mp3").write_bytes(b"mp3-bytes")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(download.subprocess, "run", fake_run)

    result = download.download_audio("https://youtu.be/abc", tmp_path / "out")

    assert result == tmp_path / "out" / "Song Title.mp3"
    assert result.read_bytes() == b"mp3-bytes"
    command, cwd = calls[0]
    assert command[0] == "yt-dlp"
    assert "--extract-audio" in command
    assert command[command.index("--audio-format") + 1] == "mp3"
    assert command[command.index("-o") + 1] == "%(title)s.%(ext)s"
    assert command[-1] == "https://youtu.be/abc"
    # yt-dlp runs in an isolated temp directory, not the caller's cwd.
    assert cwd != Path.cwd()
    assert not cwd.exists()


def test_download_audio_reports_ytdlp_failure(tmp_path, monkeypatch):
    def fake_run(command, cwd, capture_output, text, timeout):
        return subprocess.CompletedProcess(
            command, 1, stdout="", stderr="ERROR: Unsupported URL"
        )

    monkeypatch.setattr(download.subprocess, "run", fake_run)

    with pytest.raises(download.DownloadError, match="Unsupported URL"):
        download.download_audio("https://example.com/nope", tmp_path)


def test_download_audio_reports_missing_ytdlp(tmp_path, monkeypatch):
    def fake_run(*args, **kwargs):
        raise FileNotFoundError("yt-dlp")

    monkeypatch.setattr(download.subprocess, "run", fake_run)

    with pytest.raises(download.DownloadError, match="yt-dlp was not found"):
        download.download_audio("https://example.com/song", tmp_path)


@pytest.mark.parametrize(
    "url",
    ["", "   ", "ftp://example.com/song.mp3", "file:///etc/passwd", "not a link"],
)
def test_validate_url_rejects_non_http_links(url):
    with pytest.raises(ValueError):
        download.validate_url(url)


def test_url_job_downloads_and_queues(client, monkeypatch):
    def fake_download(url, dest_dir, timeout=600):
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = dest_dir / "My Linked Song.mp3"
        rate = 44100
        sf.write(
            str(path),
            np.full((rate, 2), 0.1, dtype=np.float32),
            rate,
            format="WAV",
        )
        return path

    submitted = []
    monkeypatch.setattr(download, "download_audio", fake_download)
    monkeypatch.setattr(
        client.app.state.runner, "submit", lambda job_id: submitted.append(job_id)
    )

    response = client.post(
        "/api/jobs/url",
        json={"url": "https://youtu.be/abc", "model": "htdemucs"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "My Linked Song"
    assert body["filename"] == "source.mp3"
    assert body["status"] == "queued"
    assert body["duration"] == pytest.approx(1.0, abs=0.01)
    assert submitted == [body["id"]]
    store = client.app.state.store
    assert store.source_path(store.get(body["id"])).is_file()
    assert not list((client.app.state.settings.data_dir / "tmp").glob("url-*"))


def test_url_job_rejects_bad_link(client):
    response = client.post("/api/jobs/url", json={"url": "ftp://example.com/a"})
    assert response.status_code == 400


def test_url_job_reports_download_failure(client, monkeypatch):
    def fail(*args, **kwargs):
        raise download.DownloadError("yt-dlp failed: Video unavailable")

    monkeypatch.setattr(download, "download_audio", fail)

    response = client.post("/api/jobs/url", json={"url": "https://youtu.be/gone"})
    assert response.status_code == 502
    assert "Video unavailable" in response.json()["detail"]
    assert client.get("/api/jobs").json() == []
