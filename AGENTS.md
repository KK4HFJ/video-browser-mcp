# AGENTS.md: guide for AI assistants

You are helping a user install, verify and use **Video Browser MCP** from this repository. The user may be new to Docker or MCP. Walk them through it one step at a time, using only what's in these files. This file is written for you, the AI; the user reads `README.md`.

## What this project is

An MCP server that lets an AI browse, search and "watch" a video library:

- **Catalog:** video files in `videos/`, indexed in SQLite.
- **Transcripts:** native captions first (YouTube via yt-dlp, or `.vtt`/`.srt` files beside the video), then faster-whisper on the CPU. They're searchable with full-text search (SQLite FTS5) and every hit carries a timestamp.
- **Frames:** ffmpeg stills at timestamps, frames at scene cuts, and a contact-sheet grid with a timestamp on every tile.
- **Interface:** 11 MCP tools over streamable HTTP at `http://<host>:<port>/mcp`, protected by a bearer token. Clients are Claude Code or n8n's MCP Client node.

It runs as one Docker container. It was developed and verified on a Raspberry Pi 5 (8 GB, ARM64), and it also builds on x86-64.

## How to work with the user

1. **One step at a time.** Give one command or a short block, say in a line what it does, and ask the user to paste the output. Check it against the "Expect" note before going on.
2. **Ask before assuming.** At the start, find out:
   - The server machine and OS (Pi OS, Ubuntu, etc.), and the user's PC OS (Windows PowerShell or Linux/macOS).
   - How they reach the server (SSH user and IP).
   - Whether they want to download YouTube videos, or only use their own files.
3. **Secrets:**
   - Never ask the user to paste their `VB_TOKEN` into the chat.
   - Never put a token in a file that gets committed; `.env` is git-ignored, so keep it that way.
   - If a token does end up in a chat, recommend rotating it (see Maintenance).
4. **Never expose the server to the internet.** It's meant for a LAN or a VPN such as Tailscale, and the token is the only protection.
5. **Ask before anything destructive:** deleting `data/` (index, models, frame cache), deleting videos, or `docker system prune`.
6. **If an error doesn't match the troubleshooting table,** read the real logs (`docker compose logs --tail 80`) before guessing.

## Repository map

| File | Purpose |
|---|---|
| `server.py` | The whole server: catalog, caption parser, Whisper jobs, yt-dlp ingest, frames, HTTP and auth wrapper |
| `Dockerfile` | python:3.13-slim + ffmpeg + DejaVu fonts + Deno (yt-dlp needs a JS runtime for YouTube) |
| `requirements.txt` | Pinned deps. `av<19` is required: faster-whisper 1.2.1 breaks on PyAV 19 |
| `docker-compose.yml` | One service; host port from `VB_HOST_PORT`; mounts `./videos` and `./data`; 2-CPU cap |
| `.env.example` | All settings, documented. Copied to `.env` by `setup.sh` |
| `setup.sh` | First-time setup: folders, `.env` with a random token, build, start, health check, prints connect commands |
| `selftest.sh` | Generates two 40-second test clips in the container and calls every tool through a real MCP client |
| `test_client.py` | The MCP client used by `selftest.sh` |
| `selftest_stdio.sh` | Checks the stdio transport (`VB_TRANSPORT=stdio`, no port or token): handshake, 11 tools, clean stdout |
| `NOTEBOOK.md` | Engineer's notebook: design decisions, test evidence, **every fault found and its root cause** |
| `docs/test-results/` | Results from the first real video (transcript hits, frame, contact sheet) |

## Guided setup

### Step 0: check the server

```bash
uname -m                     # aarch64 or x86_64 are both fine
docker --version && docker compose version
nproc; free -h; df -h .
sudo ss -ltnp | grep 8765    # anything listed = port taken (see step 2)
```

**Expect:** Docker with Compose v2, ideally 4+ cores, 4 GB+ RAM, and several GB of free disk. Video files and Whisper models take space.

**No Docker?** Run `curl -fsSL https://get.docker.com | sh`, then `sudo usermod -aG docker $USER`, then log out and back in.

### Step 1: get the files

On the server:

```bash
git clone https://github.com/KK4HFJ/video-browser-mcp.git
cd video-browser-mcp
```

**If the user copied a zip from Windows instead,** the unzip may leave bad permissions or drop the executable bit. Fix with:
```bash
chmod -R u+rwX,go+rX . && chmod +x *.sh
```

