from __future__ import annotations

import json
from pathlib import Path

from .schemas import Job, utcnow

FORMAT = "backline.songbook"
VERSION = 1


def build_job_metadata(job: Job) -> dict:
    """Build the inline Songbook timing metadata for a separation job.

    Unlike ``build_metadata`` this does not belong to a rendered mix, so it
    has no ``audio`` filename. Songbook uses the same timing fields for live
    stem playback.
    """
    span = job.vocal_span
    return {
        "format": FORMAT,
        "version": VERSION,
        "title": job.title,
        "duration": round(float(job.duration or 0.0), 3),
        "vocalStart": None if span is None or span.start is None else round(span.start, 3),
        "vocalEnd": None if span is None or span.end is None else round(span.end, 3),
        "vocalConfidence": round(span.confidence, 3) if span else 0.0,
        "sampleRate": job.sample_rate,
        "model": job.model,
        "createdAt": utcnow().isoformat(),
    }


def build_metadata(job: Job, audio_path: Path) -> dict:
    """Build the sidecar Songbook reads next to a rendered backing track.

    ``duration`` is the exact rendered file duration in seconds.
    ``vocalStart``/``vocalEnd`` describe the original song's vocal span, so a
    backing track with the vocals muted still tells Songbook when the sung
    part begins and ends.
    """
    duration = job.duration
    if duration is None:
        from . import mixer

        duration, _ = mixer.probe_audio(audio_path)
    data = build_job_metadata(job)
    data["duration"] = round(float(duration or 0.0), 3)
    data["audio"] = audio_path.name
    return {
        "format": data["format"],
        "version": data["version"],
        "title": data["title"],
        "audio": data["audio"],
        "duration": data["duration"],
        "vocalStart": data["vocalStart"],
        "vocalEnd": data["vocalEnd"],
        "vocalConfidence": data["vocalConfidence"],
        "sampleRate": data["sampleRate"],
        "model": data["model"],
        "createdAt": data["createdAt"],
    }


def write_metadata(path: Path, job: Job, audio_path: Path) -> Path:
    data = build_metadata(job, audio_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
