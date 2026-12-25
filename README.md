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

### Windows

Backline runs on Windows 10/11 from PowerShell. There is no GPU backend
for Apple Silicon (MPS) here: separation uses the CPU, or an NVIDIA GPU if
you install a CUDA build of PyTorch.

1. Install **Python 3.11–3.13** (3.14 is not supported yet):

   ```powershell
   winget install --id Python.Python.3.12 -e
   ```

   Or use the installer from <https://www.python.org/downloads/windows/> and
   tick **Add python.exe to PATH**.

2. Install **uv**:

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

   Open a new PowerShell window afterwards so `uv` is on `PATH`.

3. Install **ffmpeg** (needed for MP3 export and link downloads):

   ```powershell
   winget install --id Gyan.FFmpeg -e
   ```

   `yt-dlp` is only needed for **Or add from a link**:

   ```powershell
   winget install --id yt-dlp.yt-dlp -e
   ```

   Open a new terminal and check with `ffmpeg -version` (and
   `yt-dlp --version` if installed).

4. From PowerShell, go to your checkout and start Backline:

   ```powershell
   cd $HOME\Projects\backline
   uv sync
   uv run backline
   ```

   It opens <http://127.0.0.1:8765>. If Windows Firewall asks about Python,
   allowing private networks is only needed when you use `--lan` to reach
   Backline from a phone.