### Step 2: create `.env` (token, port)

Create `.env` before the first start, so the port and model path are right from the beginning:

```bash
cp .env.example .env
sed -i "s/^VB_TOKEN=.*/VB_TOKEN=$(openssl rand -hex 32)/" .env   # random 64-character token
grep -c change-me .env                                          # must print 0
```

**Never leave `VB_TOKEN=change-me`.** `setup.sh` only generates a token when `.env` doesn't exist yet, so a `.env` copied by hand keeps the placeholder.

**If step 0 showed 8765 in use:** the container always listens on 8765 inside, so set the host port instead:
```bash
sed -i 's/^VB_HOST_PORT=.*/VB_HOST_PORT=8766/' .env
```
Use that port everywhere the user connects. `selftest.sh` runs inside the container, so it is unaffected.

### Step 3: offline Whisper model (strongly recommended)

If `VB_WHISPER_MODEL` is a name like `base`, the model downloads from Hugging Face on first use. On shared or corporate networks that download often fails with **429 Too Many Requests**. Download the files once instead:

```bash
sudo mkdir -p data/models/faster-whisper-base
for f in config.json model.bin tokenizer.json vocabulary.txt; do
  sudo curl -fL -o data/models/faster-whisper-base/$f \
    https://huggingface.co/Systran/faster-whisper-base/resolve/main/$f
done
ls -la data/models/faster-whisper-base     # model.bin should be about 145 MB
sed -i 's|^VB_WHISPER_MODEL=.*|VB_WHISPER_MODEL=/data/models/faster-whisper-base|' .env
```

The path starts with `/data` because that is where `./data` appears inside the container.

**Model choice:** `base` ran at 0.74× real-time on 2 Pi 5 cores (8:30 of video took 6.3 minutes) and was accurate on everyday speech. `small` (`Systran/faster-whisper-small`, about 480 MB) is more accurate but 2–3× slower.

### Step 4: build and start

```bash
./setup.sh
docker compose exec -T video-browser printenv VB_WHISPER_MODEL   # should print the /data/... path from step 3
```

**Expect:**
- "keeping existing .env", then a first build of about 7 minutes on a Pi 5.
- Then `{"ok":true,"videos":0}` and a banner like `== Up. Endpoint: http://<ip>:<port>/mcp ==`.
- The banner includes a ready-made `claude mcp add ...` line containing the token. Tell the user to copy it from their terminal and not paste it into the chat.

Re-running `setup.sh` is safe: it keeps `.env` and rebuilds. **After editing `.env` later,** apply it with `docker compose up -d --force-recreate`; a plain `up -d` doesn't always notice the change.

### Step 5: self-test

```bash
./selftest.sh
```

**Expect:**
- `scan of /media/videos: 2 new ... 1 with captions loaded`.
- The `charge controller` search hits `[00:10]`.
- Scene frames at 00:00, 00:10, 00:20 and 00:30.
- `bad_id (ERROR)` with a readable "unknown video_id" message. That one is meant to fail.
- A transcribe job queued or running.
- The last line reads **`SELFTEST PASS`**, and the script exits 0. On any failure it prints `SELFTEST FAIL` with the failed checks and exits 1, which is the signal to stop and troubleshoot.

Check the Whisper job a minute later with the command the script prints. The test audio is a pure tone with no speech, so `transcribed 0 segments` is a **pass**.

Clean up:
```bash
sudo rm -rf videos/_selftest data/selftest_out
```
Then have the AI client call `scan_library` so the test entries drop out of the index.

### Step 6: connect a client

