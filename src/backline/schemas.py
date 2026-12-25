from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

JobStatus = Literal["queued", "separating", "ready", "error"]
BatchStatus = Literal["queued", "running", "done", "error"]
BatchItemStatus = Literal["queued", "separating", "exporting", "done", "error"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StemInfo(BaseModel):
    name: str
    label: str
    file: str
    peak_db: float
    rms_db: float


class ExportInfo(BaseModel):
    id: str
    file: str
    filename: str
    format: str
    created_at: datetime = Field(default_factory=utcnow)
    size_bytes: int
    muted: list[str] = Field(default_factory=list)
    gains: dict[str, float] = Field(default_factory=dict)
    metadata_file: str | None = None
    metadata_filename: str | None = None
    stems_file: str | None = None
    stems_filename: str | None = None


class VocalSpanInfo(BaseModel):
    """First and last clearly vocal part of the original song."""

    start: float | None = None
    end: float | None = None
    confidence: float = 0.0
    threshold_db: float | None = None


class Job(BaseModel):
    id: str
    filename: str
    title: str
    model: str
    status: JobStatus = "queued"
    progress: float = 0.0
    stage: str = "Queued"
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    duration: float | None = None
    sample_rate: int | None = None
    vocal_span: VocalSpanInfo | None = None
    stems: list[StemInfo] = Field(default_factory=list)
    exports: list[ExportInfo] = Field(default_factory=list)
    # Batch uploads are temporary: the source and stems are deleted once the
    # mix has been saved to the batch output folder.
    ephemeral: bool = False


class UrlJobRequest(BaseModel):
    url: str
    model: str = ""


class ExportRequest(BaseModel):
    gains: dict[str, float] = Field(default_factory=dict)
    muted: list[str] = Field(default_factory=list)
    format: Literal["wav", "mp3"] = "wav"
    normalize: bool = True
    stems: bool = False


class BatchItem(BaseModel):
    job_id: str
    title: str
    status: BatchItemStatus = "queued"
    stage: str = "Queued"
    progress: float = 0.0
    error: str | None = None
    audio_filename: str | None = None
    metadata_filename: str | None = None
    stems_filename: str | None = None
    size_bytes: int | None = None


class Batch(BaseModel):
    id: str
    status: BatchStatus = "queued"
    created_at: datetime = Field(default_factory=utcnow)
    model: str | None = None
    preset: str = "instrumental"
    gains: dict[str, float] = Field(default_factory=dict)
    muted: list[str] = Field(default_factory=list)
    format: Literal["wav", "mp3"] = "wav"
    normalize: bool = True
    stems: bool = False
    output_dir: str
    items: list[BatchItem] = Field(default_factory=list)
    error: str | None = None


class BatchRequest(BaseModel):
    job_ids: list[str]
    preset: str = "instrumental"
    gains: dict[str, float] = Field(default_factory=dict)
    muted: list[str] = Field(default_factory=list)
    format: Literal["wav", "mp3"] = "wav"
    normalize: bool = True
    stems: bool = False
    output_dir: str = ""


class PresetInfo(BaseModel):
    key: str
    label: str


class BatchDefaults(BaseModel):
    output_dir: str
    presets: list[PresetInfo]


class ModelInfo(BaseModel):
    key: str
    label: str
    description: str
    stems: list[str]
    speed: str
    quality: str
    recommended: bool = False


class HealthInfo(BaseModel):
    status: str
    version: str
    device: str
    default_model: str
    capabilities: list[str] = Field(default_factory=lambda: ["songbook-plugin"])
    pluginApi: int = 1
