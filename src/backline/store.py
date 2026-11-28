from __future__ import annotations

import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path

from .schemas import Job, utcnow

JOB_ID_RE = re.compile(r"^[a-f0-9]{32}$")


class JobNotFound(KeyError):
    pass


class JobStore:
    """Filesystem-backed job store: one directory per job, atomic JSON writes."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # -- paths ---------------------------------------------------------
    def job_dir(self, job_id: str) -> Path:
        if not JOB_ID_RE.match(job_id):
            raise JobNotFound(job_id)
        return self.root / job_id

    def source_path(self, job: Job) -> Path:
        return self.job_dir(job.id) / job.filename

    def stems_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "stems"

    def exports_dir(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "exports"

    def peaks_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "peaks.json"

    # -- lifecycle -----------------------------------------------------
    def create(self, title: str, model: str, suffix: str) -> Job:
        job_id = uuid.uuid4().hex
        job = Job(
            id=job_id,
            filename=f"source{suffix}",
            title=title,
            model=model,
            created_at=utcnow(),
        )
        with self._lock:
            self.job_dir(job_id).mkdir(parents=True, exist_ok=False)
            self.stems_dir(job_id).mkdir()
            self.exports_dir(job_id).mkdir()
            self.save(job)
        return job

    def save(self, job: Job) -> None:
        with self._lock:
            directory = self.job_dir(job.id)
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / "job.json"
            tmp = directory / f".job.{uuid.uuid4().hex}.tmp"
            tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp, target)

    def get(self, job_id: str) -> Job:
        with self._lock:
            path = self.job_dir(job_id) / "job.json"
            if not path.is_file():
                raise JobNotFound(job_id)
            return Job.model_validate_json(path.read_text(encoding="utf-8"))

    def maybe_get(self, job_id: str) -> Job | None:
        try:
            return self.get(job_id)
        except JobNotFound:
            return None

    def list(self) -> list[Job]:
        with self._lock:
            jobs: list[Job] = []
            for entry in self.root.iterdir():
                if not entry.is_dir() or not JOB_ID_RE.match(entry.name):
                    continue
                try:
                    jobs.append(self.get(entry.name))
                except (JobNotFound, ValueError):
                    continue
            jobs.sort(key=lambda job: job.created_at, reverse=True)
            return jobs

    def delete(self, job_id: str) -> bool:
        with self._lock:
            directory = self.job_dir(job_id)
            if not directory.exists():
                return False
            shutil.rmtree(directory)
            return True

    # -- peaks ---------------------------------------------------------
    def write_peaks(self, job_id: str, peaks: dict[str, list[float]]) -> None:
        with self._lock:
            self.peaks_path(job_id).write_text(json.dumps(peaks), encoding="utf-8")

    def read_peaks(self, job_id: str) -> dict[str, list[float]]:
        path = self.peaks_path(job_id)
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
