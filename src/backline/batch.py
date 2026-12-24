from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable, Mapping

from . import mixer, stems
from .runner import JobRunner
from .schemas import Batch, Job
from .store import BatchStore, JobStore

logger = logging.getLogger(__name__)

# Quick mixes applied to every song in a batch. ``muted`` lists stems to drop;
# ``keep`` lists the only stems to keep. A preset is resolved per job, so it
# works with both the four- and six-stem models.
PRESETS: dict[str, dict] = {
    "instrumental": {"label": "Remove vocals", "muted": ["vocals"], "keep": None},
    "no-vocals-guitar": {
        "label": "Remove vocals + guitar",
        "muted": ["vocals", "guitar"],
        "keep": None,
    },
    "no-guitar": {"label": "Remove guitar", "muted": ["guitar"], "keep": None},
    "rhythm": {"label": "Drums + bass", "muted": [], "keep": ["drums", "bass"]},
    "all": {"label": "Full mix", "muted": [], "keep": None},
}

CUSTOM_PRESET = "custom"


def preset_keys() -> list[str]:
    return list(PRESETS)


def mix_label(preset: str | None) -> str:
    """Filename-friendly name for the mix used by a batch."""
    if preset == CUSTOM_PRESET or preset not in PRESETS:
        return "Custom mix"
    return PRESETS[preset]["label"].replace("+", "and")


def describe_mix(
    gains: Mapping[str, float] | None,
    muted: Iterable[str] | None,
    stems: Iterable[str],
) -> str:
    """Name the mix behind explicit levels, reusing a preset label when it matches.

    The single-song mixer sends raw gains and mutes rather than a preset key, so
    an export is labelled after the preset whose stem selection it reproduces,
    or "Custom mix" when a level was changed by hand.
    """
    names = list(dict.fromkeys(stems))
    muted_set = {name for name in (muted or []) if name in names}
    adjusted = any(
        name in names and abs(float(value) - 1.0) > 1e-6
        for name, value in (gains or {}).items()
    )
    if not adjusted:
        for key, spec in PRESETS.items():
            if spec.get("keep"):
                expected = {name for name in names if name not in spec["keep"]}
            else:
                expected = {name for name in spec.get("muted", []) if name in names}
            if expected == muted_set:
                return mix_label(key)
    return "Custom mix"


def resolve_mix(
    preset: str | None,
    stems: Iterable[str],
    gains: Mapping[str, float] | None = None,
    muted: Iterable[str] | None = None,
) -> tuple[dict[str, float], list[str]]:
    """Turn a preset (or explicit levels) into gains/mutes for one job's stems."""
    names = list(dict.fromkeys(stems))
    clean_gains = {
        name: float(value) for name, value in (gains or {}).items() if name in names
    }
    spec = PRESETS.get(preset or "")
    if spec is not None:
        if spec.get("keep"):
            clean_muted = [name for name in names if name not in spec["keep"]]
        else:
            clean_muted = [name for name in spec.get("muted", []) if name in names]
    else:
        clean_muted = [name for name in (muted or []) if name in names]

    if names and set(clean_muted) >= set(names):
        raise ValueError("The selected mix mutes every stem; keep at least one.")
    return clean_gains, clean_muted


def _unique_path(directory: Path, base: str, suffix: str) -> Path:
    """Pick a filename that does not clobber an earlier song in the same folder."""
    candidate = directory / f"{base}{suffix}"
    index = 2
    while candidate.exists():
        candidate = directory / f"{base} ({index}){suffix}"
        index += 1
    return candidate


def _unique_dir(directory: Path, base: str) -> Path:
    """Create a per-song folder, adding a number when the name is taken."""
    candidate = directory / base
    index = 2
    while candidate.exists():
        candidate = directory / f"{base} ({index})"
        index += 1
    candidate.mkdir(parents=True)
    return candidate


def _folder_name(title: str) -> str:
    """The song title as a folder name, without the export suffix."""
    return mixer.safe_filename(title).removesuffix(" - backing")


