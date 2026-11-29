from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from . import mixer
from .config import Settings
from .runner import JobRunner
from .schemas import (
    ExportInfo,
    ExportRequest,
    HealthInfo,
    Job,
    ModelInfo,
    utcnow,
)
from .separator import (
    MODELS,
    get_model_spec,
    device_label,
    resolve_device,
)
from .store import JobNotFound, JobStore

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus",
    ".m4a", ".aac", ".aiff", ".aif", ".wma",
}

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        store = JobStore(settings.jobs_dir)
        runner = JobRunner(store, settings)
        app.state.store = store
        app.state.runner = runner
        app.state.settings = settings
        # Requeue anything that was interrupted by a previous shutdown.
        for job in store.list():
            if job.status in ("queued", "separating"):
                job.status = "queued"
                job.stage = "Queued"
                job.progress = 0.0
                store.save(job)
                runner.submit(job.id)
        try:
            yield
        finally:
            runner.shutdown()

    app = FastAPI(title="Backline", version=__version__, lifespan=lifespan)

    def store_of(request: Request) -> JobStore:
        return request.app.state.store

    def runner_of(request: Request) -> JobRunner:
        return request.app.state.runner

    # -- meta ----------------------------------------------------------
    @app.get("/api/health", response_model=HealthInfo)
    def health() -> HealthInfo:
        device = resolve_device(settings.device)
        return HealthInfo(
            status="ok",
            version=__version__,
            device=device_label(device),
            default_model=settings.default_model,
        )

    @app.get("/api/models", response_model=list[ModelInfo])
    def models() -> list[ModelInfo]:
        return [
            ModelInfo(
                key=spec.key,
                label=spec.label,
                description=spec.description,
                stems=list(spec.stems),
                speed=spec.speed,
                quality=spec.quality,
                recommended=spec.key == settings.default_model,
            )
            for spec in MODELS.values()
        ]

    # -- jobs ----------------------------------------------------------
    @app.get("/api/jobs", response_model=list[Job])
    def list_jobs(request: Request) -> list[Job]:
        return store_of(request).list()

    @app.get("/api/jobs/{job_id}", response_model=Job)
    def get_job(job_id: str, request: Request) -> Job:
        return _get_job(store_of(request), job_id)

    @app.post("/api/jobs", response_model=Job, status_code=201)
    async def create_job(
        request: Request,
        file: UploadFile = File(...),
        model: str = Form(default=""),
    ) -> Job:
        store = store_of(request)
        filename = file.filename or "upload"
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file type {suffix or '(none)'}. "
                f"Try mp3, wav, flac, ogg, m4a or aiff.",
            )
        model = model or settings.default_model
        if model not in MODELS:
            raise HTTPException(status_code=400, detail=f"Unknown model {model!r}")

        title = Path(filename).stem.strip() or "Untitled"
        job = store.create(title=title, model=model, suffix=suffix)
        destination = store.source_path(job)
        limit = settings.max_upload_mb * 1024 * 1024
        size = 0
        try:
            with destination.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(
                            status_code=413,
                            detail=f"File is larger than {settings.max_upload_mb} MB",
                        )
                    out.write(chunk)
        except HTTPException:
            store.delete(job.id)
            raise
        except Exception:
            store.delete(job.id)
            raise

        duration, sample_rate = mixer.probe_audio(destination)
        job.duration = duration
        job.sample_rate = sample_rate
        job.stage = "Queued"
        store.save(job)
        runner_of(request).submit(job.id)
        return job

    @app.post("/api/jobs/{job_id}/retry", response_model=Job)
    def retry_job(job_id: str, request: Request) -> Job:
        store = store_of(request)
        job = _get_job(store, job_id)
        if job.status in ("queued", "separating"):
            raise HTTPException(status_code=409, detail="Job is already running")
        return runner_of(request).retry(job_id)

    @app.delete("/api/jobs/{job_id}", status_code=204)
    def delete_job(job_id: str, request: Request) -> None:
        store = store_of(request)
        job = _get_job(store, job_id)
        if job.status in ("queued", "separating"):
            raise HTTPException(status_code=409, detail="Job is still running")
        store.delete(job_id)

    # -- audio ---------------------------------------------------------
    @app.get("/api/jobs/{job_id}/audio/{stem_name}")
    def get_stem(job_id: str, stem_name: str, request: Request) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        stem = next((s for s in job.stems if s.name == stem_name), None)
        if stem is None:
            raise HTTPException(status_code=404, detail="Stem not found")
        path = store.job_dir(job_id) / stem.file
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Stem file missing")
        return FileResponse(path, media_type="audio/flac", filename=f"{stem.name}.flac")

    @app.get("/api/jobs/{job_id}/source")
    def get_source(job_id: str, request: Request) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        path = store.source_path(job)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Source file missing")
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(path, media_type=media_type)

    @app.get("/api/jobs/{job_id}/peaks")
    def get_peaks(job_id: str, request: Request) -> dict[str, list[float]]:
        store = store_of(request)
        _get_job(store, job_id)
        return store.read_peaks(job_id)

    # -- exports -------------------------------------------------------
    @app.post("/api/jobs/{job_id}/exports", response_model=ExportInfo, status_code=201)
    def create_export(job_id: str, payload: ExportRequest, request: Request) -> ExportInfo:
        store = store_of(request)
        job = _get_job(store, job_id)
        if job.status != "ready":
            raise HTTPException(status_code=409, detail="Job is not ready")

        valid = {stem.name for stem in job.stems}
        gains = {name: float(value) for name, value in payload.gains.items() if name in valid}
        muted = [name for name in payload.muted if name in valid]
        if set(muted) >= valid:
            raise HTTPException(status_code=400, detail="Unmute at least one stem")

        try:
            path, metadata_path = runner_of(request).prepare_export(
                job, gains, muted, payload.format, payload.normalize
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        export = ExportInfo(
            id=path.stem,
            file=f"exports/{path.name}",
            filename=f"{mixer.safe_filename(job.title)}.{payload.format}",
            format=payload.format,
            created_at=utcnow(),
            size_bytes=path.stat().st_size,
            muted=muted,
            gains={name: round(gain, 3) for name, gain in gains.items()},
            metadata_file=f"exports/{metadata_path.name}",
            metadata_filename=f"{mixer.safe_filename(job.title, 'songbook')}.json",
        )
        job = store.get(job_id)
        job.exports.insert(0, export)
        store.save(job)
        return export

    @app.get("/api/jobs/{job_id}/exports/{export_id}")
    def download_export(job_id: str, export_id: str, request: Request) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        export = next((e for e in job.exports if e.id == export_id), None)
        if export is None:
            raise HTTPException(status_code=404, detail="Export not found")
        path = store.job_dir(job_id) / export.file
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Export file missing")
        media_type = "audio/mpeg" if export.format == "mp3" else "audio/wav"
        return FileResponse(path, media_type=media_type, filename=export.filename)

    @app.get("/api/jobs/{job_id}/exports/{export_id}/metadata")
    def download_metadata(job_id: str, export_id: str, request: Request) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        export = next((e for e in job.exports if e.id == export_id), None)
        if export is None:
            raise HTTPException(status_code=404, detail="Export not found")
        if not export.metadata_file:
            raise HTTPException(status_code=404, detail="Metadata file missing")
        path = store.job_dir(job_id) / export.metadata_file
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Metadata file missing")
        return FileResponse(
            path,
            media_type="application/json",
            filename=export.metadata_filename or f"{export.id}.json",
        )

    # -- static --------------------------------------------------------
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

        @app.get("/favicon.svg", include_in_schema=False)
        def favicon() -> FileResponse:
            return FileResponse(STATIC_DIR / "favicon.svg")

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest() -> FileResponse:
            return FileResponse(
                STATIC_DIR / "manifest.webmanifest",
                media_type="application/manifest+json",
            )

        @app.get("/sw.js", include_in_schema=False)
        def service_worker() -> FileResponse:
            # Root scope so the worker can control the app at /, and no-cache so
            # a restarted server is not shadowed by a stale worker script.
            return FileResponse(
                STATIC_DIR / "sw.js",
                media_type="text/javascript",
                headers={
                    "Service-Worker-Allowed": "/",
                    "Cache-Control": "no-cache",
                },
            )

    return app


def _get_job(store: JobStore, job_id: str) -> Job:
    try:
        return store.get(job_id)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None


app = create_app()
