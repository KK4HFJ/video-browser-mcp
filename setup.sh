#!/usr/bin/env bash
# First-time setup on the Pi: make folders, create .env with a random token, build, start, health-check.
# Safe to re-run: keeps an existing .env, rebuilds the image, restarts the container.
set -euo pipefail
cd "$(dirname "$0")"

mkdir -p videos data

if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s/^VB_TOKEN=.*/VB_TOKEN=$(openssl rand -hex 32)/" .env
  echo ">> created .env with a new random VB_TOKEN"
else
  echo ">> keeping existing .env"
fi

echo ">> building image (first build on a Pi 5: ~5-10 min)"
docker compose up -d --build

PORT=$(grep '^VB_HOST_PORT=' .env | cut -d= -f2 || true)
PORT=${PORT:-8765}

echo ">> waiting for the server on port $PORT"
for i in $(seq 1 45); do
  if curl -fs localhost:$PORT/health; then echo; break; fi
  sleep 2
  if [ "$i" = 45 ]; then echo "!! not healthy — run: docker compose logs --tail 50"; exit 1; fi
done

TOKEN=$(grep '^VB_TOKEN=' .env | cut -d= -f2)
IP=$(hostname -I | awk '{print $1}')
cat <<EOF

== Up. Endpoint: http://$IP:$PORT/mcp ==

Claude Code (run on your laptop):
  claude mcp add -s user --transport http video-browser http://$IP:$PORT/mcp --header "Authorization: Bearer $TOKEN"

n8n MCP Client Tool:
  Endpoint  http://$IP:$PORT/mcp     Transport  HTTP Streamable
  Auth      Bearer   token = (VB_TOKEN in $(pwd)/.env)

Next: ./selftest.sh
EOF
