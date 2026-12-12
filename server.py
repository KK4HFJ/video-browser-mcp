"""
Video Browser MCP server — lets an LLM browse, search and "watch" a video library.

Layers
  catalog     : SQLite (videos table) built from a library folder + yt-dlp downloads
  transcript  : native captions first (yt-dlp subs / sidecar .vtt/.srt), Whisper fallback,
                stored as timestamped segments in an FTS5 index
  frames      : ffmpeg stills at timestamps, scene-change picks, and contact-sheet grids
  interface   : MCP tools over streamable HTTP (bearer token) or stdio

Env
  VB_LIBRARY        library root (scanned recursively; downloads go to <root>/downloads)
  VB_DATA           db + frame cache
  VB_TOKEN          bearer token for HTTP transport (required unless VB_TRANSPORT=stdio)
  VB_TRANSPORT      streamable-http (default) | stdio
  VB_HOST/VB_PORT   default 0.0.0.0:8765
  VB_ALLOWED_HOSTS  comma list of Host headers allowed (DNS-rebinding guard); empty = guard off
  VB_WHISPER_MODEL  default "small"  (tiny/base/small/medium/large-v3, or a local path)
  VB_WHISPER_COMPUTE default "int8"
  VB_WHISPER_PROMPT  optional default vocabulary hint passed to Whisper as initial_prompt
  VB_SUB_LANGS      default "en,en-orig,en-US,en-GB"
  VB_YTDLP_COOKIES  optional cookies.txt for yt-dlp (datacenter IPs often need it)
  VB_MAX_HEIGHT     download cap, default 720
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
import queue
import re
import sqlite3
import subprocess
import threading
import time
import traceback
import uuid
from pathlib import Path

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# ---------------------------------------------------------------- config
LIBRARY = Path(os.environ.get("VB_LIBRARY", "/media/videos")).resolve()
DATA = Path(os.environ.get("VB_DATA", "/data")).resolve()
DOWNLOADS = LIBRARY / "downloads"
CACHE = DATA / "frames"
DB_PATH = DATA / "library.db"
WHISPER_MODEL = os.environ.get("VB_WHISPER_MODEL", "small")
WHISPER_COMPUTE = os.environ.get("VB_WHISPER_COMPUTE", "int8")
# Default vocabulary hint for Whisper: names and jargon your videos use (e.g. "PanelWorks, Open-Meteo, MPPT")
WHISPER_PROMPT = os.environ.get("VB_WHISPER_PROMPT", "").strip()
SUB_LANGS = [s.strip() for s in os.environ.get("VB_SUB_LANGS", "en,en-orig,en-US,en-GB").split(",") if s.strip()]
COOKIES = os.environ.get("VB_YTDLP_COOKIES") or None
MAX_HEIGHT = int(os.environ.get("VB_MAX_HEIGHT", "720"))
MAX_FRAMES = 16           # hard cap on images per call — keeps token cost sane
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg", ".ts", ".wmv", ".flv"}

for d in (LIBRARY, DATA, DOWNLOADS, CACHE):
    d.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- database
_db_lock = threading.Lock()


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db() -> None:
    with db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY,
                path TEXT UNIQUE NOT NULL,
                title TEXT,
                source_url TEXT,
                uploader TEXT,
                upload_date TEXT,
                description TEXT,
                chapters TEXT,              -- JSON [{start,end,title}]
                tags TEXT,                  -- comma list
                duration REAL,
                width INTEGER, height INTEGER, fps REAL,
                size INTEGER, mtime REAL,
                added_at REAL,
                transcript_source TEXT,     -- captions:<file> | whisper:<model> | NULL
                transcript_status TEXT DEFAULT 'none'   -- none|queued|running|done|error
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS segments USING fts5(
                text, video_id UNINDEXED, start UNINDEXED, end UNINDEXED, speaker UNINDEXED,
                tokenize='porter unicode61'
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, kind TEXT, arg TEXT, status TEXT,
                result TEXT, error TEXT, created REAL, finished REAL, started REAL
            );
            """
        )
        cols = {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
        if "started" not in cols:  # databases created by v1.0
            con.execute("ALTER TABLE jobs ADD COLUMN started REAL")


# ---------------------------------------------------------------- helpers
def vid_for(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:10]


def fmt_ts(sec: float | None) -> str:
    if sec is None:
        return "?"
    sec = max(0.0, float(sec))
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_dur(sec: float) -> str:
    sec = max(0, int(round(sec)))
    m, s = divmod(sec, 60)
    return f"{m}m{s:02d}s" if m else f"{s}s"


def parse_ts(v: str | float | int) -> float:
    """Accepts 83, 83.5, '83.5', '1:23', '01:02:03.5'."""
    if isinstance(v, (int, float)):
        return float(v)
    v = v.strip()
    if ":" not in v:
        return float(v)
    parts = [float(p) for p in v.split(":")]
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return secs


def run(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ffprobe(path: Path) -> dict:
    p = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    if p.returncode != 0:
        raise ToolError(f"ffprobe failed: {p.stderr.strip()[:300]}")
    info = json.loads(p.stdout)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    fps = None
    if v.get("avg_frame_rate") and v["avg_frame_rate"] != "0/0":
        n, d = v["avg_frame_rate"].split("/")
        fps = round(float(n) / float(d), 3) if float(d) else None
    fmt = info.get("format", {})
    return {
        "duration": float(fmt.get("duration") or v.get("duration") or 0) or None,
        "width": v.get("width"),
        "height": v.get("height"),
        "fps": fps,
        "title_tag": (fmt.get("tags") or {}).get("title"),
    }


def get_video(video_id: str) -> sqlite3.Row:
    with db() as con:
        row = con.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if not row:
        raise ToolError(f"unknown video_id '{video_id}' — call list_videos or scan_library first")
    if not Path(row["path"]).exists():
        raise ToolError(f"file for {video_id} is missing on disk: {row['path']}")
    return row


def upsert_video(path: Path, meta: dict | None = None) -> str:
    meta = meta or {}
    probe = ffprobe(path)
    st = path.stat()
    vid = vid_for(path)
    title = meta.get("title") or probe.get("title_tag") or path.stem
    with _db_lock, db() as con:
        con.execute(
            """INSERT INTO videos (id,path,title,source_url,uploader,upload_date,description,chapters,tags,
                                   duration,width,height,fps,size,mtime,added_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 title=COALESCE(excluded.title,title), source_url=COALESCE(excluded.source_url,source_url),
                 uploader=COALESCE(excluded.uploader,uploader), upload_date=COALESCE(excluded.upload_date,upload_date),
                 description=COALESCE(excluded.description,description), chapters=COALESCE(excluded.chapters,chapters),
                 tags=COALESCE(excluded.tags,tags), duration=excluded.duration, width=excluded.width,
                 height=excluded.height, fps=excluded.fps, size=excluded.size, mtime=excluded.mtime""",
            (
                vid, str(path), title, meta.get("source_url"), meta.get("uploader"), meta.get("upload_date"),
                (meta.get("description") or None) and meta["description"][:4000],
                json.dumps(meta["chapters"]) if meta.get("chapters") else None,
                ",".join(meta["tags"][:30]) if meta.get("tags") else None,
                probe["duration"], probe["width"], probe["height"], probe["fps"], st.st_size, st.st_mtime, time.time(),
            ),
        )
    return vid


# ---------------------------------------------------------------- captions
_TAG = re.compile(r"<[^>]+>")
_CUE_TIME = re.compile(r"(\d+:)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->\s*(\d+:)?(\d{1,2}):(\d{2})[.,](\d{3})")


def _cue_secs(h, m, s, ms) -> float:
    return (int(h[:-1]) if h else 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_captions(text: str) -> list[dict]:
    """Parse WebVTT or SRT. Handles YouTube auto-captions' rolling duplicate lines."""
    segs: list[dict] = []
    prev_lines: list[str] = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        lines = block.strip().split("\n")
        tline = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if tline is None:
            continue
        m = _CUE_TIME.search(lines[tline])
        if not m:
            continue
        g = m.groups()
        start, end = _cue_secs(*g[0:4]), _cue_secs(*g[4:8])
        body = [html.unescape(_TAG.sub("", l)).strip() for l in lines[tline + 1:]]
        body = [l for l in body if l]
        # rolling captions repeat the previous cue's line(s) at the top — drop them
        new = [l for l in body if l not in prev_lines]
        prev_lines = body
        if not new:
            continue
        t = " ".join(new)
        if segs and segs[-1]["text"] == t:
            segs[-1]["end"] = end
            continue
        segs.append({"start": start, "end": end, "text": t})
    return merge_segments(segs)


def merge_segments(segs: list[dict], max_len: float = 12.0, max_chars: int = 300) -> list[dict]:
    """Fold tiny caption cues into ~sentence-sized segments so search hits read well."""
    out: list[dict] = []
    for s in segs:
        if out and (s["start"] - out[-1]["start"] < max_len) and len(out[-1]["text"]) + len(s["text"]) < max_chars \
                and not re.search(r"[.?!]$", out[-1]["text"]):
            out[-1]["text"] += " " + s["text"]
            out[-1]["end"] = s["end"]
        else:
            out.append(dict(s))
    return out


def store_segments(video_id: str, segs: list[dict], source: str) -> None:
    with _db_lock, db() as con:
        con.execute("DELETE FROM segments WHERE video_id=?", (video_id,))
        con.executemany(
            "INSERT INTO segments (text,video_id,start,end,speaker) VALUES (?,?,?,?,?)",
            [(s["text"], video_id, round(s["start"], 2), round(s["end"], 2), s.get("speaker")) for s in segs],
        )
        con.execute("UPDATE videos SET transcript_source=?, transcript_status='done' WHERE id=?", (source, video_id))


def find_sidecar(path: Path) -> Path | None:
    cands = sorted(path.parent.glob(f"{glob_escape(path.stem)}*.vtt")) + sorted(path.parent.glob(f"{glob_escape(path.stem)}*.srt"))
    if not cands:
        return None
    for lang in SUB_LANGS:  # prefer the configured languages in order
        for c in cands:
            if f".{lang}." in c.name:
                return c
    return cands[0]


def glob_escape(s: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", s)


def load_sidecar(video_id: str, path: Path) -> bool:
    sc = find_sidecar(path)
    if not sc:
        return False
    segs = parse_captions(sc.read_text(errors="replace"))
    if not segs:
        return False
    store_segments(video_id, segs, f"captions:{sc.name}")
    return True


# ---------------------------------------------------------------- whisper
_whisper = None


def whisper_model():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel  # lazy: heavy import
        _whisper = WhisperModel(WHISPER_MODEL, device="cpu", compute_type=WHISPER_COMPUTE,
                                download_root=str(DATA / "models"))
    return _whisper


def do_transcribe(video_id: str, language: str | None = None, prompt: str | None = None) -> str:
    row = get_video(video_id)
    with db() as con:
        con.execute("UPDATE videos SET transcript_status='running' WHERE id=?", (video_id,))
    hint = (prompt or WHISPER_PROMPT or "").strip() or None
    segments, info = whisper_model().transcribe(row["path"], language=language, vad_filter=True, beam_size=5,
                                                initial_prompt=hint)
    segs = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segments if s.text.strip()]
    store_segments(video_id, merge_segments(segs), f"whisper:{WHISPER_MODEL}:{info.language}")
    return f"transcribed {len(segs)} segments, language={info.language}"


# ---------------------------------------------------------------- yt-dlp
def do_ingest(url: str, captions_only: bool = False) -> str:
    import yt_dlp

    opts = {
        "outtmpl": str(DOWNLOADS / "%(extractor)s-%(id)s.%(ext)s"),
        "format": f"bv*[height<={MAX_HEIGHT}][ext=mp4]+ba[ext=m4a]/b[height<={MAX_HEIGHT}]/b",
        "merge_output_format": "mp4",
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": SUB_LANGS,
        "subtitlesformat": "vtt",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "skip_download": captions_only,
    }
    if COOKIES:
        opts["cookiefile"] = COOKIES
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        fname = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
    if captions_only:
        subs = sorted(DOWNLOADS.glob(f"{glob_escape(fname.stem)}*.vtt"))
        if not subs:
            return "no captions available for that URL (try ingest_url without captions_only, then transcribe)"
        segs = parse_captions(subs[0].read_text(errors="replace"))
        text = "\n".join(f"[{fmt_ts(s['start'])}] {s['text']}" for s in segs)
        return f"{info.get('title')} ({fmt_ts(info.get('duration'))}) — captions only, not added to library\n\n{text[:20000]}"
    if not fname.exists():  # merged container name can differ
        alts = [p for p in DOWNLOADS.glob(f"{glob_escape(fname.stem)}.*") if p.suffix.lower() in VIDEO_EXT]
        if not alts:
            raise ToolError("download finished but the video file was not found")
        fname = alts[0]
    meta = {
        "title": info.get("title"), "source_url": info.get("webpage_url") or url, "uploader": info.get("uploader"),
        "upload_date": info.get("upload_date"), "description": info.get("description"),
        "chapters": [{"start": c.get("start_time"), "end": c.get("end_time"), "title": c.get("title")}
                     for c in (info.get("chapters") or [])],
        "tags": info.get("tags"),
    }
    vid = upsert_video(fname, meta)
    got = load_sidecar(vid, fname)
    if not got:
        enqueue("transcribe", vid)
        return f"ingested {vid} '{meta['title']}' — no captions, Whisper transcription queued"
    return f"ingested {vid} '{meta['title']}' with native captions"


# ---------------------------------------------------------------- job queue (one worker: protects a small VPS)
_jobs: "queue.Queue[str]" = queue.Queue()


def enqueue(kind: str, arg: str) -> str:
    jid = uuid.uuid4().hex[:8]
    with _db_lock, db() as con:
        con.execute("INSERT INTO jobs (id,kind,arg,status,created) VALUES (?,?,?,?,?)",
                    (jid, kind, arg, "queued", time.time()))
        if kind == "transcribe":
            con.execute("UPDATE videos SET transcript_status='queued' WHERE id=?", (json.loads(arg)["video_id"] if arg.startswith("{") else arg,))
    _jobs.put(jid)
    return jid


def _worker() -> None:
    while True:
        jid = _jobs.get()
        with db() as con:
            job = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            con.execute("UPDATE jobs SET status='running', started=? WHERE id=?", (time.time(), jid))
        try:
            arg = json.loads(job["arg"]) if job["arg"].startswith("{") else {"video_id": job["arg"]}
            if job["kind"] == "transcribe":
                res = do_transcribe(arg["video_id"], arg.get("language"), arg.get("prompt"))
            elif job["kind"] == "ingest":
                res = do_ingest(arg["url"], arg.get("captions_only", False))
            else:
                raise ToolError(f"unknown job kind {job['kind']}")
            with db() as con:
                con.execute("UPDATE jobs SET status='done', result=?, finished=? WHERE id=?", (res, time.time(), jid))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            with db() as con:
                con.execute("UPDATE jobs SET status='error', error=?, finished=? WHERE id=?", (str(e)[:2000], time.time(), jid))
                if job["kind"] == "transcribe":
                    con.execute("UPDATE videos SET transcript_status='error' WHERE id=?", (arg.get("video_id"),))


def wait_job(jid: str, wait_seconds: float) -> str:
    deadline = time.time() + max(0.0, wait_seconds)
    while True:
        with db() as con:
            j = con.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if j["status"] == "done":
            return j["result"]
        if j["status"] == "error":
            return f"job {jid} failed: {j['error']}"
        if time.time() >= deadline:
            return f"job {jid} is {j['status']} — check later with job_status('{jid}')"
        time.sleep(1)


# ---------------------------------------------------------------- frames
def frame_at(path: str, t: float, width: int) -> bytes:
    key = hashlib.sha1(f"{path}|{t:.2f}|{width}".encode()).hexdigest()[:16]
    out = CACHE / f"{key}.jpg"
    if not out.exists():
        # -ss before -i = fast keyframe seek, then exact decode to t
        p = run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                 "-vf", f"scale={width}:-2", "-q:v", "4", "-y", str(out)], 120)
        if p.returncode != 0 or not out.exists():
            raise ToolError(f"frame extract failed at {t:.2f}s: {p.stderr.strip()[:200]}")
    return out.read_bytes()


def scene_times(path: str, start: float, end: float, threshold: float) -> list[float]:
    """Detect scene cuts on a cheap 2 fps / 320px proxy stream; return absolute seconds."""
    p = run(["ffmpeg", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", path,
             "-vf", f"fps=2,scale=320:-2,select='gt(scene,{threshold})',showinfo", "-an", "-f", "null", "-"], 1800)
    return [start + float(m) for m in re.findall(r"pts_time:([\d.]+)", p.stderr)]


def clamp_range(row, start, end) -> tuple[float, float]:
    dur = row["duration"] or 0
    s = parse_ts(start) if start is not None else 0.0
    e = parse_ts(end) if end is not None else dur
    e = min(e, dur) if dur else e
    if e <= s:
        raise ToolError(f"empty range {s}–{e} (video is {fmt_ts(dur)})")
    return s, e


def spread(n: int, s: float, e: float) -> list[float]:
    step = (e - s) / n
    return [s + step * (i + 0.5) for i in range(n)]


# ---------------------------------------------------------------- MCP
mcp = MCPServer(
    "video-browser",
    instructions=(
        "Browse and 'watch' a video library. Typical flow: list_videos / search_transcripts to find the "
        "moment, get_transcript around it, then get_contact_sheet for an overview or get_frames_at_timestamps "
        "for detail. Prefer one contact sheet over many single frames — it's far cheaper. Timestamps accept "
        "seconds or HH:MM:SS. Long work (download, Whisper) runs as jobs; poll job_status."
    ),
)


@mcp.tool()
def scan_library(subfolder: str = "") -> str:
    """Index every video file under the library folder (or a subfolder of it). Loads sidecar
    .vtt/.srt captions when present. New or changed files are probed; removed files are dropped."""
    root = (LIBRARY / subfolder).resolve()
    if LIBRARY not in root.parents and root != LIBRARY:
        raise ToolError("subfolder must be inside the library")
    added = updated = caps = 0
    errors = []
    with db() as con:
        known = {r["path"]: r["mtime"] for r in con.execute("SELECT path, mtime FROM videos")}
    seen = set()
    for f in sorted(root.rglob("*")):
        if f.suffix.lower() not in VIDEO_EXT or not f.is_file():
            continue
        seen.add(str(f))
        if str(f) in known and abs(known[str(f)] - f.stat().st_mtime) < 1:
            continue
        try:
            vid = upsert_video(f)
            added += str(f) not in known
            updated += str(f) in known
            caps += load_sidecar(vid, f)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{f.name}: {e}")
    gone = [p for p in known if p not in seen and Path(p).is_relative_to(root) and not Path(p).exists()]
    with _db_lock, db() as con:
        for p in gone:
            v = con.execute("SELECT id FROM videos WHERE path=?", (p,)).fetchone()
            con.execute("DELETE FROM segments WHERE video_id=?", (v["id"],))
            con.execute("DELETE FROM videos WHERE id=?", (v["id"],))
    msg = f"scan of {root}: {added} new, {updated} updated, {len(gone)} removed, {caps} with captions loaded"
    return msg + ("\nerrors:\n" + "\n".join(errors[:20]) if errors else "")


@mcp.tool()
def list_videos(query: str = "", limit: int = 25, offset: int = 0) -> str:
    """List videos in the library. `query` filters by title/uploader/tags/path (substring).
    Shows id, duration, resolution and transcript status."""
    q = f"%{query}%"
    with db() as con:
        rows = con.execute(
            """SELECT * FROM videos WHERE title LIKE ? OR uploader LIKE ? OR tags LIKE ? OR path LIKE ?
               ORDER BY added_at DESC LIMIT ? OFFSET ?""", (q, q, q, q, min(limit, 200), offset)).fetchall()
        total = con.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    if not rows:
        return f"no videos match (library has {total}). Try scan_library or ingest_url."
    lines = [f"{len(rows)} shown of {total} total"]
    for r in rows:
        res = f"{r['width']}x{r['height']}" if r["width"] else "?"
        lines.append(f"- {r['id']} | {r['title']} | {fmt_ts(r['duration'])} | {res} | transcript: {r['transcript_status']}")
    return "\n".join(lines)


@mcp.tool()
def get_video_info(video_id: str) -> str:
    """Full metadata for one video: source, uploader, description, chapters, transcript source."""
    r = get_video(video_id)
    out = {k: r[k] for k in r.keys() if k not in ("chapters",)}
    out["duration_hms"] = fmt_ts(r["duration"])
    if r["chapters"]:
        out["chapters"] = [f"{fmt_ts(c['start'])} {c['title']}" for c in json.loads(r["chapters"])]
    with db() as con:
        out["segment_count"] = con.execute("SELECT COUNT(*) FROM segments WHERE video_id=?", (video_id,)).fetchone()[0]
    return json.dumps(out, indent=1, default=str)


@mcp.tool()
def ingest_url(url: str, captions_only: bool = False, wait_seconds: int = 90) -> str:
    """Download a video (YouTube or any yt-dlp site) into the library, with native captions if
    available; queues Whisper if not. captions_only=true just returns the caption text without
    downloading video. Runs as a job; waits up to wait_seconds then returns a job id if unfinished."""
    jid = enqueue("ingest", json.dumps({"url": url, "captions_only": captions_only}))
    return wait_job(jid, wait_seconds)


@mcp.tool()
def transcribe(video_id: str, language: str = "", force: bool = False, wait_seconds: int = 30,
               prompt: str = "") -> str:
    """Speech-to-text with Whisper (CPU) for a video lacking captions. force=true replaces an
    existing transcript. language: ISO code like 'en' or '' to auto-detect. prompt: vocabulary hint
    — names and jargon spoken in the video, e.g. "PanelWorks, Open-Meteo, WEATHER_LON, MPPT" —
    which fixes misheard proper nouns (overrides VB_WHISPER_PROMPT). Runs as a job; poll job_status."""
    r = get_video(video_id)
    if r["transcript_status"] == "done" and not force:
        return f"{video_id} already has a transcript ({r['transcript_source']}); pass force=true to redo"
    jid = enqueue("transcribe", json.dumps({"video_id": video_id, "language": language or None,
                                            "prompt": prompt.strip() or None}))
    return wait_job(jid, wait_seconds)


@mcp.tool()
def job_status(job_id: str = "") -> str:
    """Status of one job, or the 15 most recent jobs if job_id is empty."""
    with db() as con:
        rows = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchall() if job_id else \
            con.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 15").fetchall()
    if not rows:
        return "no such job"
    now = time.time()

    def timing(r) -> str:
        created, started, finished = r["created"], r["started"], r["finished"]
        parts = []
        if started:
            parts.append(f"waited {fmt_dur(started - created)}")
            parts.append(f"ran {fmt_dur((finished or now) - started)}" + ("" if finished else " so far"))
        elif finished:  # finished before v1.1 recorded start times
            parts.append(f"total {fmt_dur(finished - created)}")
        else:
            parts.append(f"queued {fmt_dur(now - created)}")
        return "[" + ", ".join(parts) + "]"

    return "\n".join(f"{r['id']} {r['kind']} {r['status']} {timing(r)} arg={r['arg'][:80]} "
                     f"{(r['result'] or r['error'] or '')[:300]}" for r in rows)


@mcp.tool()
def search_transcripts(query: str, video_id: str = "", limit: int = 20) -> str:
    """Full-text search of spoken words across the library (or one video). Supports FTS5 syntax:
    words, "exact phrase", OR, NOT, prefix*. Returns video id, timestamp and the matching line."""
    sql = """SELECT s.video_id, s.start, s.end, snippet(segments,0,'**','**','…',24) AS snip, v.title
             FROM segments s JOIN videos v ON v.id = s.video_id
             WHERE segments MATCH ? {} ORDER BY bm25(segments) LIMIT ?"""
    args: list = [query]
    extra = ""
    if video_id:
        extra, args = "AND s.video_id = ?", args + [video_id]
    try:
        with db() as con:
            rows = con.execute(sql.format(extra), args + [min(limit, 100)]).fetchall()
    except sqlite3.OperationalError:
        # user typed punctuation FTS5 dislikes — fall back to quoted terms
        safe = " ".join(f'"{w}"' for w in re.findall(r"\w+", query))
        with db() as con:
            rows = con.execute(sql.format(extra), [safe] + args[1:] + [min(limit, 100)]).fetchall()
    if not rows:
        return "no matches"
    return "\n".join(f"- {r['video_id']} [{fmt_ts(r['start'])}] ({r['title']}): {r['snip']}" for r in rows)


@mcp.tool()
def get_transcript(video_id: str, start: str = "0", end: str = "", max_chars: int = 12000) -> str:
    """Timestamped transcript text for a time range (default: whole video, truncated at max_chars)."""
    r = get_video(video_id)
    s, e = clamp_range(r, start, end or None)
    with db() as con:
        rows = con.execute("SELECT start, text, speaker FROM segments WHERE video_id=? AND end>=? AND start<=? "
                           "ORDER BY start", (video_id, s, e)).fetchall()
    if not rows:
        return f"no transcript for {video_id} in {fmt_ts(s)}–{fmt_ts(e)} (status: {r['transcript_status']})"
    out, n = [], 0
    for row in rows:
        line = f"[{fmt_ts(row['start'])}]" + (f" {row['speaker']}:" if row["speaker"] else "") + f" {row['text']}"
        n += len(line) + 1
        if n > max_chars:
            out.append(f"… truncated — continue with start={fmt_ts(row['start'])}")
            break
        out.append(line)
    return "\n".join(out)


@mcp.tool()
def get_frames_at_timestamps(video_id: str, timestamps: list[str], width: int = 768) -> list:
    """Still frames at specific moments (seconds or HH:MM:SS), returned as images for vision.
    Max 16 per call. Use width 384–1280; smaller is cheaper."""
    r = get_video(video_id)
    width = max(160, min(int(width), 1920))
    ts = [parse_ts(t) for t in timestamps][:MAX_FRAMES]
    out: list = []
    for t in ts:
        t = min(max(0.0, t), max(0.0, (r["duration"] or t + 1) - 0.05))
        out.append(f"frame @ {fmt_ts(t)} ({t:.2f}s)")
        out.append(Image(data=frame_at(r["path"], t, width), format="jpeg"))
    return out


@mcp.tool()
def get_scene_frames(video_id: str, start: str = "0", end: str = "", threshold: float = 0.3,
                     max_frames: int = 12, width: int = 640) -> list:
    """Frames picked at visual scene changes (ffmpeg scene score > threshold, 0.1–0.6; lower = more
    sensitive) within a range. Falls back to evenly spaced frames when the footage has few cuts."""
    r = get_video(video_id)
    s, e = clamp_range(r, start, end or None)
    max_frames = max(1, min(max_frames, MAX_FRAMES))
    times = [s] + scene_times(r["path"], s, e, threshold)
    if len(times) > max_frames:  # thin evenly across the detected cuts
        idx = [round(i * (len(times) - 1) / (max_frames - 1)) for i in range(max_frames)] if max_frames > 1 else [0]
        times = [times[i] for i in sorted(set(idx))]
    note = f"{len(times)} scene frames in {fmt_ts(s)}–{fmt_ts(e)} (threshold {threshold})"
    if len(times) < min(3, max_frames):
        times = spread(max_frames, s, e)
        note = f"few cuts found — {len(times)} evenly spaced frames in {fmt_ts(s)}–{fmt_ts(e)} instead"
    out: list = [note]
    for t in times:
        out.append(f"frame @ {fmt_ts(t)}")
        out.append(Image(data=frame_at(r["path"], t, width), format="jpeg"))
    return out


@mcp.tool()
def get_contact_sheet(video_id: str, start: str = "0", end: str = "", cols: int = 4, rows: int = 4,
                      tile_width: int = 320) -> list:
    """One grid image of evenly spaced frames, each stamped with its timestamp — the cheapest way
    to 'skim' a video or a section. Zoom in afterwards with get_frames_at_timestamps."""
    from PIL import Image as PILImage, ImageDraw, ImageFont

    r = get_video(video_id)
    s, e = clamp_range(r, start, end or None)
    cols, rows = max(1, min(cols, 6)), max(1, min(rows, 6))
    tile_width = max(160, min(tile_width, 480))
    times = spread(cols * rows, s, e)
    tiles = [PILImage.open(io.BytesIO(frame_at(r["path"], t, tile_width))).convert("RGB") for t in times]
    th = tiles[0].height
    sheet = PILImage.new("RGB", (cols * tile_width, rows * th), "black")
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", max(12, tile_width // 16))
    except OSError:
        font = ImageFont.load_default()
    draw = ImageDraw.Draw(sheet)
    for i, (t, tile) in enumerate(zip(times, tiles)):
        x, y = (i % cols) * tile_width, (i // cols) * th
        sheet.paste(tile.resize((tile_width, th)), (x, y))
        label = fmt_ts(t)
        bx = draw.textbbox((0, 0), label, font=font)
        draw.rectangle([x, y, x + bx[2] + 8, y + bx[3] + 6], fill="black")
        draw.text((x + 4, y + 2), label, fill="yellow", font=font)
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=80)
    return [f"{cols}x{rows} contact sheet of {r['title']} {fmt_ts(s)}–{fmt_ts(e)}; tiles read left→right, "
            f"top→bottom: " + ", ".join(fmt_ts(t) for t in times),
            Image(data=buf.getvalue(), format="jpeg")]


# ---------------------------------------------------------------- HTTP wrapper (bearer auth + health)
def build_http_app():
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.responses import JSONResponse, PlainTextResponse

    allowed = [h.strip() for h in os.environ.get("VB_ALLOWED_HOSTS", "").split(",") if h.strip()]
    sec = TransportSecuritySettings(enable_dns_rebinding_protection=bool(allowed), allowed_hosts=allowed,
                                    allowed_origins=[f"https://{h}" for h in allowed])
    inner = mcp.streamable_http_app(streamable_http_path="/mcp", transport_security=sec)
    token = os.environ.get("VB_TOKEN", "")
    if not token:
        raise SystemExit("VB_TOKEN is required for the HTTP transport")

    async def app(scope, receive, send):
        if scope["type"] == "http":
            if scope["path"] == "/health":
                with db() as con:
                    n = con.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
                return await JSONResponse({"ok": True, "videos": n})(scope, receive, send)
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"").decode()
            if auth != f"Bearer {token}":
                return await PlainTextResponse("unauthorized", status_code=401)(scope, receive, send)
        await inner(scope, receive, send)

    return app


def main() -> None:
    init_db()
    # requeue anything that was mid-flight when the container stopped
    with db() as con:
        stale = [r["id"] for r in con.execute("SELECT id FROM jobs WHERE status IN ('queued','running')")]
    threading.Thread(target=_worker, daemon=True).start()
    for jid in stale:
        _jobs.put(jid)
    if os.environ.get("VB_TRANSPORT", "streamable-http") == "stdio":
        mcp.run("stdio")
    else:
        import uvicorn
        uvicorn.run(build_http_app(), host=os.environ.get("VB_HOST", "0.0.0.0"),
                    port=int(os.environ.get("VB_PORT", "8765")), log_level="info")


if __name__ == "__main__":
    main()
