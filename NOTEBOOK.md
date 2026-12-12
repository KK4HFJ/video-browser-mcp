# Engineer's Notebook: Video Browser MCP

**Project:** an MCP server that lets Claude, or an n8n agent, browse, search and "watch" a video library.
**Engineer:** Steve Spence, KK4HFJ. Built with Claude (Opus 5.5).
**Companion to:** the Playwright agent-browser MCP on the n8n VPS.
**Status, 2026-12-12:** deployed on the Pi (server). All 11 tools pass the self-test. Verified end to end on a real 8:30 video: transcript, search, and hit-to-frame.

---

## 1. Objective

Claude can't play video. It can read text and look at still images. The goal is to turn a video library into those two things, on demand and cheaply:

- **What was said:** timestamped transcripts, searchable across the whole library.
- **What was shown:** stills at chosen moments, at scene cuts, or as a timestamped contact-sheet grid.
- **The interface:** MCP tools, so Claude Code and the n8n AI Agent node can both use it.

Out of scope for v1: speaker diarization, clip export and on-screen text (OCR) search. See section 8.

## 2. Architecture

```
videos/ + yt-dlp ──► catalog (SQLite) ──► transcripts (captions → Whisper fallback, FTS5 search)
                                     └──► frames (ffmpeg: timestamps | scene cuts | contact sheet)
                                                     │
                               MCP over HTTP (Bearer token)  ◄── Claude Code / n8n MCP Client
```

| Layer | Implementation |
|---|---|
| Catalog | `videos` table. The ID is the first 10 hex characters of the SHA-1 of the file's absolute path, so a re-scan updates a video instead of duplicating it. `ffprobe` provides duration, resolution and frame rate. |
| Transcripts | Native captions first: yt-dlp subtitles, or a sidecar `.vtt`/`.srt` file. faster-whisper is the fallback. Segments go into an FTS5 table (`porter unicode61` tokenizer), with timestamps stored as `UNINDEXED` columns. |
| Frames | `ffmpeg -ss T -i file -frames:v 1` with `-ss` before `-i` for a fast keyframe seek, and a JPEG cache keyed by (path, time, width). |
| Scene cuts | Detected on a 2 fps, 320-pixel proxy stream (`select='gt(scene,0.3)',showinfo`); full-size frames are then pulled at the detected times. |
| Contact sheet | N evenly spaced small frames, tiled with Pillow, each stamped with its timestamp in DejaVu Sans Bold. |
| Long jobs | Downloads and Whisper go through a single worker thread with the job state in SQLite. Tools wait up to `wait_seconds`, then return a job ID. |
| Transport | `mcp` 2.3.0 `MCPServer` serving streamable HTTP at `/mcp`, behind a bearer-token check in a small ASGI wrapper. `/health` is unauthenticated. |

**Tools (11):** `scan_library`, `list_videos`, `get_video_info`, `ingest_url`, `transcribe`, `job_status`, `search_transcripts`, `get_transcript`, `get_frames_at_timestamps`, `get_scene_frames`, `get_contact_sheet`.

## 3. Design decisions

| # | Decision | Alternative rejected | Reason |
|---|---|---|---|
| D1 | SQLite + FTS5 for the index | Postgres | One file, no server, BM25 ranking and snippet highlighting built in. The schema is small enough to move later. |
| D2 | Captions first, Whisper as fallback | Always run Whisper | YouTube captions are free and instant, while Whisper on a Pi runs at about real-time. |
| D3 | Contact sheet as a first-class tool | Only single frames | A 4×4 grid costs about as many tokens as one image; 16 separate frames cost 16. Skim with the sheet, then zoom in on single frames. |
| D4 | Scene detection on a low-resolution, 2 fps proxy | Full-resolution `select` | Decoding full frames is the expensive part. Cut times from the proxy are accurate enough to pick stills. |
| D5 | One worker thread for jobs | Thread pool | It protects a small host. Two Whisper jobs at once would starve n8n and the MQTT broker. |
| D6 | Bearer token on streamable HTTP | OAuth | Claude Code and n8n both support a static header. The catch: claude.ai custom connectors need OAuth or no auth, so they can't use it. |
| D7 | Host on the Pi 5 (server) | Hostinger KVM 1 VPS | The VPS has 1 vCPU, shared with n8n, Postgres and Chromium, a small disk, and a datacenter IP that YouTube blocks. The Pi has 4 cores, 8 GB of RAM and a 1 TB NVMe. |
| D8 | CPU cap at 2 cores | No cap | Keeps the PanelWorks broker and the Pi's n8n responsive during transcription. |
| D9 | Expected errors raised as `ToolError` | Plain exceptions | `mcp` 2.x hides the text of any other exception from the model. See F2. |
| D10 | Whisper loaded from a local folder | Hugging Face download by name | Works offline and avoids rate limits on a shared IP. See F7. |

