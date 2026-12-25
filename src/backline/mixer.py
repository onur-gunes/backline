from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Iterable, Mapping

import numpy as np
import soundfile as sf

BLOCK_FRAMES = 1_048_576
TARGET_PEAK_DB = -1.0
MAX_BOOST = 8.0


def probe_audio(path: Path) -> tuple[float | None, int | None]:
    """Return (duration_seconds, sample_rate) using soundfile, then ffprobe."""
    try:
        info = sf.info(str(path))
        return float(info.frames) / info.samplerate, info.samplerate
    except Exception:
        pass
    try:
        out = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=sample_rate", "-of", "json", str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        data = json.loads(out.stdout or "{}")
        duration = data.get("format", {}).get("duration")
        streams = data.get("streams") or [{}]
        rate = streams[0].get("sample_rate")
        return (
            float(duration) if duration is not None else None,
            int(rate) if rate is not None else None,
        )
    except Exception:
        return None, None


def analyze(path: Path) -> tuple[float, float]:
    """Return (peak_db, rms_db) for a stem file."""
    peak = 0.0
    square_sum = 0.0
    count = 0
    with sf.SoundFile(str(path)) as handle:
        while True:
            block = handle.read(BLOCK_FRAMES, dtype="float32", always_2d=True)
            if block.size == 0:
                break
            peak = max(peak, float(np.max(np.abs(block))))
            square_sum += float(np.sum(np.square(block, dtype=np.float64)))
            count += block.size
    rms = math.sqrt(square_sum / count) if count else 0.0
    return _to_db(peak), _to_db(rms)


def _to_db(value: float) -> float:
    return round(20.0 * math.log10(value), 2) if value > 1e-9 else -120.0


def compute_peaks(path: Path, buckets: int = 720) -> list[float]:
    """Downsample a waveform to a normalized peak envelope for drawing."""
    with sf.SoundFile(str(path)) as handle:
        frames = handle.frames
        if frames == 0:
            return []
        step = max(1, frames // buckets)
        envelope: list[float] = []
        while True:
            block = handle.read(step, dtype="float32", always_2d=True)
            if block.size == 0:
                break
            envelope.append(float(np.max(np.abs(block))))
    largest = max(envelope) if envelope else 0.0
    if largest <= 0:
        return [0.0] * len(envelope)
    return [round(value / largest, 4) for value in envelope]


def _open_stems(paths: Mapping[str, Path]) -> tuple[dict[str, sf.SoundFile], int, int]:
    handles: dict[str, sf.SoundFile] = {}
    frames = None
    channels = None
    try:
        for name, path in paths.items():
            handle = sf.SoundFile(str(path))
            handles[name] = handle
            frames = handle.frames if frames is None else min(frames, handle.frames)
            channels = handle.channels if channels is None else max(channels, handle.channels)
        return handles, int(frames or 0), int(channels or 2)
    except Exception:
        for handle in handles.values():
            handle.close()
        raise


def _accumulate(
    handles: Mapping[str, sf.SoundFile],
    gains: Mapping[str, float],
    mix: np.ndarray,
    count: int,
    scale: float = 1.0,
) -> None:
    """Add one block of every stem into ``mix``, in place."""
    channels = mix.shape[1]
    for name, handle in handles.items():
        block = handle.read(count, dtype="float32", always_2d=True)
        if block.size == 0:
            continue
        gain = float(gains.get(name, 1.0)) * scale
        if block.shape[1] == channels:
            mix += block * gain
        elif block.shape[1] == 1:
            mix += block * gain
        else:
            mix[:, : block.shape[1]] += block * gain


def render_mix(
    stems: Mapping[str, Path],
    out_path: Path,
    gains: Mapping[str, float] | None = None,
    muted: Iterable[str] = (),
    fmt: str = "wav",
    normalize: bool = True,
) -> Path:
    """Sum stems into a single file, applying per-stem gain and mutes."""
    gains = gains or {}
    muted = set(muted)
    active = {name: path for name, path in stems.items() if name not in muted}
    if not active:
        raise ValueError("Every stem is muted, nothing to render")

    handles, frames, channels = _open_stems(active)
    try:
        if frames == 0:
            raise ValueError("Stems are empty")

        scale = 1.0
        if normalize:
            peak = 0.0
            remaining = frames
            while remaining > 0:
                count = min(BLOCK_FRAMES, remaining)
                mix = np.zeros((count, channels), dtype=np.float32)
                _accumulate(handles, gains, mix, count)
                peak = max(peak, float(np.max(np.abs(mix))))
                remaining -= count
            if peak > 1e-9:
                scale = min(MAX_BOOST, (10 ** (TARGET_PEAK_DB / 20.0)) / peak)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        wav_target = out_path if fmt == "wav" else out_path.with_suffix(".tmp.wav")

        with sf.SoundFile(
            str(wav_target),
            mode="w",
            samplerate=handles[next(iter(handles))].samplerate,
            channels=channels,
            subtype="PCM_24",
        ) as out:
            for name, handle in handles.items():
                handle.seek(0)
            remaining = frames
            while remaining > 0:
                count = min(BLOCK_FRAMES, remaining)
                mix = np.zeros((count, channels), dtype=np.float32)
                _accumulate(handles, gains, mix, count, scale)
                np.clip(mix, -1.0, 1.0, out=mix)
                out.write(mix)
                remaining -= count
    finally:
        for handle in handles.values():
            handle.close()

    if fmt == "mp3":
        _encode_mp3(wav_target, out_path)
        wav_target.unlink(missing_ok=True)
    return out_path


def _encode_mp3(source: Path, target: Path) -> None:
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required for MP3 export")
    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
            "-codec:a", "libmp3lame", "-b:a", "320k", str(target),
        ],
        check=True,
        timeout=600,
    )


def safe_filename(title: str, suffix: str = "backing") -> str:
    keep = [c if c.isalnum() or c in " -_()&'" else " " for c in title]
    cleaned = " ".join("".join(keep).split()).strip(" .")
    return f"{cleaned or 'Track'} - {suffix}"


def folder_name(title: str) -> str:
    """The song title as a folder name, without the export suffix."""
    return safe_filename(title).removesuffix(" - backing")