**Claude Code** (on the user's PC). The `-s user` part is required; without it the server only exists in the current folder.
```bash
claude mcp add -s user --transport http video-browser http://<server-ip>:<port>/mcp --header "Authorization: Bearer <token>"
claude mcp list          # video-browser should show "Connected"
```
If it shows **401**, the token doesn't match the running server. Compare `grep VB_TOKEN .env` with `docker compose exec -T video-browser printenv VB_TOKEN`.

**n8n:** add an AI Agent node, then **MCP Client Tool**:
- Endpoint: `http://<server-ip>:<port>/mcp`
- Transport: HTTP Streamable
- Auth: Bearer, using the token

**Stdio instead of HTTP** (client and videos on the same machine; no port, no token): see the README section "Run it over stdio instead". Recommend HTTP unless the user specifically wants a local, single-client setup, because stdio stops when the client closes, and Whisper jobs stop with it.

### Step 7: first real use

Copy a video with speech into `videos/` on the server. Subfolders are fine, and a `.srt` or `.vtt` with the same base name is used as its transcript.

```bash
mkdir -p videos/shop            # scp won't create folders
scp "video.mp4" <user>@<server-ip>:~/video-browser-mcp/videos/shop/
```

Then ask the client: *"Scan the library, transcribe the new video, then search it for '<a word you know is spoken>' and show me the transcript and the frame at that moment."*

## Using the tools well

| Tool | Use it for |
|---|---|
| `scan_library` | After adding or removing files. Incremental |
| `list_videos`, `get_video_info` | Find IDs; see duration, chapters, transcript status |
| `ingest_url` | Download from YouTube or other yt-dlp sites. `captions_only=true` fetches only the caption text |
| `transcribe` → `job_status` | Whisper runs as a background job; poll `job_status`, which shows queue wait and run time. Pass `prompt` with names and jargon spoken in the video |
| `search_transcripts` | FTS5: `"exact phrase"`, `OR`, `NOT`, `prefix*` |
| `get_transcript` | Text for a time range (`start`/`end` as seconds or `HH:MM:SS`) |
| `get_contact_sheet` | **Skim first:** one grid image costs about as much as a single frame |
| `get_frames_at_timestamps` | Zoom in on specific moments (max 16). Width 384–512 is enough unless reading small text |
| `get_scene_frames` | Frames at visual cuts; falls back to evenly spaced frames if there are few cuts |

A good pattern: search → transcript around the hit → contact sheet of that range → individual frames.

## Troubleshooting: real faults seen during development (see `NOTEBOOK.md` §6)

| Symptom | Cause | Fix |
|---|---|---|
| `mkdir: Permission denied`, or the folder shows `dr-x------` | Bad permissions from unzipping | `chmod -R u+rwX,go+rX . && chmod +x *.sh` |
| `bind ... address already in use` | Host port taken | Set `VB_HOST_PORT` (step 2) |
| "kernel does not support memory limit" | Raspberry Pi OS has the memory cgroup off | Harmless; the compose file doesn't set `mem_limit` |
| `.env` change has no effect | Container not recreated | `docker compose up -d --force-recreate`; verify with `printenv` |
| Whisper job: `429 Too Many Requests` | Hugging Face rate limit on a shared IP | Offline model (step 3) |
| Transcribe: `unexpected keyword argument 'metadata_errors'` | PyAV 19 installed | `requirements.txt` pins `av<19`; rebuild with `docker compose up -d --build`. **Upgrading av makes it worse** |
| Client works only from one folder | `claude mcp add` without `-s user` | Remove it, then re-add with `-s user` |
| HTTP 401 | Token mismatch | Compare `.env` with `printenv VB_TOKEN`, then re-add the client |
| `ingest_url`: "Sign in to confirm you're not a bot" | YouTube blocks datacenter or shared IPs | Export `cookies.txt` to `data/`, set `VB_YTDLP_COOKIES=/data/cookies.txt`, recreate |
| `transcribed 0 segments` | No speech in the audio, or the video has no audio track | Expected for the self-test tone |
| Proper nouns misheard ("lawn" for LON) | Whisper doesn't know the project's vocabulary | Re-run `transcribe` with `force=true` and `prompt="WEATHER_LON, Open-Meteo, ..."`, or set `VB_WHISPER_PROMPT`; try `small` only if that isn't enough |

**Logs:** `docker compose logs -f --tail 50`
**Job history:** `docker compose exec -T video-browser python -c "import sqlite3;print(*sqlite3.connect('/data/library.db').execute('select id,kind,status,error,finished-created from jobs order by created desc limit 5'),sep='\n')"`

## Maintenance

- **Update:** `git pull && ./setup.sh`
- **Rotate the token:** `sed -i "s/^VB_TOKEN=.*/VB_TOKEN=$(openssl rand -hex 32)/" .env && docker compose up -d --force-recreate`, then re-add the client with the new token.
- **Back up:** `data/library.db` holds the index and transcripts. `data/models/` can be downloaded again, and `data/frames/` is a cache that's safe to delete.
- **Remove everything:** ask first. `docker compose down`, then delete the folder. That includes the user's videos if they are in `videos/`.
