"""Smoke test: drive every tool over streamable HTTP like Claude / n8n would.
Usage: python3 test_client.py http://localhost:8765/mcp TOKEN [outdir]"""
import asyncio
import base64
import sys
from pathlib import Path

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

URL, TOKEN = sys.argv[1], sys.argv[2]
OUT = Path(sys.argv[3] if len(sys.argv) > 3 else "test_out")
OUT.mkdir(exist_ok=True)


def show(name, res):
    imgs = 0
    print(f"\n=== {name} {'(ERROR)' if res.is_error else ''}")
    for c in res.content:
        if c.type == "text":
            print(c.text[:1500])
        elif c.type == "image":
            imgs += 1
            p = OUT / f"{name}_{imgs}.jpg"
            p.write_bytes(base64.b64decode(c.data))
    if imgs:
        print(f"[{imgs} image(s) saved as {OUT}/{name}_N.jpg]")


async def main():
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {TOKEN}"})
    async with Client(streamable_http_client(URL, http_client=http)) as c:
        tools = await c.list_tools()
        print("tools:", ", ".join(t.name for t in tools.tools))
        show("scan_library", await c.call_tool("scan_library", {}))
        lst = await c.call_tool("list_videos", {})
        show("list_videos", lst)
        text = lst.content[0].text
        ids = {line.split("|")[1].strip(): line.split("|")[0].strip("- ").strip() for line in text.splitlines()[1:]}
        vid = ids["Solar build part 1"]
        raw = ids["no_captions_clip"]
        show("get_video_info", await c.call_tool("get_video_info", {"video_id": vid}))
        show("search_mppt", await c.call_tool("search_transcripts", {"query": "charge controller"}))
        show("search_phrase", await c.call_tool("search_transcripts", {"query": '"battery bank" OR inverter'}))
        show("search_punct", await c.call_tool("search_transcripts", {"query": "2/0 AWG?"}))
        show("get_transcript", await c.call_tool("get_transcript", {"video_id": vid}))
        show("get_transcript_range", await c.call_tool("get_transcript", {"video_id": vid, "start": "0:10", "end": "0:20"}))
        show("frames", await c.call_tool("get_frames_at_timestamps",
                                         {"video_id": vid, "timestamps": ["5", "0:15", "25.5", "35"], "width": 480}))
        show("scenes", await c.call_tool("get_scene_frames", {"video_id": vid, "width": 384}))
        show("contact_sheet", await c.call_tool("get_contact_sheet", {"video_id": vid, "cols": 4, "rows": 2}))
        show("bad_id", await c.call_tool("get_transcript", {"video_id": "nope"}))
        show("no_transcript", await c.call_tool("get_transcript", {"video_id": raw}))
        show("transcribe_queue", await c.call_tool("transcribe", {"video_id": raw, "wait_seconds": 3}))
        show("job_status", await c.call_tool("job_status", {}))


asyncio.run(main())
