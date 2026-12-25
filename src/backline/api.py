from __future__ import annotations

import json
import logging
import mimetypes
import shutil
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware

from . import __version__
from . import download, mixer
from . import songbook, stems as stems_module
from .batch import CUSTOM_PRESET, PRESETS, BatchRunner, describe_mix
from .config import HOSTED_SONGBOOK_ORIGINS, Settings
from .runner import JobRunner
from .schemas import (
    Batch,
    BatchDefaults,
    BatchItem,
    BatchRequest,
    ExportInfo,
    ExportRequest,
    HealthInfo,
    Job,
    ModelInfo,
    PresetInfo,
    UrlJobRequest,
    utcnow,
)
from .separator import (
    MODELS,
    get_model_spec,
    device_label,
    resolve_device,
)
from .store import BatchStore, JobNotFound, JobStore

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
        batch_store = BatchStore(settings.batches_dir)
        batch_runner = BatchRunner(batch_store, store, runner)
        app.state.store = store
        app.state.runner = runner
        app.state.batch_store = batch_store
        app.state.batch_runner = batch_runner
        app.state.settings = settings
        # Requeue anything that was interrupted by a previous shutdown.
        for job in reversed(store.list()):
            # Oldest first, matching batch order, so a resumed batch is not
            # stuck behind work queued by a newer one.
            if job.status in ("queued", "separating"):
                job.status = "queued"
                job.stage = "Queued"
                job.progress = 0.0
                store.save(job)
                runner.submit(job.id)
        for batch in reversed(batch_store.list()):
            # Oldest first: resume the batch that was interrupted rather than
            # letting a newer one jump the queue after a restart.
            if batch.status in ("queued", "running"):
                batch.status = "queued"
                batch.error = None
                batch_store.save(batch)
                batch_runner.submit(batch.id)
        try:
            yield
        finally:
            batch_runner.shutdown()
            runner.shutdown()

    app = FastAPI(title="Backline", version=__version__, lifespan=lifespan)
    allowed_origins = list(HOSTED_SONGBOOK_ORIGINS)
    for origin in settings.allowed_origins:
        normalized = origin.strip().rstrip("/")
        if normalized and normalized not in allowed_origins:
            allowed_origins.append(normalized)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        # Songbook is also commonly served from any loopback port. Other
        # hosted or phone origins need an explicit entry in
        # BACKLINE_ALLOWED_ORIGINS or --allow-origin.
        allow_origin_regex=(
            r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?"
        ),
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=[
            "Content-Length",
            "Content-Range",
            "Accept-Ranges",
            "Content-Disposition",
            "Content-Type",
        ],
        allow_credentials=False,
        allow_private_network=True,
        max_age=600,
    )

    def store_of(request: Request) -> JobStore:
        return request.app.state.store

    def runner_of(request: Request) -> JobRunner:
        return request.app.state.runner

    def batch_store_of(request: Request) -> BatchStore:
        return request.app.state.batch_store

    def batch_runner_of(request: Request) -> BatchRunner:
        return request.app.state.batch_runner

    async def save_upload(
        file: UploadFile, model: str, store: JobStore, ephemeral: bool = False
    ) -> Job:
        """Validate, stream and register one uploaded source file."""
        filename = file.filename or "upload"
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file type {suffix or '(none)'}. "
                f"Try mp3, wav, flac, ogg, m4a or aiff.",
            )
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
        except BaseException:
            store.delete(job.id)
            raise

        # Probing shells out to ffprobe for formats libsndfile cannot read
        # (m4a, aac, wma). Keep that off the event loop: a large batch would
        # otherwise freeze every other request, including the UI's polling.
        duration, sample_rate = await run_in_threadpool(mixer.probe_audio, destination)
        job.duration = duration
        job.sample_rate = sample_rate
        job.stage = "Queued"
        job.ephemeral = ephemeral
        store.save(job)
        return job

    def build_batch(
        jobs: list[Job],
        output_dir: str,
        preset: str,
        gains: dict[str, float],
        muted: list[str],
        fmt: str,
        normalize: bool,
        stems: bool = False,
        model: str | None = None,
    ) -> Batch:
        if preset not in PRESETS and preset != CUSTOM_PRESET:
            raise HTTPException(status_code=400, detail=f"Unknown mix preset {preset!r}")
        target = Path(output_dir).expanduser() if output_dir.strip() else settings.default_batch_dir
        return Batch(
            id=uuid.uuid4().hex,
            model=model,
            preset=preset,
            gains=gains,
            muted=muted,
            format=fmt,
            normalize=normalize,
            stems=stems,
            output_dir=str(target),
            items=[BatchItem(job_id=job.id, title=job.title) for job in jobs],
        )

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
        return [job for job in store_of(request).list() if not job.ephemeral]

    @app.get("/api/jobs/{job_id}", response_model=Job)
    def get_job(job_id: str, request: Request) -> Job:
        return _get_job(store_of(request), job_id)

    @app.post("/api/jobs", response_model=Job, status_code=201)
    async def create_job(
        request: Request,
        file: UploadFile = File(...),
        model: str = Form(default=""),
    ) -> Job:
        model = model or settings.default_model
        if model not in MODELS:
            raise HTTPException(status_code=400, detail=f"Unknown model {model!r}")
        job = await save_upload(file, model, store_of(request))
        runner_of(request).submit(job.id)
        return job

    @app.post("/api/jobs/url", response_model=Job, status_code=201)
    async def create_job_from_url(payload: UrlJobRequest, request: Request) -> Job:
        model = payload.model or settings.default_model
        if model not in MODELS:
            raise HTTPException(status_code=400, detail=f"Unknown model {model!r}")
        try:
            url = download.validate_url(payload.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        store = store_of(request)
        tmp_root = settings.data_dir / "tmp"
        tmp_root.mkdir(parents=True, exist_ok=True)
        work_dir = tmp_root / f"url-{uuid.uuid4().hex}"
        try:
            try:
                downloaded = await run_in_threadpool(
                    download.download_audio, url, work_dir
                )
            except download.DownloadError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

            limit = settings.max_upload_mb * 1024 * 1024
            if downloaded.stat().st_size > limit:
                raise HTTPException(
                    status_code=413,
                    detail=f"File is larger than {settings.max_upload_mb} MB",
                )

            title = downloaded.stem.strip() or "Untitled"
            job = store.create(
                title=title, model=model, suffix=downloaded.suffix.lower()
            )
            try:
                shutil.move(str(downloaded), store.source_path(job))
                duration, sample_rate = await run_in_threadpool(
                    mixer.probe_audio, store.source_path(job)
                )
            except BaseException:
                store.delete(job.id)
                raise

            job.duration = duration
            job.sample_rate = sample_rate
            job.stage = "Queued"
            store.save(job)
            runner_of(request).submit(job.id)
            return job
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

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

    # -- batches -------------------------------------------------------
    @app.get("/api/batches/defaults", response_model=BatchDefaults)
    def batch_defaults() -> BatchDefaults:
        return BatchDefaults(
            output_dir=str(settings.default_batch_dir),
            presets=[
                PresetInfo(key=key, label=value["label"])
                for key, value in PRESETS.items()
            ],
        )

    @app.get("/api/batches", response_model=list[Batch])
    def list_batches(request: Request) -> list[Batch]:
        return batch_store_of(request).list()

    @app.post("/api/batches", response_model=Batch, status_code=201)
    def create_batch(payload: BatchRequest, request: Request) -> Batch:
        store = store_of(request)
        if not payload.job_ids:
            raise HTTPException(status_code=400, detail="Add at least one song")
        jobs = [_get_job(store, job_id) for job_id in payload.job_ids]
        batch = build_batch(
            jobs,
            payload.output_dir,
            payload.preset,
            payload.gains,
            payload.muted,
            payload.format,
            payload.normalize,
            payload.stems,
        )
        batch_store_of(request).save(batch)
        batch_runner_of(request).submit(batch.id)
        return batch

    @app.post("/api/batches/upload", response_model=Batch, status_code=201)
    async def create_batch_upload(
        request: Request,
        files: list[UploadFile] = File(...),
        model: str = Form(default=""),
        preset: str = Form(default="instrumental"),
        gains: str = Form(default="{}"),
        muted: str = Form(default="[]"),
        format: str = Form(default="wav"),
        normalize: bool = Form(default=True),
        stems: bool = Form(default=False),
        output_dir: str = Form(default=""),
    ) -> Batch:
        store = store_of(request)
        model = model or settings.default_model
        if model not in MODELS:
            raise HTTPException(status_code=400, detail=f"Unknown model {model!r}")
        if not files:
            raise HTTPException(status_code=400, detail="Add at least one song")
        if format not in ("wav", "mp3"):
            raise HTTPException(status_code=400, detail=f"Unknown format {format!r}")
        if preset not in PRESETS and preset != CUSTOM_PRESET:
            raise HTTPException(status_code=400, detail=f"Unknown mix preset {preset!r}")
        try:
            gain_map = {str(k): float(v) for k, v in json.loads(gains or "{}").items()}
            muted_list = [str(name) for name in json.loads(muted or "[]")]
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=400, detail="Invalid mix levels") from None

        jobs: list[Job] = []
        try:
            for file in files:
                jobs.append(await save_upload(file, model, store, ephemeral=True))
        except BaseException:
            for job in jobs:
                store.delete(job.id)
            raise

        batch = build_batch(
            jobs,
            output_dir,
            preset,
            gain_map,
            muted_list,
            format,
            normalize,
            stems,
            model=model,
        )
        batch_store_of(request).save(batch)
        for job in jobs:
            runner_of(request).submit(job.id)
        batch_runner_of(request).submit(batch.id)
        return batch

    @app.get("/api/batches/{batch_id}", response_model=Batch)
    def get_batch(batch_id: str, request: Request) -> Batch:
        return _get_batch(batch_store_of(request), batch_id)

    @app.delete("/api/batches/{batch_id}", status_code=204)
    def delete_batch(batch_id: str, request: Request) -> None:
        batch_store = batch_store_of(request)
        _get_batch(batch_store, batch_id)
        batch_store.delete(batch_id)

    @app.get("/api/batches/{batch_id}/items/{index}/audio")
    def download_batch_audio(
        batch_id: str, index: int, request: Request
    ) -> FileResponse:
        batch = _get_batch(batch_store_of(request), batch_id)
        item = _batch_item(batch, index)
        if not item.audio_filename:
            raise HTTPException(status_code=404, detail="Audio file missing")
        path = Path(batch.output_dir).expanduser() / item.audio_filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Audio file missing")
        media_type = "audio/mpeg" if batch.format == "mp3" else "audio/wav"
        return FileResponse(
            path, media_type=media_type, filename=Path(item.audio_filename).name
        )

    @app.get("/api/batches/{batch_id}/items/{index}/metadata")
    def download_batch_metadata(
        batch_id: str, index: int, request: Request
    ) -> FileResponse:
        batch = _get_batch(batch_store_of(request), batch_id)
        item = _batch_item(batch, index)
        if not item.metadata_filename:
            raise HTTPException(status_code=404, detail="Metadata file missing")
        path = Path(batch.output_dir).expanduser() / item.metadata_filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Metadata file missing")
        return FileResponse(
            path,
            media_type="application/json",
            filename=Path(item.metadata_filename).name,
        )

    @app.get("/api/batches/{batch_id}/items/{index}/stems")
    def download_batch_stems(
        batch_id: str, index: int, request: Request
    ) -> FileResponse:
        batch = _get_batch(batch_store_of(request), batch_id)
        item = _batch_item(batch, index)
        if not item.stems_filename:
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        path = Path(batch.output_dir).expanduser() / item.stems_filename
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        return FileResponse(
            path,
            media_type="application/json",
            filename=Path(item.stems_filename).name,
        )

    @app.get("/api/batches/{batch_id}/zip")
    def download_batch_zip(batch_id: str, request: Request) -> FileResponse:
        batch = _get_batch(batch_store_of(request), batch_id)
        output_dir = Path(batch.output_dir).expanduser()
        tmp_dir = settings.data_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        zip_path = tmp_dir / f"batch-{batch.id}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in batch.items:
                if item.status != "done":
                    continue
                names = [item.audio_filename, item.metadata_filename]
                if batch.stems and item.stems_filename:
                    names.append(item.stems_filename)
                for name in names:
                    if not name:
                        continue
                    source = output_dir / name
                    if source.is_file():
                        archive.write(source, arcname=name)
                    # Also add the per-stem WAVs referenced by the manifest,
                    # kept next to it in the same per-song folder.
                    if name == item.stems_filename and source.is_file():
                        try:
                            manifest = json.loads(source.read_text(encoding="utf-8"))
                        except (OSError, ValueError):
                            continue
                        manifest_dir = source.parent
                        for stem in manifest.get("stems", []):
                            stem_audio = manifest_dir / stem.get("audio", "")
                            if stem_audio.is_file():
                                archive.write(
                                    stem_audio, arcname=stem_audio.relative_to(output_dir)
                                )
        stamp = batch.created_at.strftime("%Y%m%d-%H%M")
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=f"backline-batch-{stamp}.zip",
            background=BackgroundTask(zip_path.unlink, missing_ok=True),
        )

    # -- audio ---------------------------------------------------------
    @app.get("/api/jobs/{job_id}/stems")
    def get_job_stems(job_id: str, request: Request) -> dict:
        store = store_of(request)
        job = _get_job(store, job_id)
        if job.status != "ready":
            raise HTTPException(status_code=409, detail="Job is not ready")
        if not job.stems:
            raise HTTPException(status_code=409, detail="Job has no stems")
        return stems_module.build_job_manifest(job)

    @app.get("/api/jobs/{job_id}/metadata")
    def get_job_metadata(job_id: str, request: Request) -> dict:
        store = store_of(request)
        job = _get_job(store, job_id)
        return songbook.build_job_metadata(job)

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

        label = describe_mix(gains, muted, valid)

        try:
            path, metadata_path, manifest_path = runner_of(request).prepare_export(
                job,
                gains,
                muted,
                payload.format,
                payload.normalize,
                payload.stems,
                label,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        # The files on disk already carry the song name and sit in a per-song
        # folder, so the download names, the sidecar's "audio" value and the
        # manifest's "metadata" value all match what that folder contains.
        job_dir = store.job_dir(job_id)
        export = ExportInfo(
            id=path.stem,
            file=path.relative_to(job_dir).as_posix(),
            filename=path.name,
            format=payload.format,
            created_at=utcnow(),
            size_bytes=path.stat().st_size,
            muted=muted,
            gains={name: round(gain, 3) for name, gain in gains.items()},
            metadata_file=metadata_path.relative_to(job_dir).as_posix(),
            metadata_filename=metadata_path.name,
        )
        if manifest_path is not None:
            export.stems_file = manifest_path.relative_to(job_dir).as_posix()
            export.stems_filename = manifest_path.name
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

    @app.get("/api/jobs/{job_id}/exports/{export_id}/stems")
    def download_stems_manifest(
        job_id: str, export_id: str, request: Request
    ) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        export = next((e for e in job.exports if e.id == export_id), None)
        if export is None:
            raise HTTPException(status_code=404, detail="Export not found")
        if not export.stems_file:
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        path = store.job_dir(job_id) / export.stems_file
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        return FileResponse(
            path,
            media_type="application/json",
            filename=export.stems_filename or f"{export.id}.stems.json",
        )

    @app.get("/api/jobs/{job_id}/exports/{export_id}/stems/{stem_name}")
    def download_stem_audio(
        job_id: str, export_id: str, stem_name: str, request: Request
    ) -> FileResponse:
        store = store_of(request)
        job = _get_job(store, job_id)
        export = next((e for e in job.exports if e.id == export_id), None)
        if export is None:
            raise HTTPException(status_code=404, detail="Export not found")
        if not export.stems_file:
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        path = store.job_dir(job_id) / export.stems_file
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Stems manifest missing")
        # Verify the stem is listed in the manifest before serving it.
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(status_code=404, detail="Stems manifest missing") from None
        stem = next((s for s in manifest.get("stems", []) if s.get("id") == stem_name), None)
        if stem is None:
            raise HTTPException(status_code=404, detail="Stem not found")
        audio_path = path.parent / stem["audio"]
        if not audio_path.is_file():
            raise HTTPException(status_code=404, detail="Stem audio missing")
        return FileResponse(audio_path, media_type="audio/wav", filename=stem["audio"])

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


def _get_batch(store: BatchStore, batch_id: str) -> Batch:
    try:
        return store.get(batch_id)
    except (JobNotFound, ValueError):
        raise HTTPException(status_code=404, detail="Batch not found") from None


def _batch_item(batch: Batch, index: int) -> BatchItem:
    if index < 0 or index >= len(batch.items):
        raise HTTPException(status_code=404, detail="Batch item not found")
    item = batch.items[index]
    if item.status != "done":
        raise HTTPException(status_code=409, detail="Batch item is not ready")
    return item


app = create_app()
