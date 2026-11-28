# Backline

Turn any song into a backing track.

**Project site:** <https://onur-gunes.github.io/backline/>

Backline is a local-first web app that splits an audio file into stems
(vocals, drums, bass, other — optionally guitar and piano), lets you mute
or rebalance them in the browser, and exports the result as a clean
backing track. Everything runs on your machine; nothing is uploaded.

![Backline's stem mixer](site/assets/screenshot.jpg)

> Status: early MVP. See [docs/RESEARCH.md](docs/RESEARCH.md) for the
> survey of open-source separation projects this is built on.

## Quick start

```bash
cd ~/Projects/backline
uv sync
uv run backline            # opens http://127.0.0.1:8765
```

First run downloads the Demucs model weights (a few hundred MB) to the
usual torch cache. Separation is CPU/MPS-bound: a 4-minute song takes
roughly 1–3 minutes on an M-series Mac.

## How it works

1. You upload a song (mp3, wav, flac, m4a, ogg…).
2. A background worker runs [Demucs](https://github.com/adefossez/demucs)
   to produce one WAV per stem.
3. The UI plays all stems in sync; mute/solo/volume change the mix live.
4. Export renders the mix server-side with ffmpeg/soundfile and hands you
   a WAV (or MP3) download.

## Models

| Model | Stems | Notes |
| --- | --- | --- |
| `htdemucs_6s` | vocals, drums, bass, other, guitar, piano | Default. Only mainstream open model with piano/guitar, but piano is experimental. |
| `htdemucs_ft` | vocals, drums, bass, other | Best 4-stem quality, ~4× slower. |
| `htdemucs` | vocals, drums, bass, other | Fast baseline. |

Model choice per job is available in the UI.

## Configuration

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BACKLINE_HOST` | `127.0.0.1` | Bind address |
| `BACKLINE_PORT` | `8765` | Port |
| `BACKLINE_DATA_DIR` | `./data` | Where uploads, stems and exports live |
| `BACKLINE_DEVICE` | auto | `cpu`, `mps` or `cuda` |
| `BACKLINE_MODEL` | `htdemucs_6s` | Default model for new jobs |

## Development

```bash
uv run pytest
uv run uvicorn backline.api:app --reload --port 8765
```

## Project site

`site/` is a static landing page published to GitHub Pages by
`.github/workflows/deploy-pages.yml` on every push to `main`:

- `main` → <https://onur-gunes.github.io/backline/>
- `dev` → <https://onur-gunes.github.io/backline/dev/> (created the first time
  a `dev` branch is pushed; both environments are rebuilt together so
  publishing one never deletes the other)

GitHub Pages cannot run the Python backend, so the published site is the
project home and documentation. To use the app, run it locally.

Preview the site without deploying:

```bash
cd site && python3 -m http.server 8000
```

## License

MIT. Note that Demucs model weights are distributed separately by their
authors and are not covered by this project's license.
