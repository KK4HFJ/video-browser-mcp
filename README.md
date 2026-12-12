# Video Browser MCP

[![selftest](https://github.com/KK4HFJ/video-browser-mcp/actions/workflows/selftest.yml/badge.svg)](https://github.com/KK4HFJ/video-browser-mcp/actions/workflows/selftest.yml) ![license: MIT](https://img.shields.io/badge/license-MIT-blue) [![Glama](https://glama.ai/mcp/servers/KK4HFJ/video-browser-mcp/badges/score.svg)](https://glama.ai/mcp/servers/KK4HFJ/video-browser-mcp)

An MCP server that lets Claude (or an n8n agent) browse and "watch" a video library. It searches what was said, reads the transcript around a moment, and looks at stills, scene changes or a timestamped contact-sheet grid. It's the companion to the Playwright browser MCP.

> **Setting this up with an AI assistant?** Point it at [AGENTS.md](AGENTS.md). That file walks it through checks, setup, verification and known faults, one step at a time.

## What it looks like

A real run on an 8:30 screen-recorded tutorial, on a Raspberry Pi 5. Whisper `base` transcribed it in 6.3 minutes (163 segments).

**Search, then jump to the moment.** `search_transcripts("weather")` returned 17 timestamped hits in under a second. The first hit, at `[00:00]`, is "This is a weather station panel running on my laptop." `get_frames_at_timestamps(["0:01"])` shows exactly that:

<img src="docs/test-results/2026-12-12-weather/weather_hit_00-01.jpg" alt="Frame at 00:01: the Open-Meteo weather panel the narrator is describing" width="640">

**Skim the whole video in one image.** `get_contact_sheet(cols=4, rows=4)` gives 16 moments with timestamps, for about the token cost of a single frame:

<img src="docs/test-results/2026-12-12-weather/contact_sheet_4x4.jpg" alt="4x4 contact sheet of the 8:30 video, each tile stamped with its time" width="640">

Full results: [docs/test-results/2026-12-12-weather](docs/test-results/2026-12-12-weather/weather_video_v2_results.md)

## How it works

```
videos/ + yt-dlp ──► catalog (SQLite) ──► transcripts (captions → Whisper fallback, FTS5 search)
                                     └──► frames (ffmpeg: timestamps | scene cuts | contact sheet)
                                                     │
                               MCP over HTTP (Bearer token)  ◄── Claude Code / n8n MCP Client
```

## Tools

| Tool | What it does |
|---|---|
| `scan_library(subfolder?)` | Indexes the video files in `videos/`. It's incremental and loads sidecar `.vtt`/`.srt` captions. |
| `list_videos(query?, limit, offset)` | Lists videos with ID, length, resolution and transcript status. |
| `get_video_info(video_id)` | Returns metadata, the YouTube description and chapters, and the transcript source. |
| `ingest_url(url, captions_only?, wait_seconds)` | Downloads a video with yt-dlp, uses native captions first, and queues Whisper if there are none. `captions_only` returns the caption text without downloading. |
| `transcribe(video_id, language?, force?, prompt?)` | Runs faster-whisper on the CPU as a background job. `prompt` is a vocabulary hint (e.g. `"PanelWorks, Open-Meteo, MPPT"`) that fixes misheard names; `VB_WHISPER_PROMPT` sets a default. |
| `job_status(job_id?)` | Reports on download and transcription jobs, with queue wait and run time. |
| `search_transcripts(query, video_id?)` | Full-text search over the spoken words, returning hits with timestamps. Supports `"phrase"`, `OR`, `NOT` and `prefix*`. |
| `get_transcript(video_id, start, end)` | Returns `[mm:ss] text` lines for a time range. |
| `get_frames_at_timestamps(video_id, [ts…], width)` | Returns up to 16 JPEG stills. |
| `get_scene_frames(video_id, start, end, threshold)` | Returns frames at visual cuts. If the footage has few cuts, it returns evenly spaced frames instead. |
| `get_contact_sheet(video_id, start, end, cols, rows)` | Returns one grid image with a timestamp on every tile. It's the cheapest way to skim. |

Timestamps can be given as `83`, `83.5`, `1:23` or `01:01:23`.

## Deploy on the Pi (server)

Run these from your PC, on the same network as the Pi. They work the same in PowerShell or a Linux shell. Replace `USER` with your login on the Pi, and `192.168.1.189` with the Pi's IP address if yours differs.

```bash
# 1. copy the bundle to the Pi (from the folder where you unzipped it)
scp -r video-browser-mcp USER@192.168.1.189:~/

# 2. log in, then build and start
ssh USER@192.168.1.189
cd ~/video-browser-mcp
chmod +x setup.sh selftest.sh
./setup.sh          # first build ~5-10 min on a Pi 5; prints the connect commands at the end

# 3. prove it works end to end
./selftest.sh
```

What `setup.sh` does, if you'd rather type it:
1. `mkdir -p videos data` creates the library and index folders. Docker mounts both into the container.
2. `cp .env.example .env`, then `sed` puts `openssl rand -hex 32` into `VB_TOKEN`. That's a random 64-character token.
3. `docker compose up -d --build` builds the image and starts it in the background.
4. `curl localhost:8765/health` should answer `{"ok":true,"videos":0}`.

What a good `selftest.sh` run looks like:
- `scan` reports 2 new videos and 1 with captions loaded.
- Searching "charge controller" hits `[00:10]`.
- Scene frames land at 00:00, 00:10, 00:20 and 00:30.
- A bad ID gives a readable error.
- The Whisper job starts. The first time, it downloads the `base` model (about 145 MB).

Check the Whisper result a minute later with the command the script prints, and look at `data/selftest_out/contact_sheet_1.jpg`.

Clean up afterwards with `sudo rm -rf videos/_selftest data/selftest_out`. The container writes as root, which is why `sudo` is needed. Then have Claude run `scan_library` so the test entries drop out of the index.

### Connect Claude Code (your PC)
```bash
claude mcp add -s user --transport http video-browser http://192.168.1.189:8765/mcp --header "Authorization: Bearer YOUR_TOKEN"
```
`setup.sh` prints this command with your token and port already filled in. Keep `-s user`: without it, Claude Code adds the server to the current folder's project only, and it disappears when you start `claude` anywhere else.

### Connect n8n (the n8n on the Pi, or any n8n that can reach the Pi)
1. In the AI Agent node, add **Tools → MCP Client Tool**.
2. Set the endpoint to `http://192.168.1.189:8765/mcp` and the server transport to **HTTP Streamable**.
3. Set authentication to **Bearer Auth**, with the token from `.env`.

If n8n runs in Docker on the same Pi, the LAN IP still works from inside its container.

### Run it over stdio instead (local, no port, no token)
For a client that launches the server itself, on the same machine as your videos, set `VB_TRANSPORT=stdio`. There's no network port, so there's no token either. With Docker:
```bash
claude mcp add -s user video-browser -- docker run -i --rm --no-healthcheck \
  -e VB_TRANSPORT=stdio -v ~/videos:/media/videos -v ~/vb-data:/data video-browser-mcp:latest
```
Build the image first with `docker build -t video-browser-mcp:latest .`. Without Docker, after `pip install -r requirements.txt` (ffmpeg must be installed):
```bash
claude mcp add -s user -e VB_TRANSPORT=stdio -e VB_LIBRARY=$HOME/videos -e VB_DATA=$HOME/vb-data \
  video-browser -- python3 /path/to/server.py
```
Use HTTP for the Pi setup above: one always-on server that several clients share, and Whisper jobs keep running between sessions. `./selftest_stdio.sh` checks the stdio path.

### Adding your own videos
Copy files into `~/video-browser-mcp/videos/`; subfolders are fine. A `.srt` or `.vtt` file with the same base name gets used as the transcript. Then ask Claude to run `scan_library`. Anything without captions can be run through `transcribe(video_id)`.

### Day-to-day
```bash
docker compose logs -f --tail 50    # watch it work
docker compose restart              # after editing .env
./setup.sh                          # after replacing server.py (rebuilds, keeps your .env and index)
```

## Network note
`ingest_url` downloads through the Pi's internet connection. Scan, search, frames and transcription of local files use no network at all. The Whisper model download is a one-time fetch from Hugging Face. If YouTube downloads aren't allowed or are filtered on your network:
- `ingest_url(url, captions_only=true)` pulls only a few KB of caption text.
- Or download elsewhere and drop the files into `videos/`.

YouTube downloads also need a JavaScript runtime now. The image includes Deno for that.

## Offline Whisper model (recommended)
If `VB_WHISPER_MODEL` is a model name, the model downloads from Hugging Face on first use. On a shared or corporate connection, that download can fail with **429 Too Many Requests**, because anonymous Hugging Face requests are rate-limited per public IP. Download the four files directly once and point the server at the folder; it then never contacts Hugging Face:

```bash
sudo mkdir -p data/models/faster-whisper-base
for f in config.json model.bin tokenizer.json vocabulary.txt; do
  sudo curl -fL -o data/models/faster-whisper-base/$f \
    https://huggingface.co/Systran/faster-whisper-base/resolve/main/$f
done
sed -i 's|^VB_WHISPER_MODEL=.*|VB_WHISPER_MODEL=/data/models/faster-whisper-base|' .env
docker compose up -d --force-recreate
docker compose exec -T video-browser printenv VB_WHISPER_MODEL
```
For `small`, use `Systran/faster-whisper-small` (about 480 MB). Use `--force-recreate`, because a plain `up -d` doesn't always pick up a changed `.env`.

## Port already in use?
If `setup.sh` fails with `address already in use`, set `VB_HOST_PORT=8766` (or any free port) in `.env` and run `./setup.sh` again. The container still listens on 8765 inside, so `selftest.sh` is unaffected. To find what owns a port, run `sudo ss -ltnp | grep 8765`.

## Tuning
- **Whisper:** `VB_WHISPER_MODEL=base` runs at about real-time on 2 Pi 5 cores. `small` is noticeably more accurate and about 2–3× slower. Change it in `.env`, then run `docker compose restart`.
- **CPU share:** `cpus: "2.0"` in `docker-compose.yml` holds Whisper to 2 of the 4 cores, so other services on the Pi stay responsive.
- **Images:** a 4×4 contact sheet costs about one image's worth of tokens, compared with 16 for separate frames. Skim with the sheet, then zoom in on single frames at `width=384`–`512`. Use 1024 or more only when it needs to read small text.

## Not built yet (good next steps)
- **Speaker diarization:** the `segments.speaker` column is already in the schema and printed by `get_transcript`. Fill it with sherpa-onnx segmentation to get "SPEAKER_1:" labels.
- **`get_clip`:** cut a short MP4 or GIF of a range for sharing.
- **Frame OCR index:** search on-screen text, not just speech.

## License
MIT, see [LICENSE](LICENSE). Copyright (c) 2026 Steve Spence (KK4HFJ).