class BatchRunner:
    """Process batches one at a time, one song at a time.

    Separation is delegated to the existing single-worker :class:`JobRunner`.
    After each song is ready, the batch renders the selected mix and copies the
    audio plus Songbook metadata into the batch's output folder.
    """

    def __init__(
        self,
        batch_store: BatchStore,
        job_store: JobStore,
        job_runner: JobRunner,
        poll_seconds: float = 0.75,
    ):
        self.batch_store = batch_store
        self.job_store = job_store
        self.job_runner = job_runner
        self.poll_seconds = poll_seconds
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backline-batch")
        self._lock = threading.Lock()
        self._queued: set[str] = set()
        self._stop = threading.Event()

    def submit(self, batch_id: str) -> None:
        with self._lock:
            if batch_id in self._queued:
                return
            self._queued.add(batch_id)
        self._pool.submit(self._run, batch_id)

    def shutdown(self) -> None:
        self._stop.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- internals -----------------------------------------------------
    def _run(self, batch_id: str) -> None:
        try:
            batch = self.batch_store.get(batch_id)
        except Exception:
            return
        finally:
            with self._lock:
                self._queued.discard(batch_id)

        batch.status = "running"
        batch.error = None
        self.batch_store.save(batch)
        try:
            output_dir = Path(batch.output_dir).expanduser()
            output_dir.mkdir(parents=True, exist_ok=True)
            for index, item in enumerate(batch.items):
                if self._stop.is_set():
                    return
                if item.status == "done":
                    continue
                self._process_item(batch, index, output_dir)
            batch.status = "done"
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Batch %s failed", batch_id)
            batch.status = "error"
            batch.error = f"{type(exc).__name__}: {exc}"
        self.batch_store.save(batch)

    def _process_item(self, batch: Batch, index: int, output_dir: Path) -> None:
        item = batch.items[index]
        job = self.job_store.maybe_get(item.job_id)
        if job is None:
            self._fail_item(batch, item, "Job not found")
            return

        if job.status in ("queued", "separating"):
            if job.status == "queued":
                self.job_runner.submit(job.id)
            item.status = "separating"
            item.stage = job.stage or "Queued"
            self.batch_store.save(batch)
            job = self._wait_for_job(batch, item)
            if job is None:
                return
        if job.status != "ready":
            self._fail_item(batch, item, job.error or "Separation failed")
            self._discard_job(job)
            return

        item.status = "exporting"
        item.stage = "Rendering mix"
        item.progress = 1.0
        self.batch_store.save(batch)
        try:
            gains, muted = resolve_mix(
                batch.preset,
                (stem.name for stem in job.stems),
                batch.gains,
                batch.muted,
            )
            # The batch folder gets its own bundle below, so skip the one in
            # the job's exports folder to avoid exporting every stem twice.
            audio, metadata, _manifest = self.job_runner.prepare_export(
                job, gains, muted, batch.format, batch.normalize, False
            )
            label = mix_label(batch.preset)
            folder = _unique_dir(output_dir, _folder_name(job.title))
            audio_target = _unique_path(
                folder,
                mixer.safe_filename(job.title, f"backing ({label})"),
                audio.suffix,
            )
            metadata_target = _unique_path(
                folder,
                mixer.safe_filename(job.title, f"songbook ({label})"),
                ".json",
            )
            shutil.copy2(audio, audio_target)
            # Point the sidecar at the name it will actually have in the folder,
            # not the internal render filename.
            metadata_data = json.loads(metadata.read_text(encoding="utf-8"))
            metadata_data["audio"] = audio_target.name
            metadata_target.write_text(
                json.dumps(metadata_data, indent=2) + "\n", encoding="utf-8"
            )
            item.status = "done"
            item.stage = "Done"
            item.error = None
            item.audio_filename = audio_target.relative_to(output_dir).as_posix()
            item.metadata_filename = metadata_target.relative_to(output_dir).as_posix()
            item.size_bytes = audio_target.stat().st_size
            if batch.stems:
                stem_paths = {
                    stem.name: self.job_store.job_dir(job.id) / stem.file
                    for stem in job.stems
                }
                manifest_path, _ = stems.export_stem_bundle(
                    folder,
                    job,
                    stem_paths,
                    gains,
                    muted,
                    metadata_filename=metadata_target.name,
                )
                item.stems_filename = manifest_path.relative_to(output_dir).as_posix()
        except Exception as exc:
            self._fail_item(batch, item, f"{type(exc).__name__}: {exc}")
            self._discard_job(job)
            return
        self.batch_store.save(batch)
        self._discard_job(job)

    def _discard_job(self, job: Job) -> None:
        """Remove a temporary batch upload once its mix has been saved."""
        if not job.ephemeral:
            return
        try:
            self.job_store.delete(job.id)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Could not remove temporary job %s: %s", job.id, exc)

    def _wait_for_job(self, batch: Batch, item) -> Job | None:
        while not self._stop.is_set():
            job = self.job_store.maybe_get(item.job_id)
            if job is None:
                self._fail_item(batch, item, "Job disappeared")
                return None
            if job.status in ("ready", "error"):
                return job
            item.status = "separating"
            item.stage = job.stage or "Separating"
            item.progress = job.progress
            self.batch_store.save(batch)
            time.sleep(self.poll_seconds)
        return None

    def _fail_item(self, batch: Batch, item, message: str) -> None:
        item.status = "error"
        item.stage = "Failed"
        item.error = message
        logger.warning("Batch item %s failed: %s", item.job_id, message)
        self.batch_store.save(batch)
