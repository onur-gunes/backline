from __future__ import annotations

import json
from pathlib import Path

import soundfile as sf

from .schemas import Job, StemInfo
from .separator import STEM_LABELS
from .songbook import build_job_metadata

FORMAT = "backline.stems"
VERSION = 1
MAX_STEMS = 32


def stem_audio_name(stem_name: str, prefix: str = "") -> str:
    """Return the WAV filename a stem gets inside the bundle."""
    return f"{prefix}{stem_name}.wav"


def build_manifest(
    job: Job,
    stems: list[StemInfo],
    gains: dict[str, float],
    muted: list[str],
    metadata_filename: str | None = None,
    prefix: str = "",
) -> dict:
    """Build the backline.stems manifest describing a stem bundle.

    Each stem entry needs ``id`` and ``audio``; ``label`` defaults to the id,
    ``role`` is the stem name, ``gain`` defaults to 1 and ``muted`` is only
    present when relevant. ``prefix`` matches the prefix of the WAV files so
    the names stay in sync with ``stem_audio_name``.
    """
    muted_set = set(muted)
    entries: list[dict] = []
    for stem in stems:
        if len(entries) >= MAX_STEMS:
            break
        entry: dict = {
            "id": stem.name,
            "label": STEM_LABELS.get(stem.name, stem.name.title()),
            "role": stem.name,
            "audio": stem_audio_name(stem.name, prefix),
            "gain": round(float(gains.get(stem.name, 1.0)), 3),
        }
        if stem.name in muted_set:
            entry["muted"] = True
        entries.append(entry)
    return {
        "format": FORMAT,
        "version": VERSION,
        "title": job.title,
        "metadata": metadata_filename,
        "stems": entries,
    }


def build_job_manifest(job: Job) -> dict:
    """Build the live Songbook manifest for a ready job's stems.

    The manifest keeps the on-disk ``backline.stems`` shape, but ``audio``
    entries are relative to ``/api/jobs/{job_id}/`` (for example
    ``audio/vocals``), so Songbook can validate them with its normal relative
    path rules and fetch each stem from the job audio endpoint. Timing
    metadata is inline rather than a sidecar filename.
    """
    entries: list[dict] = []
    for stem in job.stems:
        if len(entries) >= MAX_STEMS:
            break
        entries.append({
            "id": stem.name,
            "label": stem.label or STEM_LABELS.get(stem.name, stem.name.title()),
            "role": stem.name,
            "audio": f"audio/{stem.name}",
            "gain": 1.0,
        })
    return {
        "format": FORMAT,
        "version": VERSION,
        "title": job.title,
        "metadata": build_job_metadata(job),
        "stems": entries,
    }


def write_manifest(path: Path, data: dict) -> Path:
    """Write the manifest JSON to ``path`` and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def export_stem_bundle(
    output_dir: Path,
    job: Job,
    stem_paths: dict[str, Path],
    gains: dict[str, float],
    muted: list[str],
    metadata_filename: str | None = None,
    prefix: str = "",
    manifest_name: str | None = None,
) -> tuple[Path, list[Path]]:
    """Copy each separated stem as WAV next to a backline.stems manifest.

    ``output_dir`` is the folder that will hold the manifest and the per-stem
    audio files. ``stem_paths`` maps each stem name to its separated file on
    disk (typically ``job_dir / stem.file``). ``prefix`` goes in front of every
    written filename, so several bundles can share one folder without
    overwriting each other. ``manifest_name`` sets the manifest's own filename;
    it defaults to ``{prefix}backline.stems.json``.

    Returns ``(manifest_path, [stem_wav_paths])``.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    available: list[StemInfo] = []
    written: list[Path] = []
    for stem in job.stems:
        if len(available) >= MAX_STEMS:
            break
        source = stem_paths.get(stem.name)
        if source is None or not source.is_file():
            continue
        target = output_dir / stem_audio_name(stem.name, prefix)
        data, rate = sf.read(str(source), always_2d=True)
        sf.write(str(target), data, rate, subtype="PCM_16")
        available.append(stem)
        written.append(target)
    if not written:
        raise ValueError("Job has no stem audio to export")
    manifest = build_manifest(job, available, gains, muted, metadata_filename, prefix)
    manifest_path = output_dir / (manifest_name or f"{prefix}backline.stems.json")
    write_manifest(manifest_path, manifest)
    return manifest_path, written
