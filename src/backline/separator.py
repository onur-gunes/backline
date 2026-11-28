from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

STEM_LABELS = {
    "vocals": "Vocals",
    "drums": "Drums",
    "bass": "Bass",
    "other": "Other",
    "guitar": "Guitar",
    "piano": "Piano",
}


@dataclass(frozen=True)
class ModelSpec:
    key: str
    label: str
    description: str
    stems: tuple[str, ...]
    speed: str
    quality: str
    recommended: bool = False


MODELS: dict[str, ModelSpec] = {
    "htdemucs_6s": ModelSpec(
        key="htdemucs_6s",
        label="6 stems (piano + guitar)",
        description=(
            "Adds guitar and piano to the standard four stems. The only mainstream "
            "open model that separates piano, but expect bleed on dense mixes."
        ),
        stems=("vocals", "drums", "bass", "other", "guitar", "piano"),
        speed="fast",
        quality="experimental piano/guitar",
        recommended=True,
    ),
    "htdemucs_ft": ModelSpec(
        key="htdemucs_ft",
        label="4 stems, best quality",
        description=(
            "Fine-tuned Hybrid Transformer Demucs. Best vocal and bass quality, "
            "but roughly 4x slower than the baseline."
        ),
        stems=("vocals", "drums", "bass", "other"),
        speed="slow",
        quality="best 4-stem",
    ),
    "htdemucs": ModelSpec(
        key="htdemucs",
        label="4 stems, fast",
        description="The standard Hybrid Transformer Demucs baseline. A good first pass.",
        stems=("vocals", "drums", "bass", "other"),
        speed="fast",
        quality="good",
    ),
}

DEFAULT_MODEL = "htdemucs_6s"


def get_model_spec(key: str) -> ModelSpec:
    try:
        return MODELS[key]
    except KeyError:
        raise ValueError(f"Unknown model {key!r}") from None


def resolve_device(preferred: str | None = None) -> str:
    """Pick the fastest available torch device, unless the user pinned one."""
    if preferred:
        return preferred
    try:
        import torch
    except Exception:  # pragma: no cover - torch is a hard dependency in practice
        return "cpu"
    try:
        if torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda"
    except Exception:
        pass
    return "cpu"


def device_label(device: str) -> str:
    return {
        "mps": "Apple GPU (MPS)",
        "cuda": "NVIDIA GPU (CUDA)",
        "cpu": "CPU",
    }.get(device, device)


ProgressCallback = Callable[[float], None]
StageCallback = Callable[[str], None]


def separate_file(
    source: Path,
    out_dir: Path,
    model: str,
    device: str,
    on_progress: ProgressCallback | None = None,
    on_stage: StageCallback | None = None,
) -> dict[str, Path]:
    """Split ``source`` into stems, writing 24-bit FLAC files into ``out_dir``.

    Returns a mapping of stem name to file path.
    """
    import numpy as np
    import soundfile as sf

    spec = get_model_spec(model)
    out_dir.mkdir(parents=True, exist_ok=True)

    if on_stage:
        on_stage(f"Loading {spec.label} model")

    from demucs.api import Separator

    last_reported = -1.0

    def _callback(data: dict) -> None:
        nonlocal last_reported
        if on_progress is None:
            return
        total = data.get("audio_length") or 0
        offset = data.get("segment_offset") or 0
        if not total:
            return
        fraction = min(0.99, max(0.0, offset / total))
        if fraction - last_reported >= 0.01:
            last_reported = fraction
            on_progress(fraction)

    separator = Separator(
        model=model,
        device=device,
        shifts=1,
        overlap=0.25,
        split=True,
        progress=False,
        callback=_callback,
    )

    if on_stage:
        on_stage(f"Separating on {device_label(device)}")
    logger.info("Separating %s with %s on %s", source.name, model, device)

    _origin, separated = separator.separate_audio_file(source)

    written: dict[str, Path] = {}
    for stem_name in spec.stems:
        tensor = separated.get(stem_name)
        if tensor is None:
            logger.warning("Model %s did not return stem %s", model, stem_name)
            continue
        audio = tensor.detach().cpu().numpy()
        if audio.ndim == 1:
            audio = audio[None, :]
        # (channels, samples) -> (samples, channels)
        audio = np.ascontiguousarray(audio.T, dtype=np.float32)
        path = out_dir / f"{stem_name}.flac"
        sf.write(path, audio, separator.samplerate, subtype="PCM_24")
        written[stem_name] = path

    if on_progress:
        on_progress(1.0)
    return written
