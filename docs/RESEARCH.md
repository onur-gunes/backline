# Open-source stem separation: survey and design notes

Research date: November 2026. This document records what already exists, what
Backline borrows, and where the quality ceiling sits for the feature we care
about — *"give me just piano, bass and drums"*.

## The short version

| Project | What it is | Licence | Fit for Backline |
| --- | --- | --- | --- |
| [Demucs v4](https://github.com/adefossez/demucs) | Hybrid Transformer Demucs, 4 stems + a 6-stem variant with guitar/piano | MIT (code) | **Chosen engine.** Fast, embeddable, Apple Silicon support, only mainstream model with a piano stem. |
| [audio-separator](https://github.com/nomadkaraoke/python-audio-separator) | Python wrapper around the UVR model zoo (MDX, MDXC, VR, Demucs) | MIT | Best path for a future "high quality vocals" tier. |
| [UVR / Ultimate Vocal Remover](https://github.com/Anjok07/ultimatevocalremovergui) | Desktop GUI + the largest collection of community models | MIT | Reference model zoo; not embeddable as a library. |
| [BS-RoFormer](https://github.com/lucidrains/BS-RoFormer) / [Mel-Band RoFormer](https://github.com/KimberleyJensen/Mel-Band-Roformer-Vocal-Model) | SOTA vocal/instrumental separation (SDX23 winner family) | MIT implementations, per-model weights | Future vocal chain: RoFormer for vocals, Demucs for the rest. |
| [Music-Source-Separation-Training](https://github.com/ZFTurbo/Music-Source-Separation-Training) | Training + inference repo behind many released checkpoints (SCNet, BS-RoFormer, MDX23C) | MIT | Candidate second engine for ensemble/quality tiers. |
| [Spleeter](https://github.com/deezer/spleeter) | Deezer's TensorFlow U-Net, 2/4/5 stems | MIT | Historically important, now a quality step behind. |
| [Open-Unmix](https://github.com/sigsep/open-unmix-pytorch) | PyTorch reference implementation (BiLSTM masks) | MIT | Research baseline, not competitive on quality. |
| [Banquet](https://github.com/kuielab/banquet) | Query-based separation beyond four stems | MIT | Interesting for future "give me strings/brass" requests, research-grade. |
| [MVSEP](https://mvsep.com), [Moises](https://moises.ai), LALAL.AI | Hosted separation services | proprietary | Out of scope: Backline is local-first. |

## Quality numbers worth knowing

Signal-to-distortion ratio (SDR, dB, higher is better) on MUSDB18-HQ. Numbers
from the 2026 StemSplit benchmark and the Demucs paper; protocols differ
slightly, so treat them as a ranking rather than exact truth.

| Model | Vocals | Drums | Bass | Other | Notes |
| --- | --- | --- | --- | --- | --- |
| `htdemucs_ft` | 9.19 | 10.11 | 10.38 | 6.34 | Best all-round 4-stem; ~4× slower than baseline |
| `mdx_extra_q` | 9.04 | 11.49 | 11.42 | 7.67 | Strongest bass/drums; older MDX ensemble |
| `htdemucs` | 8.53 | 10.01 | 9.78 | 6.42 | Default 4-stem baseline |
| `htdemucs_6s` | 8.66 | 9.54 | 9.11 | 5.74* | Adds guitar + piano; *"other" shrinks because those move out |
| BS-RoFormer (vocals) | ~12.3–12.9 | — | — | ~18 (instrumental) | Two-stem only; SOTA vocals |
| Mel-Band RoFormer (vocals) | ~12.6 | — | — | — | Two-stem only |

## What this means for "leave piano, bass and drums"

1. **Piano is the weak link.** `htdemucs_6s` is the only widely used open model
   that emits a piano stem, and its authors describe the piano output as
   "not working great", with bleed and artifacts. Guitar is better but still
   approximate. Our UI says this explicitly instead of pretending otherwise.
2. **Strings are not a stem in any mainstream open model.** Orchestral strings
   end up in `other` (or partially in `piano`/`guitar` on the 6-stem model).
   A future version could chain a specialised model over the `other` stem, but
   there is no off-the-shelf, reliable "strings" model today.
3. **Bass and drums are the reliable part.** Both 4-stem models do well here,
   and `htdemucs_ft`/`mdx_extra_q` are the best open options.
4. **A two-pass chain beats a single model for vocals.** Run a RoFormer-class
   vocal split first, then Demucs on the instrumental to get drums/bass/other.
   This is the standard recipe in the UVR community and is on our roadmap.

## Why Demucs for the MVP

- **Runs locally on Apple Silicon.** Demucs v4 supports the PyTorch MPS backend;
  a 4-minute track takes roughly 1–3 minutes on an M-series laptop, and the app
  falls back to CPU automatically if an MPS op fails.
- **Single pip install, small API surface.** `demucs.api.Separator` gives us
  progress callbacks and stem tensors without shelling out or parsing stdout.
- **6-stem variant matches the product goal.** Muting vocals, guitar and piano
  from a 6-stem split is exactly the "leave piano + bass + drums" workflow.
- **MIT code, active-ish maintenance.** The original Meta repository is
  archived; the maintained fork is `adefossez/demucs`, which shipped v4.1.0 in
  July 2026 with modern packaging and Hugging Face-hosted weights. Model
  weights are distributed separately from the MIT code — check their terms
  before commercial use.

## Architecture choices

- **Separation in-process, one job at a time.** A single background worker keeps
  memory predictable (Demucs can use several GB) and avoids two models fighting
  for the GPU. Jobs are filesystem-backed (`data/jobs/<id>/job.json`), so the
  library survives restarts and interrupted jobs are requeued.
- **Stems stored as 24-bit FLAC.** Lossless like WAV at roughly half the size;
  browsers decode FLAC natively via `decodeAudioData`, so playback is still
  sample-accurate and fully client-side.
- **Mixdown server-side, block by block.** Export applies per-stem gain/mute,
  sums in 1M-frame blocks (so long tracks do not blow up RAM), normalises peak
  to −1 dBFS, and writes 24-bit WAV or 320 kbps MP3 via ffmpeg.
- **Live mixing in the browser with Web Audio.** Every stem is an
  `AudioBufferSourceNode` started at the same `AudioContext` timestamp, so
  mute/solo/volume changes are instant and never drift. The original mix can be
  A/B'd in the same graph.

## Roadmap

1. **Quality tiers** — pluggable engine: Demucs fast / Demucs fine-tuned /
   RoFormer vocal chain. `audio-separator` is the shortest path to the model zoo.
2. **Ensembles** — average two or three models per stem (typically +0.3–0.8 dB).
3. **Stem cleanup** — denoise/de-reverb options, residual-stem inspection.
4. **Practice tools** — tempo and key detection, transpose, count-in, click
   track, loop regions, speed control.
5. **Export presets** — "karaoke", "drums + bass", "piano only", plus zip of all
   stems and a saved project file.
6. **Optional remote mode** — same API, GPU worker elsewhere, for long batch jobs.

## Sources

- Demucs (maintained fork): <https://github.com/adefossez/demucs>
- Demucs paper: Rouard, Massa, Défossez, *Hybrid Transformers for Music Source
  Separation* (2022), <https://arxiv.org/abs/2111.03600>
- StemSplit 2026 benchmark: <https://huggingface.co/datasets/StemSplitio/stem-separation-benchmark-2026>
- python-audio-separator: <https://github.com/nomadkaraoke/python-audio-separator>
- BS-RoFormer: <https://arxiv.org/abs/2309.02612>
- Mel-Band RoFormer: <https://arxiv.org/abs/2310.01809>
- Banquet: <https://arxiv.org/abs/2406.18747>
- Open-Unmix: <https://github.com/sigsep/open-unmix-pytorch>
- Spleeter: <https://github.com/deezer/spleeter>
