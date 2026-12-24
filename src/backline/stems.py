from __future__ import annotations

import json
from pathlib import Path

import soundfile as sf

from .schemas import Job, StemInfo
from .separator import STEM_LABELS

FORMAT = "backline.stems"
VERSION = 1
MAX_STEMS = 32


def build_manifest(
    job: Job,
    stems: list[StemInfo],
    gains: dict[str, float],
    muted: list[str],
    metadata_filename: str | None = None,
) -> dict:
    """Build the backline.stems manifest describing a stem bundle.

    Each stem entry needs ``id`` and ``audio``; ``label`` defaults to the id,
    ``role`` is the stem name, ``gain`` defaults to 1 and ``muted``/``solo`` are
    only present when relevant.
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
            "audio": f"{stem.name}.wav",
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
) -> tuple[Path, list[Path]]:
    """Copy each separated stem as WAV next to a backline.stems manifest.

    ``output_dir`` is the folder that will hold the manifest and the per-stem
    audio files. ``stem_paths`` maps each stem name to its separated file on
    disk (typically ``job_dir / stem.file``).

    Returns ``(manifest_path, [stem_wav_paths])``.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    muted_set = set(muted)
    entries: list[dict] = []
    written: list[Path] = []
    for stem in job.stems:
        if len(entries) >= MAX_STEMS:
            break
        source = stem_paths.get(stem.name)
        if source is None or not source.is_file():
            continue
        target = output_dir / f"{stem.name}.wav"
        data, rate = sf.read(str(source), always_2d=True)
        sf.write(str(target), data, rate, subtype="PCM_16")
        entry: dict = {
            "id": stem.name,
            "label": STEM_LABELS.get(stem.name, stem.name.title()),
            "role": stem.name,
            "audio": target.name,
            "gain": round(float(gains.get(stem.name, 1.0)), 3),
        }
        if stem.name in muted_set:
            entry["muted"] = True
        entries.append(entry)
        written.append(target)
    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "title": job.title,
        "metadata": metadata_filename,
        "stems": entries,
    }
    manifest_path = output_dir / "backline.stems.json"
    write_manifest(manifest_path, manifest)
    return manifest_path, written
