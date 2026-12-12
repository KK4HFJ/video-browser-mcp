#!/usr/bin/env bash
# Stdio transport check: starts the server with VB_TRANSPORT=stdio (no port, no token),
# sends an MCP handshake + tools/list over stdin, and checks all 11 tools come back.
# This is how directories such as Glama, and clients that launch the server themselves, talk to it.
#
#   ./selftest_stdio.sh                 # builds the image, then runs it with docker run -i
#   SERVER_CMD="python3 server.py" ./selftest_stdio.sh   # same check without Docker
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${SERVER_CMD:-}" ]; then
  docker build -q -t video-browser-mcp:stdio . >/dev/null
  SERVER_CMD="docker run -i --rm -e VB_TRANSPORT=stdio --no-healthcheck video-browser-mcp:stdio"
fi

out=$(
  {
    echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"selftest-stdio","version":"1"}}}'
    echo '{"jsonrpc":"2.0","method":"notifications/initialized"}'
    echo '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
    sleep "${STDIO_WAIT:-8}"   # keep stdin open until the server has answered
  } | VB_TRANSPORT=stdio timeout 120 $SERVER_CMD 2>/dev/null || true
)

fail=0
echo "$out" | grep -q '"id":1' && echo "PASS initialize answered" || { echo "FAIL no initialize reply"; fail=1; }
for t in scan_library list_videos get_video_info ingest_url transcribe job_status search_transcripts \
         get_transcript get_frames_at_timestamps get_scene_frames get_contact_sheet; do
  echo "$out" | grep -q "\"name\":\"$t\"" || { echo "FAIL tool missing: $t"; fail=1; }
done
[ $fail -eq 0 ] && echo "PASS 11 tools listed over stdio"
# every stdout line must be JSON-RPC; anything else would corrupt the protocol
bad=$(echo "$out" | grep -v '^{"jsonrpc"' | grep -c . || true)
[ "$bad" -eq 0 ] && echo "PASS stdout is clean JSON-RPC" || { echo "FAIL $bad non-JSON line(s) on stdout"; fail=1; }

if [ $fail -eq 0 ]; then echo "STDIO SELFTEST PASS"; else echo "STDIO SELFTEST FAIL"; echo "$out" | head -c 2000; exit 1; fi
