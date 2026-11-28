from __future__ import annotations

import pytest

from backline.schemas import Job
from backline.store import JobNotFound, JobStore


def test_create_save_list_delete(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create("Song", "htdemucs", ".mp3")

    assert store.get(job.id).title == "Song"
    assert [j.id for j in store.list()] == [job.id]

    job.progress = 0.5
    store.save(job)
    assert store.get(job.id).progress == 0.5

    assert store.delete(job.id) is True
    assert store.list() == []
    with pytest.raises(JobNotFound):
        store.get(job.id)


def test_rejects_path_traversal(tmp_path):
    store = JobStore(tmp_path / "jobs")
    with pytest.raises(JobNotFound):
        store.get("../../etc/passwd")


def test_peaks_roundtrip(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create("Song", "htdemucs", ".wav")
    store.write_peaks(job.id, {"vocals": [0.1, 0.5]})
    assert store.read_peaks(job.id) == {"vocals": [0.1, 0.5]}


def test_missing_peaks_returns_empty(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create("Song", "htdemucs", ".wav")
    assert store.read_peaks(job.id) == {}


def test_job_json_is_atomic_and_valid(tmp_path):
    store = JobStore(tmp_path / "jobs")
    job = store.create("Song", "htdemucs", ".wav")
    payload = (store.job_dir(job.id) / "job.json").read_text()
    assert Job.model_validate_json(payload).id == job.id