## 4. Build log: 2026-12-12

1. **Environment check.** The workspace has Python 3.13, ffmpeg and `mcp` 2.3.0. The `from mcp.server.fastmcp import FastMCP` import failed (F1).
2. **Server written.** `server.py` is about 700 lines: catalog, caption parser, Whisper job, yt-dlp ingest, frames, and the HTTP wrapper.
3. **Synthetic test clip.** ffmpeg generated a 40-second clip from four lavfi sources (`testsrc2`, a green `color` card with "SOLAR CHARGE CONTROLLER", `rgbtestsrc`, `smptebars`) plus a 440 Hz tone. A YouTube-style rolling-caption VTT was written next to it, with duplicate lines, `<c>` word-timing tags and `&amp;`. The first try used `mandelbrot` at 720p and was too slow on 2 cores, so it was swapped for cheap sources.
4. **Test client.** `test_client.py` drives every tool through the real MCP client over HTTP with the token, the same path Claude Code uses.
5. **Workspace results:** see 5.1. Network-dependent paths (yt-dlp, Hugging Face) couldn't be tested from the build workspace because its network allowlist blocks them.
6. **Packaging.** Dockerfile (python:3.13-slim + ffmpeg + DejaVu fonts + Deno from `denoland/deno:bin`), `docker-compose.yml`, `.env.example`, `setup.sh` and `selftest.sh`.
7. **Deploy to the Pi (server).** Faults F3–F6 were cleared in order. Image build: 428 s.
8. **Pi self-test:** all tools pass (5.2).
9. **Whisper on the Pi:** F7, the Hugging Face 429, was fixed with the offline model folder.
10. **Claude Code connected** (F8, F9).
11. **First real video** (`weather_video_v2.mp4`, 8:30, 1920×1080): scan and contact sheet OK; transcription failed (F10). PyAV was pinned below 19 and the image rebuilt in 170 s. The decoder then read all 511 s of audio.
12. **v1 pushed** to GitHub (private), commit `45931b5`.
13. **Transcription succeeded** on the fourth attempt, the first after the rebuild: 163 segments. Search and hit-to-frame verified (5.3).

## 5. Test evidence

### 5.1 Build workspace (synthetic clip, Python 3.13 on x86_64)

| Test | Result |
|---|---|
| Health check, and a request with no token | `{"ok":true}`, 401 |
| `scan_library` | 2 new, 1 with captions loaded |
| Rolling-caption cleanup | 7 raw cues became 4 clean segments, with no duplicated lines |
| `search_transcripts "charge controller"` | Hit at `[00:10]` with the matching words highlighted |
| `"battery bank" OR inverter` | 2 hits, ranked |
| Punctuation input `2/0 AWG?` | Falls back to quoted terms; hit at `[00:00]` |
| `get_scene_frames` | Frames at 00:00, 00:10, 00:20, 00:30, exactly the 3 cuts plus the start |
| `get_contact_sheet` 4×2 | One image; the "SOLAR CHARGE CONTROLLER" text is readable on the 00:12 tile |
| Unknown video ID | Readable error, after the F2 fix |
| Rescan with no changes | 0 new, 0 updated: incremental |

### 5.2 Pi 5 server (ARM64), `selftest.sh`

Same results as 5.1, line for line, including the ARM64 build of the Deno layer, which couldn't be tested beforehand. The Whisper job reached `running`, then hit F7.

### 5.3 Real video: `weather_video_v2.mp4`

