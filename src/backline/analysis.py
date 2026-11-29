from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

# Vocal activity is measured in short frames. A 10 ms hop is fine enough to
# catch a pickup note while keeping the analysis array small (~24k values for a
# four-minute song).
HOP_SECONDS = 0.01
FRAME_SECONDS = 0.02
BLOCK_FRAMES = 1_048_576
MIN_ACTIVE_SECONDS = 0.12
MAX_GAP_SECONDS = 0.35
PRE_ROLL_SECONDS = 0.12
POST_ROLL_SECONDS = 0.08
ABSOLUTE_FLOOR_DB = -60.0


@dataclass(frozen=True)
class VocalSpan:
    start: float | None
    end: float | None
    confidence: float
    threshold_db: float

    def as_dict(self) -> dict[str, float | None]:
        return {
            "start": None if self.start is None else round(self.start, 3),
            "end": None if self.end is None else round(self.end, 3),
            "confidence": round(self.confidence, 3),
            "threshold_db": round(self.threshold_db, 2),
        }


def _rms_db(path: Path) -> tuple[np.ndarray, int, float]:
    """Return a frame-level dBFS envelope, sample rate and duration.

    The file is streamed so a long track never has to be held in memory as
    float64. Frame starts stay aligned across block boundaries because the
    frame length is exactly two hops.
    """
    with sf.SoundFile(str(path)) as handle:
        rate = handle.samplerate
        duration = handle.frames / rate if rate else 0.0
        hop = max(1, int(rate * HOP_SECONDS))
        frame = hop * 2
        carry = np.empty(0, dtype=np.float32)
        chunks: list[np.ndarray] = []

        while True:
            block = handle.read(BLOCK_FRAMES, dtype="float32", always_2d=True)
            if block.size == 0:
                break
            mono = block.mean(axis=1, dtype=np.float32)
            if carry.size:
                mono = np.concatenate((carry, mono))
            if mono.size < frame:
                carry = mono
                continue

            starts = np.arange(0, mono.size - frame + 1, hop, dtype=np.int64)
            square = np.square(mono, dtype=np.float64)
            cumulative = np.concatenate(([0.0], np.cumsum(square)))
            energy = cumulative[starts + frame] - cumulative[starts]
            chunks.append(np.sqrt(energy / frame))

            consumed = int(starts[-1]) + frame
            carry = mono[consumed:]

        if not chunks:
            return np.empty(0, dtype=np.float64), rate, duration
        rms = np.concatenate(chunks)
        db = 20.0 * np.log10(np.maximum(rms, 1e-9))
        return db, rate, duration


def _close_gaps(mask: np.ndarray, max_gap: int) -> np.ndarray:
    """Fill silent runs shorter than ``max_gap`` frames between active runs."""
    if max_gap <= 0 or not mask.any():
        return mask
    out = mask.copy()
    i = 0
    n = len(out)
    while i < n:
        if out[i]:
            i += 1
            continue
        j = i
        while j < n and not out[j]:
            j += 1
        if i > 0 and j < n and (j - i) <= max_gap:
            out[i:j] = True
        i = j
    return out


def _drop_short(mask: np.ndarray, min_length: int) -> np.ndarray:
    """Remove active runs shorter than ``min_length`` frames."""
    if min_length <= 1 or not mask.any():
        return mask
    out = mask.copy()
    i = 0
    n = len(out)
    while i < n:
        if not out[i]:
            i += 1
            continue
        j = i
        while j < n and out[j]:
            j += 1
        if (j - i) < min_length:
            out[i:j] = False
        i = j
    return out


def find_vocal_span(path: Path) -> VocalSpan:
    """Find the first and last clearly active part of a vocals stem.

    Demucs leaves some bleed in the vocals stem, so a fixed threshold is not
    reliable. The threshold is placed relative to the loud vocal passages
    (95th percentile) and the stem's own noise floor (20th percentile), then
    short blips are removed and short gaps are bridged. Silence returns nulls
    rather than a bogus 0-second span.
    """
    db, _rate, duration = _rms_db(path)
    if db.size == 0:
        return VocalSpan(None, None, 0.0, ABSOLUTE_FLOOR_DB)

    loud = float(np.percentile(db, 95))
    quiet = float(np.percentile(db, 20))
    threshold = max(ABSOLUTE_FLOOR_DB, quiet + 6.0, loud - 22.0)
    active = db > threshold
    active = _close_gaps(active, int(round(MAX_GAP_SECONDS / HOP_SECONDS)))
    active = _drop_short(active, int(round(MIN_ACTIVE_SECONDS / HOP_SECONDS)))

    indices = np.flatnonzero(active)
    if indices.size == 0:
        return VocalSpan(None, None, 0.0, threshold)

    start = max(0.0, float(indices[0]) * HOP_SECONDS - PRE_ROLL_SECONDS)
    end = min(
        duration,
        float(indices[-1] + 1) * HOP_SECONDS + POST_ROLL_SECONDS,
    )
    # A span that is only a fraction of a frame is not usable for timing.
    if end <= start:
        return VocalSpan(None, None, 0.0, threshold)

    confidence = float(np.clip((loud - quiet) / 24.0, 0.0, 1.0))
    return VocalSpan(start, end, confidence, threshold)
