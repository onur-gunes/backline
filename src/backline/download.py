from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

YTDLP_TIMEOUT_SECONDS = 600


class DownloadError(RuntimeError):
    """yt-dlp could not fetch or convert the linked audio."""


def validate_url(url: str) -> str:
    """Return a stripped http(s) URL or raise ValueError for anything else."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Paste a link first")
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// links are supported")
    if any(character.isspace() for character in cleaned):
        raise ValueError("The link contains spaces")
    return cleaned


def download_audio(
    url: str,
    dest_dir: Path,
    timeout: int = YTDLP_TIMEOUT_SECONDS,
) -> Path:
    """Download the link as an MP3 with yt-dlp, saved into ``dest_dir``."""
    requested_url = validate_url(url)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    # Run yt-dlp inside an isolated folder so the title-based output template
    # cannot write anywhere else, then move the rendered MP3 into dest_dir.
    with tempfile.TemporaryDirectory(prefix="backline-ytdlp-") as tmp:
        work_dir = Path(tmp)
        command = [
            "yt-dlp",
            "--extract-audio",
            "--audio-format",
            "mp3",
            "-o",
            "%(title)s.%(ext)s",
            "--no-playlist",
            requested_url,
        ]
        try:
            result = subprocess.run(
                command,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise DownloadError(
                "yt-dlp was not found in PATH. Install it and try again."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise DownloadError(
                f"yt-dlp timed out after {timeout} seconds"
            ) from exc

        if result.returncode != 0:
            lines = (result.stderr or result.stdout or "").strip().splitlines()
            detail = lines[-1] if lines else f"exit code {result.returncode}"
            raise DownloadError(f"yt-dlp failed: {detail}")

        produced = sorted(
            work_dir.glob("*.mp3"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not produced:
            raise DownloadError("yt-dlp finished without producing an MP3 file")

        target = dest_dir / produced[0].name
        shutil.move(str(produced[0]), target)
        return target