5. Optional: use an NVIDIA GPU. The default install pulls the CPU build of
   PyTorch. To use CUDA, install the wheel recommended by the
   [PyTorch install selector](https://pytorch.org/get-started/locally/) for
   your driver, then set the device:

   ```powershell
   uv pip install torch --index-url https://download.pytorch.org/whl/cu124
   $env:BACKLINE_DEVICE = "cuda"
   uv run backline
   ```

   On CPU, separation still works but is slower than the M-series timings
   above; the 4-stem `htdemucs` model is the fastest option.

Environment variables such as `BACKLINE_DEVICE` are set for the current
PowerShell session with `$env:NAME = "value"`, or persistently through
**System Properties → Environment Variables**. The certificate commands in
**Use it on your phone** are macOS-specific; on Windows, install mkcert with
`winget install --id FiloSottile.mkcert -e`, find the LAN IP with `ipconfig`,
and generate the certificate with the same `mkcert` command.

## Use it on your phone (PWA)

Backline is an installable PWA. Browsers only allow installation from a
secure origin, so plain `http://192.168.x.x:8765` will not offer an install
prompt. Serve it over HTTPS with a certificate your phone trusts:

1. Install [mkcert](https://github.com/FiloSottile/mkcert) and its local CA
   on the Mac:

   ```bash
   brew install mkcert
   mkcert -install
   ```

2. Create a certificate for the Mac's LAN address and `.local` name:

   ```bash
   mkdir -p certs
   LAN_IP=$(ipconfig getifaddr en0 || ipconfig getifaddr en1)
   mkcert -cert-file certs/backline.pem -key-file certs/backline-key.pem \
     "$LAN_IP" "$(scutil --get LocalHostName).local" localhost 127.0.0.1
   ```

3. Trust the mkcert root CA on the phone. Copy `"$(mkcert -CAROOT)/rootCA.pem"`
   to the phone (rename it to `rootCA.crt` if the picker hides it), then open
   **Settings → Security → Encryption & credentials → Install a certificate →
   CA certificate** and pick the file. Menu names vary by Android version and
   vendor.

4. Start Backline on all interfaces with TLS:

   ```bash
   uv run backline --lan \
     --ssl-certfile certs/backline.pem \
     --ssl-keyfile certs/backline-key.pem
   ```

5. Open the printed `https://<LAN-IP>:8765` URL in Chrome on the phone, then
   tap **Install app** in Backline's top bar (or Chrome's menu → **Add to Home
   screen**). The `.local` name in the certificate also works and keeps the
   installed app reachable if the LAN IP changes, provided mDNS resolves on
   your network.

`--lan` is shorthand for `--host 0.0.0.0`. There is no authentication, so only
bind to all interfaces on a network you trust. If the Mac's LAN IP changes,
regenerate the certificate. The same settings are available as
`BACKLINE_SSL_CERTFILE` and `BACKLINE_SSL_KEYFILE`.

For a quick USB-only install, `adb reverse tcp:8765 tcp:8765` lets the phone
open `http://localhost:8765`, which counts as a secure origin. The installed
app will only reach the server while the reverse tunnel is active.

## How it works

1. You add a song — drop an audio file (mp3, wav, flac, m4a, ogg…) or
   paste a link and Backline downloads it as MP3 with
   [yt-dlp](https://github.com/yt-dlp/yt-dlp) (`yt-dlp --extract-audio
   --audio-format mp3 -o "%(title)s.%(ext)s"`).
2. A background worker runs [Demucs](https://github.com/adefossez/demucs)
   to produce one WAV per stem.
3. The UI plays all stems in sync; mute/solo/volume change the mix live.
4. Export renders the mix server-side with ffmpeg/soundfile and hands you
   a WAV (or MP3) download.
5. Every export also writes a **Songbook metadata** JSON beside the audio.
   It records the exact duration and the vocal entry/exit found in the vocals
   stem, so a muted-vocal backing track can still tell Songbook when to start
   scrolling and how long to take. See [Songbook metadata](#songbook-metadata).

### Adding from a link

Paste a YouTube (or other yt-dlp-supported) URL into **Or add from a link**
in the **Add a song** panel and press **Add**. The server calls `yt-dlp` from
`PATH` with `--extract-audio --audio-format mp3 -o "%(title)s.%(ext)s"`,
takes the downloaded title as the song name, probes its duration, and queues
it for separation like any uploaded file. Converting to MP3 also needs
`ffmpeg` on `PATH`, as usual for yt-dlp. The API endpoint is
`POST /api/jobs/url` with JSON `{"url": "…", "model": "…"}`.

## Songbook metadata

Each render writes two files: the audio (for example
`Harbour Lights - backing (Remove vocals).mp3`) and a sidecar with the same
title and mix (for example `Harbour Lights - songbook (Remove vocals).json`).
`<mix>` is the quick mix you used (`Full mix`, `Remove vocals`,
`Remove vocals and guitar`, `Remove guitar`, `Drums and bass`) or `Custom mix`
when a level was changed by hand. The download list shows a **Metadata** link
next to the audio, and the sidecar's `audio` field names the downloadable file.

```json
{
  "format": "backline.songbook",
  "version": 1,
  "title": "Harbour Lights",
  "audio": "Harbour Lights - backing (Remove vocals).mp3",
  "duration": 213.456,
  "vocalStart": 8.213,
  "vocalEnd": 205.32,
  "vocalConfidence": 0.82,
  "sampleRate": 44100,
  "model": "htdemucs_6s",
  "createdAt": "2026-11-29T18:58:04+00:00"
}
```

| Field | Meaning |
| --- | --- |
| `duration` | Exact duration of the rendered backing track, in seconds |
| `vocalStart` | First clearly vocal moment in the original song, in seconds; `null` when no vocals were detected |
| `vocalEnd` | Last clearly vocal moment, in seconds; `null` when no vocals were detected |
| `vocalConfidence` | 0–1 confidence for the detected span |
| `audio` | Filename of the audio file the metadata belongs to |

Vocal detection analyses the Demucs vocals stem with a relative threshold, so
it tolerates the bleed Demucs leaves behind and ignores short blips. It runs
once after separation and is reused for every export of that job. Old jobs
are analysed the first time they are exported.

Load the audio and the JSON together in Songbook's **Backing track** block.
Songbook uses `vocalStart` and `vocalEnd` to wait for the vocal entry and time
the lyric scroll through the sung span, so an instrumental outro does not drag
the scroll on; the audio itself can have the vocals muted.

## Stem export for Songbook

Backline can optionally export the separated stems alongside the rendered mix,
so Songbook can import a multi-stem backing track with per-stem levels, mute
and solo. Enable **Also export stems for Songbook** in the export panel (or
**Include stems for Songbook** in the batch options), and Backline writes:

1. One WAV per stem next to the mix
2. A `stems` manifest describing the bundle

In single-song exports every file goes into a folder named after the song, and
each file carries that name too, so the folder can go straight into Songbook.
Everything below sits in `exports/Harbour Lights/`:

| File | Contents |
| --- | --- |
| `Harbour Lights - backing (Remove vocals).wav` | the rendered mix |
| `Harbour Lights - songbook (Remove vocals).json` | the metadata sidecar |
| `Harbour Lights - stems - vocals.wav` (one per stem) | the stem audio |
| `Harbour Lights - stems.json` | the manifest |

A second export of the same song and mix gets ` (2)` before the extension, so
no export overwrites an earlier one. In batch mode each song has its own folder
and the stem names stay plain (`vocals.wav`, `drums.wav`…).

The manifest sits beside the `backline.songbook` sidecar and references it so
Songbook still has duration, `vocalStart` and `vocalEnd`:

```json
{
  "format": "backline.stems",
  "version": 1,
  "title": "Harbour Lights",
  "metadata": "Harbour Lights - songbook (Remove vocals).json",
  "stems": [
    { "id": "vocals", "label": "Vocals", "role": "vocals", "audio": "Harbour Lights - stems - vocals.wav", "gain": 1.0 },
    { "id": "drums", "label": "Drums", "role": "drums", "audio": "Harbour Lights - stems - drums.wav", "gain": 0.8 },
    { "id": "bass", "label": "Bass", "role": "bass", "audio": "Harbour Lights - stems - bass.wav", "gain": 0.7 },
    { "id": "other", "label": "Other", "role": "other", "audio": "Harbour Lights - stems - other.wav", "gain": 0.6, "muted": true }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `format` | Always `"backline.stems"` |
| `version` | Manifest version, always `1` |
| `title` | Song title |
| `metadata` | Optional filename of the `backline.songbook` sidecar in the same folder |
| `stems` | Ordered array of up to 32 stems |

Each stem entry needs `id` and `audio`; `label` defaults to the id, `role` is
the stem name, `gain` defaults to `1` (0–1 range), and `muted` is only present
when the stem is muted. All paths are relative to the manifest and must not
escape its folder. Backline does not write a `solo` flag; a soloed mix is
exported as the muted set of every other stem.

In batch mode, each song's folder gets its own `backline.stems.json` plus per-
stem WAVs, and **Download all (.zip)** includes them alongside the audio and
metadata. The manifest and sidecar names match the files on disk, so nothing
has to be renamed before Songbook reads them.

The existing single-mix export and `backline.songbook` metadata format remain
unchanged and continue to work with Songbook's current Backline plugin.

## Live Songbook plugin API

Songbook can also use a running Backline server directly, without exporting a
folder first. The live plugin uploads one file, follows its progress, copies the
separated stems into Songbook's own storage, then deletes the temporary job.

`GET /api/health` includes the capability marker Songbook probes for:

```json
{
  "status": "ok",
  "version": "0.1.0",
  "device": "CPU",
  "default_model": "htdemucs_6s",
  "capabilities": ["songbook-plugin"],
  "pluginApi": 1
}
```

The live plugin uses these endpoints:

| Endpoint | Purpose |
| --- | --- |
| `POST /api/jobs` (multipart `file`) | Upload and start separation; returns the job |
| `GET /api/jobs/{job_id}` | Poll `status`, `stage`, `progress` and errors |
| `GET /api/jobs/{job_id}/stems` | Ready job's `backline.stems` manifest with inline metadata |
| `GET /api/jobs/{job_id}/audio/{stem_name}` | Stem audio (`audio/flac`), with CORS and HTTP Range support |
| `GET /api/jobs/{job_id}/metadata` | The job's `backline.songbook` timing metadata |
| `DELETE /api/jobs/{job_id}` | Remove the finished job after Songbook saves the stems |

In the live manifest, each stem's `audio` path is relative to
`/api/jobs/{job_id}/` — for example `"audio/vocals"` means
`GET /api/jobs/{job_id}/audio/vocals`. `GET /api/jobs/{job_id}/stems` returns
`404` for an unknown job and `409` while the job is not ready.

Songbook origins are allowed by default on any loopback port
(`http://localhost:*`, `http://127.0.0.1:*`, `https://localhost:*`,
`https://127.0.0.1:*`) and on the first-party hosted Songbook deployments
(`https://dev.krakow-ukulele.pages.dev`,
`https://krakow-ukulele.pages.dev`, `https://app-songbook.pages.dev` and
`https://songbook-3m7.pages.dev`). Add other hosted or phone origins with
`BACKLINE_ALLOWED_ORIGINS` (comma-separated) or repeatable `--allow-origin`:

```bash
uv run backline --allow-origin https://songbook.example
```

CORS includes the private-network preflight response for local-network access.
Credentials are not used.

## Batch processing

The **Batch queue** panel processes many songs one at a time with a single
mix, then saves each backing track and its Songbook metadata into a folder.

1. Drop several songs onto the batch dropzone (or click to browse).
2. Pick one quick mix — **Remove vocals**, **Remove vocals + guitar**,
   **Remove guitar**, **Drums + bass** or **Full mix** — or **Custom levels…**
   to set a volume and mute for every stem. The same mix is applied to every
   song.
3. Choose WAV or MP3, whether to normalize, and optionally **Include stems for Songbook**.
4. Set **Save mixes to folder** to a folder on the machine running Backline
   (default `./data/batch`, or set `BACKLINE_BATCH_DIR`).
5. Press **Start batch**.

Backline separates each song in the existing single-worker queue, renders the
chosen mix, and writes one folder per song with two files:

- `<title>/<title> - backing (<mix>).<wav|mp3>`
- `<title>/<title> - songbook (<mix>).json`

With stems enabled, each folder also gets `backline.stems.json` plus one WAV
per stem next to it. `<mix>` is the chosen preset name (for example
`Remove vocals and guitar`) or `Custom mix`. If a song title is already used
in the output folder, the new folder gets a ` (2)` suffix, so several mixes of
the same song stay separate.

Songs uploaded through the batch panel are temporary: Backline keeps the
source and separated stems only while it renders the mix, then deletes them.
Only the per-song folder with the backing track and metadata remains. Songs
already in your library are left alone when you queue them by id.

The metadata's `audio` field points at the saved audio filename, so the pair
can be loaded straight into Songbook. Each finished item has **Audio** and
**Metadata** links, and **Download all (.zip)** pulls the whole batch to the
device you are browsing from, keeping the per-song folders.

Batches run one at a time and survive a server restart: unfinished batches are
requeued on startup. The **Remove guitar** and **Remove vocals + guitar** mixes
are also available on the single-song mixer.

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
| `BACKLINE_HOST` | `127.0.0.1` | Bind address; use `0.0.0.0` (or `--lan`) for phones |
| `BACKLINE_PORT` | `8765` | Port |
| `BACKLINE_DATA_DIR` | `./data` | Where uploads, stems and exports live |
| `BACKLINE_BATCH_DIR` | `./data/batch` | Default output folder for batch mixes |
| `BACKLINE_DEVICE` | auto | `cpu`, `mps` or `cuda` |
| `BACKLINE_MODEL` | `htdemucs_6s` | Default model for new jobs |
| `BACKLINE_SSL_CERTFILE` | — | TLS certificate (PEM); enables HTTPS |
| `BACKLINE_SSL_KEYFILE` | — | TLS private key (PEM); enables HTTPS |
| `BACKLINE_ALLOWED_ORIGINS` | — | Comma-separated extra Songbook origins allowed by CORS (in addition to loopback and first-party hosted origins) |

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
project home and documentation. To use the app, run it locally. The site is
itself installable as a PWA, but installing it gives you the documentation,
not the stem separator; follow **Use it on your phone** above to install the
app itself.

Preview the site without deploying:

```bash
cd site && python3 -m http.server 8000
```

## License

MIT. Note that Demucs model weights are distributed separately by their
authors and are not covered by this project's license.
