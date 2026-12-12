"""Self-test: drive every tool over streamable HTTP like Claude / n8n would, and CHECK the results.
Exits 0 when every check passes, 1 otherwise (so CI and selftest.sh fail loudly).
Usage: python3 test_client.py http://localhost:8765/mcp TOKEN [outdir]
Expects the two clips selftest.sh generates ("Solar build part 1" with captions, "no_captions_clip")."""
import asyncio
import base64
import sys
from pathlib import Path

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

URL, TOKEN = sys.argv[1], sys.argv[2]
OUT = Path(sys.argv[3] if len(sys.argv) > 3 else "test_out")
OUT.mkdir(parents=True, exist_ok=True)
failures: list[str] = []


def show(name, res) -> tuple[str, int]:
    """Print a tool result, save its images, return (text, image_count)."""
    imgs, texts = 0, []
    print(f"\n=== {name} {'(ERROR)' if res.is_error else ''}")
    for c in res.content:
        if c.type == "text":
            texts.append(c.text)
            print(c.text[:1500])
        elif c.type == "image":
            imgs += 1
            (OUT / f"{name}_{imgs}.jpg").write_bytes(base64.b64decode(c.data))
    if imgs:
        print(f"[{imgs} image(s) saved as {OUT}/{name}_N.jpg]")
    return "\n".join(texts), imgs


def check(cond: bool, what: str) -> None:
    print(f"  {'PASS' if cond else 'FAIL'}: {what}")
    if not cond:
        failures.append(what)


async def main():
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {TOKEN}"})
    async with Client(streamable_http_client(URL, http_client=http)) as c:
        tools = {t.name for t in (await c.list_tools()).tools}
        print("tools:", ", ".join(sorted(tools)))
        check(len(tools) == 11, f"11 tools listed (got {len(tools)})")

        text, _ = show("scan_library", await c.call_tool("scan_library", {}))
        check("scan of" in text, "scan_library ran")

        lst, _ = show("list_videos", await c.call_tool("list_videos", {"limit": 200}))
        ids = {}
        for line in lst.splitlines()[1:]:
            parts = [p.strip() for p in line.lstrip("- ").split("|")]
            if len(parts) >= 2:
                ids[parts[1]] = parts[0]
        vid, raw = ids.get("Solar build part 1"), ids.get("no_captions_clip")
        check(bool(vid and raw), "both self-test clips are in the library")
        if not (vid and raw):
            return

        info, _ = show("get_video_info", await c.call_tool("get_video_info", {"video_id": vid}))
        check('"segment_count": 4' in info, "sidecar captions parsed into 4 segments (rolling duplicates removed)")

        hit, _ = show("search_mppt", await c.call_tool("search_transcripts", {"query": "charge controller", "video_id": vid}))
        check("[00:10]" in hit, "search 'charge controller' hits at 00:10")
        phr, _ = show("search_phrase", await c.call_tool("search_transcripts", {"query": '"battery bank" OR inverter', "video_id": vid}))
        check("[00:00]" in phr and "[00:21]" in phr, "phrase + OR search finds both lines")
        pun, _ = show("search_punct", await c.call_tool("search_transcripts", {"query": "2/0 AWG?", "video_id": vid}))
        check("[00:00]" in pun, "punctuation in a query falls back instead of erroring")

        tr, _ = show("get_transcript", await c.call_tool("get_transcript", {"video_id": vid}))
        check(tr.count("\n") == 3 and "welcome back" in tr, "full transcript has 4 lines")
        rng, _ = show("get_transcript_range", await c.call_tool("get_transcript", {"video_id": vid, "start": "0:10", "end": "0:20"}))
        check(rng.startswith("[00:10]") and "\n" not in rng, "time-range transcript returns just the 00:10 line")

        _, n = show("frames", await c.call_tool("get_frames_at_timestamps",
                                                {"video_id": vid, "timestamps": ["5", "0:15", "25.5", "35"], "width": 480}))
        check(n == 4, f"4 frames returned (got {n})")
        sc, n = show("scenes", await c.call_tool("get_scene_frames", {"video_id": vid, "width": 384}))
        check(all(t in sc for t in ("00:00", "00:10", "00:20", "00:30")) and n == 4, "scene frames at the 3 cuts + start")
        _, n = show("contact_sheet", await c.call_tool("get_contact_sheet", {"video_id": vid, "cols": 4, "rows": 2}))
        check(n == 1, "contact sheet is one image")

        bad = await c.call_tool("get_transcript", {"video_id": "nope"})
        bt, _ = show("bad_id", bad)
        check(bad.is_error and "unknown video_id" in bt, "bad id gives a readable error, not a crash")
        nt, _ = show("no_transcript", await c.call_tool("get_transcript", {"video_id": raw}))
        check("no transcript" in nt, "video without captions reports no transcript")

        q, _ = show("transcribe_queue", await c.call_tool("transcribe", {"video_id": raw, "wait_seconds": 3,
                                                                          "prompt": "MPPT, PanelWorks"}))
        check("job " in q or "transcribed" in q, "transcribe (with vocabulary hint) queued a job")
        js, _ = show("job_status", await c.call_tool("job_status", {}))
        check("[" in js and "transcribe" in js, "job_status lists the job with timing")


asyncio.run(main())
print("\n" + ("SELFTEST PASS" if not failures else f"SELFTEST FAIL ({len(failures)}):\n  - " + "\n  - ".join(failures)))
sys.exit(1 if failures else 0)
