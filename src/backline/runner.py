from __future__ import annotations

import logging
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import analysis, mixer, songbook, stems
from .config import Settings
from .schemas import Job, StemInfo, VocalSpanInfo, utcnow
from .separator import (
    STEM_LABELS,
    get_model_spec,
    resolve_device,
    separate_file,
)
from .store import JobNotFound, JobStore

logger = logging.getLogger(__name__)


class JobRunner:
    """Single-worker separation queue.

    One job at a time keeps memory predictable: Demucs can use several GB
    per process, and running two at once is never faster on a laptop.
    """

    def __init__(self, store: JobStore, settings: Settings):
        self.store = store
        self.settings = settings
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="backline-sep")
        self._lock = threading.Lock()
        self._queued: set[str] = set()

    def submit(self, job_id: str) -> None:
        with self._lock:
            if job_id in self._queued:
                return
            self._queued.add(job_id)
        self._pool.submit(self._run, job_id)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    # -- internals -----------------------------------------------------
    def _run(self, job_id: str) -> None:
        try:
            try:
                job = self.store.get(job_id)
            except JobNotFound:
                return

            device = resolve_device(self.settings.device)
            try:
                self._separate(job, device)
            except Exception as exc:
                if device == "mps":
                    logger.warning("MPS separation failed, retrying on CPU: %s", exc)
                    self._set_stage(job, "Apple GPU failed, retrying on CPU")
                    try:
                        self._separate(job, "cpu")
                        return
                    except Exception as exc2:
                        self._fail(job, exc2)
                        return
                self._fail(job, exc)
        finally:
            # Keep the id reserved for the whole run so a concurrent submit()
            # cannot queue the same job twice.
            with self._lock:
                self._queued.discard(job_id)

    def _separate(self, job: Job, device: str) -> None:
        spec = get_model_spec(job.model)
        source = self.store.source_path(job)

        job.status = "separating"
        job.started_at = utcnow()
        job.progress = 0.0
        job.error = None
        job.stems = []
        job.vocal_span = None
        job.stage = f"Loading {spec.label} model"
        self.store.save(job)

        def on_progress(fraction: float) -> None:
            job.progress = round(fraction, 4)
            self.store.save(job)

        def on_stage(message: str) -> None:
            self._set_stage(job, message)

        written = separate_file(
            source,
            self.store.stems_dir(job.id),
            job.model,
            device,
            on_progress=on_progress,
            on_stage=on_stage,
        )

        job.stage = "Analysing stems"
        job.progress = 1.0
        self.store.save(job)

        stems: list[StemInfo] = []
        peaks: dict[str, list[float]] = {}
        for name in spec.stems:
            path = written.get(name)
            if path is None:
                continue
            peak_db, rms_db = mixer.analyze(path)
            stems.append(
                StemInfo(
                    name=name,
                    label=STEM_LABELS.get(name, name.title()),
                    file=f"stems/{path.name}",
                    peak_db=peak_db,
                    rms_db=rms_db,
                )
            )
            peaks[name] = mixer.compute_peaks(path)

        if not stems:
            raise RuntimeError("Separation produced no stems")

        vocals = written.get("vocals")
        if vocals is not None:
            job.stage = "Finding vocal entry"
            job.progress = 1.0
            self.store.save(job)
            try:
                span = analysis.find_vocal_span(vocals)
                job.vocal_span = VocalSpanInfo(**span.as_dict())
            except Exception as exc:
                # Timing is a bonus; never fail an otherwise good separation.
                logger.warning("Vocal analysis failed for %s: %s", job.id, exc)
                job.vocal_span = None

        self.store.write_peaks(job.id, peaks)
        job.stems = stems
        job.status = "ready"
        job.stage = "Ready"
        job.completed_at = utcnow()
        job.error = None
        self.store.save(job)
        logger.info("Job %s ready with %d stems", job.id, len(stems))

    def _set_stage(self, job: Job, message: str) -> None:
        job.stage = message
        self.store.save(job)

    def _fail(self, job: Job, exc: Exception) -> None:
        logger.error("Job %s failed: %s", job.id, exc)
        logger.debug("%s", traceback.format_exc())
        job.status = "error"
        job.stage = "Failed"
        job.progress = 0.0
        job.error = f"{type(exc).__name__}: {exc}"
        self.store.save(job)

    # -- retry ---------------------------------------------------------
    def retry(self, job_id: str) -> Job:
        job = self.store.get(job_id)
        stems = self.store.stems_dir(job_id)
        if stems.exists():
            for child in stems.iterdir():
                if child.is_file():
                    child.unlink()
        job.status = "queued"
        job.progress = 0.0
        job.stage = "Queued"
        job.error = None
        job.stems = []
        job.vocal_span = None
        job.completed_at = None
        self.store.save(job)
        self.submit(job_id)
        return job

    def _ensure_vocal_span(self, job: Job) -> None:
        """Backfill timing for jobs separated before vocal analysis existed."""
        if job.vocal_span is not None:
            return
        vocals = next((stem for stem in job.stems if stem.name == "vocals"), None)
        if vocals is None:
            return
        path = self.store.job_dir(job.id) / vocals.file
        if not path.is_file():
            return
        try:
            span = analysis.find_vocal_span(path)
        except Exception as exc:
            logger.warning("Vocal analysis failed for %s: %s", job.id, exc)
            return
        job.vocal_span = VocalSpanInfo(**span.as_dict())
        self.store.save(job)

    def prepare_export(
        self,
        job: Job,
        gains: dict[str, float],
        muted: list[str],
        fmt: str,
        normalize: bool,
        export_stems: bool = False,
    ) -> tuple[Path, Path, Path | None]:
        stem_paths = {
            stem.name: self.store.job_dir(job.id) / stem.file for stem in job.stems
        }
        if not stem_paths:
            raise ValueError("Job has no stems to export")
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        unique = uuid.uuid4().hex[:6]
        target = self.store.exports_dir(job.id) / f"backing-{stamp}-{unique}.{fmt}"
        audio = mixer.render_mix(
            stem_paths,
            target,
            gains=gains,
            muted=muted,
            fmt=fmt,
            normalize=normalize,
        )
        self._ensure_vocal_span(job)
        metadata = songbook.write_metadata(audio.with_suffix(".json"), job, audio)
        manifest: Path | None = None
        if export_stems:
            manifest, _ = stems.export_stem_bundle(
                self.store.exports_dir(job.id),
                job,
                stem_paths,
                gains,
                muted,
                metadata_filename=metadata.name,
                # Keep this export's stem files apart from earlier exports'
                # bundles, which live in the same exports folder.
                prefix=f"{target.stem}-",
            )
        return audio, metadata, manifest
