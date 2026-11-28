from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    device: str | None
    default_model: str
    max_upload_mb: int
    open_browser: bool = True

    @classmethod
    def load(cls) -> "Settings":
        raw_dir = os.environ.get("BACKLINE_DATA_DIR")
        data_dir = Path(raw_dir).expanduser() if raw_dir else PROJECT_ROOT / "data"
        device = os.environ.get("BACKLINE_DEVICE") or None
        return cls(
            data_dir=data_dir,
            host=os.environ.get("BACKLINE_HOST", "127.0.0.1"),
            port=_env_int("BACKLINE_PORT", 8765),
            device=device,
            default_model=os.environ.get("BACKLINE_MODEL", "htdemucs_6s"),
            max_upload_mb=_env_int("BACKLINE_MAX_UPLOAD_MB", 300),
            open_browser=os.environ.get("BACKLINE_NO_BROWSER") != "1",
        )

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"
