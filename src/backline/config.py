from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# First-party Songbook deployments on Cloudflare Pages (from Songbook's
# environments.json). Allowing them by default lets the hosted dev/prod app
# use a running local Backline without extra flags.
HOSTED_SONGBOOK_ORIGINS = (
    "https://dev.krakow-ukulele.pages.dev",
    "https://krakow-ukulele.pages.dev",
    "https://app-songbook.pages.dev",
    "https://songbook-3m7.pages.dev",
)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_origins(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    origins = []
    for part in raw.split(","):
        origin = part.strip().rstrip("/")
        if origin and origin not in origins:
            origins.append(origin)
    return tuple(origins)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    device: str | None
    default_model: str
    max_upload_mb: int
    open_browser: bool = True
    batch_dir: Path | None = None
    allowed_origins: tuple[str, ...] = ()

    @classmethod
    def load(cls) -> "Settings":
        raw_dir = os.environ.get("BACKLINE_DATA_DIR")
        data_dir = Path(raw_dir).expanduser() if raw_dir else PROJECT_ROOT / "data"
        device = os.environ.get("BACKLINE_DEVICE") or None
        raw_batch = os.environ.get("BACKLINE_BATCH_DIR")
        return cls(
            data_dir=data_dir,
            host=os.environ.get("BACKLINE_HOST", "127.0.0.1"),
            port=_env_int("BACKLINE_PORT", 8765),
            device=device,
            default_model=os.environ.get("BACKLINE_MODEL", "htdemucs_6s"),
            max_upload_mb=_env_int("BACKLINE_MAX_UPLOAD_MB", 300),
            open_browser=os.environ.get("BACKLINE_NO_BROWSER") != "1",
            batch_dir=Path(raw_batch).expanduser() if raw_batch else None,
            allowed_origins=_env_origins("BACKLINE_ALLOWED_ORIGINS"),
        )

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def batches_dir(self) -> Path:
        return self.data_dir / "batches"

    @property
    def default_batch_dir(self) -> Path:
        return self.batch_dir or (self.data_dir / "batch")
