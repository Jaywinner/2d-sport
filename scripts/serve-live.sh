#!/usr/bin/env bash
# Start a self-contained demo instance: API, worker and dashboard on one host.
#
# This is the quickest way to show the studio to someone. It runs the offline
# providers, so it needs no credentials. For a deployment that survives a reboot
# of this machine, use docker/docker-compose.yml or a managed host as described
# in docs/DEPLOYMENT.md.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WEB_PORT="${WEB_PORT:-12000}"
API_PORT="${API_PORT:-12001}"
PUBLIC_URL="${PUBLIC_URL:-http://localhost:${WEB_PORT}}"
DATA_DIR="${DATA_DIR:-$ROOT/backend/var/live}"
ADMIN_EMAIL="${ADMIN_EMAIL:-studio@example.com}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:?set ADMIN_PASSWORD to the dashboard password}"
API_TOKEN="${BACKEND_API_TOKEN:-$(openssl rand -hex 16)}"

for binary in ffmpeg ffprobe espeak-ng node npx; do
  command -v "$binary" >/dev/null || { echo "missing required binary: $binary" >&2; exit 1; }
done

mkdir -p "$DATA_DIR/storage"

common_env=(
  DATABASE_PATH="$DATA_DIR/studio.db"
  STORAGE_DIR="$DATA_DIR/storage"
  PROVIDER_MODE=offline
  STORAGE_BACKEND=local
  RETENTION_DAYS="${RETENTION_DAYS:-7}"
  ADMIN_EMAIL="$ADMIN_EMAIL"
  ADMIN_PASSWORD="$ADMIN_PASSWORD"
  BACKEND_API_TOKEN="$API_TOKEN"
  PUBLIC_BASE_URL="$PUBLIC_URL"
  CORS_ORIGINS="$PUBLIC_URL,http://localhost:$WEB_PORT"
)

echo "api      : http://127.0.0.1:$API_PORT"
echo "dashboard: $PUBLIC_URL"
echo "sign in  : $ADMIN_EMAIL / (the password you passed in)"

(cd "$ROOT/backend" && env "${common_env[@]}" .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "$API_PORT") &
api_pid=$!
(cd "$ROOT/backend" && env "${common_env[@]}" .venv/bin/python -m app.worker) &
worker_pid=$!
(cd "$ROOT/frontend" && env BACKEND_URL="http://127.0.0.1:$API_PORT" BACKEND_API_TOKEN="$API_TOKEN" \
  npx next start -H 0.0.0.0 -p "$WEB_PORT") &
web_pid=$!

trap 'kill $api_pid $worker_pid $web_pid 2>/dev/null || true' INT TERM
wait