- Scan: found, ID `4594ce73d0`, 8:30, 1920×1080. The two self-test entries were dropped from the index once their files were deleted.
- A 4×4 contact sheet alone was enough for Claude to describe the video: the Open-Meteo weather panel, choosing a location on Google Maps, the form designer and its `wx.Fill` mapping dialog, the local Open-Meteo simulator, and a thunderstorm alert frame.
- After the PyAV pin: `decode_audio` returned 511 s of 16 kHz audio inside the container.
- **Transcription:** Whisper `base`, int8, 2 cores on the Pi. Job `5e609721` auto-detected English and produced **163 segments**. Duration was **6.3 minutes** for 8:30 of video, **0.74× real-time** (faster than playback). That figure is `finished − created` from the `jobs` table, so it includes any queue wait. Jobs `3225b2a5`, `7f76dbfa` and `67e243cf` were the three F10 failures before the rebuild.
- **Search:** `"weather"` returned **17 hits**, 00:00 through 08:04, in under a second.
- **Hit-to-frame check:** the best hit is 00:00, "This is a weather station panel running on my laptop." The frame at 00:01 shows exactly that panel: 56.4 °F, overcast, wind 5 mph from E with gusts to 7, 86% humidity, 30.00 inHg, and "All normal" on the alerts bar.
- **Accuracy on `base`:** everyday speech came out clean. The errors were all project-specific names: "lawn" for LON, "OpenMedia" and "OpenMETIO" for Open-Meteo, and "dashsimulator" for `--simulator`. Common words like "weather" still search fine; search on proper nouns would miss. See the hint-prompt item in section 8.
- Evidence: `docs/test-results/2026-12-12-weather/`, which holds the results report, the 00:01 frame and the 4×4 contact sheet.

## 6. Faults and root causes

| # | Symptom | Root cause | Fix |
|---|---|---|---|
| F1 | `ModuleNotFoundError: mcp.server.fastmcp` | `mcp` 2.x renamed FastMCP to `MCPServer` (`mcp.server.mcpserver`) | Wrote against the 2.x API and pinned `mcp==2.3.0` |
| F2 | Bad video ID returns only "Error executing tool get_transcript" | `mcp` 2.x only shows the model the text of a `ToolError`; any other exception counts as a crash and its message is hidden | Raise `ToolError` for every expected failure |
| F3 | `mkdir: Permission denied` in the project folder on the Pi | Unzipping with `python3 -m zipfile -e` left the folder as `dr-x------` | `chmod -R u+rwX,go+rX` |
| F4 | `failed to bind host port 0.0.0.0:8765: address already in use` | `openwrt-ubus-mcp` was already listening on 172.17.0.1:8765. A 0.0.0.0 bind covers every address, including that one | Host port moved to 8766. The repo now has a `VB_HOST_PORT` setting |
| F5 | "Your kernel does not support memory limit capabilities" | Raspberry Pi OS ships with the memory cgroup off | Removed `mem_limit`. The `cpus` cap still works |
| F6 | `.env` change not visible in the container | `docker compose up -d` reported "Started" rather than "Recreated", so a changed `env_file` isn't always picked up | Verify with `printenv`; use `--force-recreate` |
| F7 | Whisper job: `429 Too Many Requests` from Hugging Face | Anonymous Hugging Face API calls are rate-limited per IP, and the Pi's network shares one public IP with many other users. The call that failed was the file listing, before any download | Download the 4 model files from `/resolve/main/` directly (those weren't limited); `VB_WHISPER_MODEL=/data/models/faster-whisper-base` |
| F8 | Claude Code reached `video-browser` only when started from Downloads | `claude mcp add` defaults to local (single-project) scope | Re-add with `-s user` (now in README and `setup.sh`) |
| F9 | `HTTP 401` after re-adding | The header token didn't match the server's `VB_TOKEN` | Compare `grep VB_TOKEN .env` with `printenv VB_TOKEN` and re-add using the running value |
| F10 | Transcribe: `open() got an unexpected keyword argument 'metadata_errors'` | faster-whisper 1.2.1 calls `av.open(..., metadata_errors="ignore")`, and PyAV 19 removed that argument. The unpinned build installed PyAV 19.1. The diagnosis in the Claude Code session ("upgrade av") was backwards | Pinned `av<19` (installs 18.1.1). Tested each PyAV version from 13 to 19: everything up to 18.1.1 accepts the argument, 19.1 rejects it |

