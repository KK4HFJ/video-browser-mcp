#!/usr/bin/env bash
# Builds two 40 s test clips inside the container (one with captions, one without),
# then calls every MCP tool over HTTP with the real client. Output frames land in ./data/selftest_out.
# Cleanup afterwards:  sudo rm -rf videos/_selftest data/selftest_out   then run scan_library.
set -euo pipefail
cd "$(dirname "$0")"
TOKEN=$(grep '^VB_TOKEN=' .env | cut -d= -f2)

mkdir -p videos/_selftest
cat > "videos/_selftest/Solar build part 1.en.vtt" <<'EOF'
WEBVTT
Kind: captions
Language: en

00:00:00.500 --> 00:00:03.000
welcome back to the homestead

00:00:03.000 --> 00:00:05.000
welcome back to the homestead
today we wire the battery bank

00:00:05.000 --> 00:00:09.000
today we wire the battery bank
using 2/0 AWG cable.

00:00:10.500 --> 00:00:14.000
<00:00:10.500><c>this</c><00:00:11.000><c> is the MPPT charge controller</c>

00:00:14.000 --> 00:00:18.000
this is the MPPT charge controller
it takes 150 volts open circuit max.

00:00:21.000 --> 00:00:25.000
now let's look at the RGB pattern &amp; the inverter settings.

00:00:31.000 --> 00:00:36.000
finally the color bars mean we're done. Thanks for watching.
EOF

echo ">> generating test clips with ffmpeg inside the container"
docker compose exec -T video-browser bash -c '
cd /media/videos/_selftest &&
ffmpeg -v error -y \
 -f lavfi -i "testsrc2=s=640x360:r=15:d=10" \
 -f lavfi -i "color=c=darkgreen:s=640x360:r=15:d=10" \
 -f lavfi -i "rgbtestsrc=s=640x360:r=15:d=10" \
 -f lavfi -i "smptebars=s=640x360:r=15:d=10" \
 -f lavfi -i "sine=f=440:d=40" \
 -filter_complex "[1]drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:text=SOLAR CHARGE CONTROLLER:fontsize=32:fontcolor=white:x=(w-tw)/2:y=(h-th)/2[g];[0][g][2][3]concat=n=4:v=1:a=0[v]" \
 -map "[v]" -map 4 -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -shortest "Solar build part 1.mp4" &&
cp "Solar build part 1.mp4" no_captions_clip.mp4 && ls -la'

echo ">> calling every tool over MCP"
docker compose exec -T video-browser python test_client.py http://localhost:8765/mcp "$TOKEN" /data/selftest_out

echo
echo ">> The Whisper job on no_captions_clip downloads the model on first run. Check it in a minute with:"
echo "   docker compose exec -T video-browser python -c \"import sqlite3;print(*sqlite3.connect('/data/library.db').execute('select kind,status,result,error from jobs order by created desc limit 3'),sep='\\n')\""
echo ">> Frames saved to ./data/selftest_out/ (contact_sheet_1.jpg is the one to eyeball)"