## 7. Deployment record: the Pi (server)

| Item | Value |
|---|---|
| Host | Raspberry Pi 5 8 GB, Pi OS Lite 64-bit, NVMe boot |
| Network | Local network, 192.168.1.189 |
| Path | `~/video-browser-mcp` |
| Endpoint | `http://192.168.1.189:8766/mcp` (host 8766 → container 8765) |
| Auth | Bearer `VB_TOKEN` in `.env`. Rotated 2026-12-12; the value is never written down in this notebook |
| Whisper | `base`, int8, CPU, loaded offline from `/data/models/faster-whisper-base` (model.bin is 145,217,532 bytes) |
| CPU cap | 2 cores |
| Key versions | Python 3.13, mcp 2.3.0, faster-whisper 1.2.1, PyAV 18.1.1, yt-dlp ≥ 2026.12.6, Deno (ARM64) |
| Neighbours | PanelWorks mosquitto container (1883/8883/9001), n8n, `openwrt-ubus-mcp` on 172.17.0.1:8765 |
| Client | Claude Code on your PC, user scope |

**Note:** the Pi's copy was edited in place during deployment: port 8766 in `docker-compose.yml`, `:8766` in `setup.sh`, the `av<19` pin, and `mem_limit` removed. The repo version does the same through `VB_HOST_PORT=8766` in `.env`. Before pulling the repo version onto the Pi, add `VB_HOST_PORT=8766` to the Pi's `.env`.

## 8. Open items

- [x] Confirm the first real Whisper transcription (4594ce73d0): 163 segments, 6.3 minutes for 8:30 (0.74× real-time), everyday speech accurate (see 5.3).
- [x] **Vocabulary hints (v1.1):** `transcribe(prompt=...)` and the `VB_WHISPER_PROMPT` default, passed to faster-whisper as `initial_prompt`. Tested with a stand-in model: the default, a per-call override, and a blank prompt (sent as none). Accuracy on the weather video is not yet re-measured.
- [ ] Decide whether `small` is worth 2–3× the transcription time, after trying vocabulary hints.
- [x] **Job timing (v1.1):** a new `started` column, added automatically to v1.0 databases (tested on a real v1.0 database). `job_status` shows queue wait and run time separately; jobs from v1.0 show their total.
- [ ] Test `ingest_url` on the Pi's network. Check that downloading is permitted; otherwise use `captions_only=true` or download elsewhere.
- [ ] Hook up the n8n MCP Client Tool (Pi or VPS n8n).
- [ ] Speaker diarization (sherpa-onnx segmentation). The `segments.speaker` column already exists and `get_transcript` already prints it.
- [ ] `get_clip`: export a time range as MP4 or GIF.
- [ ] OCR index of on-screen text (useful for screen recordings like the weather video).
- [x] License: MIT, added 2026-12-12 when the repo was made public.

## 9. Session notes

- 2026-12-12: v1 pushed to GitHub (private) as commit `45931b5` through the n8n flow "GitHub: push a Drive zip to any KK4HFJ repo".
- 2026-12-12: v1.1: vocabulary hints, job timing, and a self-test that checks its results (16 checks, exit code 1 on failure; verified both pass and fail paths). GitHub Actions now runs the whole self-test on every push.
- 2026-12-12: Docs made site-neutral ("the Pi (server)", "your PC"). Repo made public with topics; MIT license added.
- 2026-12-12: First real Whisper run of `weather_video_v2` completed: 163 segments, 17 "weather" hits, and the hit matched its frame. All four layers (catalog, transcript, search, frames) are verified end to end on real footage. Results added to 5.3 and `docs/test-results/2026-12-12-weather/`.
- 2026-12-12: Listed on Glama (approved, author-verified) and submitted to awesome-mcp-servers (PR #22747). Glama's build test launches the server itself, so the stdio transport (`VB_TRANSPORT=stdio`, present since v1 but undocumented) was verified and documented: handshake, 11 tools, `scan_library` and a clean `ToolError` over stdio, no token needed. New `selftest_stdio.sh` sends raw JSON-RPC to `docker run -i` and also fails if anything non-JSON reaches stdout; both the pass and the fail path were tested. CI runs it after the HTTP self-test.
