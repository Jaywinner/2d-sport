#!/usr/bin/env bash
# Start a self-contained demo instance: API, worker and dashboard on one host.
#
# This is the quickest way to show the studio to someone. It runs the offline
# providers, so it needs no credentials. For a deployment that survives a reboot
# of this machine, use docker/docker-compose.yml or a managed host as described
# in docs/DEPLOYMENT.md.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Optional local credentials file, gitignored. Read literally (KEY=value per line)
# rather than sourced, so a stray line in it cannot run commands.
ENV_FILE="${ENV_FILE:-$ROOT/.env.live}"
if [[ -f "$ENV_FILE" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" =~ ^[[:space:]]*$ ]] && continue
    [[ "$line" != *=* ]] && continue
    key="${line%%=*}"
    value="${line#*=}"
    key="${key//[[:space:]]/}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    # Strip one layer of matching quotes.
    if [[ "$value" == \"*\" || "$value" == \'*\' ]]; then value="${value:1:${#value}-2}"; fi
    export "$key=$value"
  done < "$ENV_FILE"
  echo "env      : loaded $ENV_FILE"
fi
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
  PROVIDER_MODE="${PROVIDER_MODE:-offline}"
  STORAGE_BACKEND=local
  RETENTION_DAYS="${RETENTION_DAYS:-7}"
  ADMIN_EMAIL="$ADMIN_EMAIL"
  ADMIN_PASSWORD="$ADMIN_PASSWORD"
  BACKEND_API_TOKEN="$API_TOKEN"
  PUBLIC_BASE_URL="$PUBLIC_URL"
  CORS_ORIGINS="$PUBLIC_URL,http://localhost:$WEB_PORT"
)

# Provider credentials pass through only when set, so the offline default stays
# offline instead of half-configured.
for var in IMAGE_PROVIDER TEXT_PROVIDER VISION_PROVIDER TTS_PROVIDER \
  GEMINI_API_KEY GEMINI_BASE_URL GEMINI_API_VERSION \
  GEMINI_TEXT_MODEL GEMINI_VISION_MODEL GEMINI_IMAGE_MODEL GEMINI_TTS_MODEL GEMINI_TTS_VOICE \
  CLOUDFLARE_ACCOUNT_ID CLOUDFLARE_API_TOKEN CLOUDFLARE_IMAGE_MODEL CLOUDFLARE_IMAGE_STEPS \
  CLOUDFLARE_TEXT_MODEL CLOUDFLARE_VISION_MODEL CLOUDFLARE_TIMEOUT \
  POLLINATIONS_TOKEN POLLINATIONS_TEXT_MODEL POLLINATIONS_IMAGE_MODEL POLLINATIONS_TIMEOUT \
  PIPER_VOICE_MODEL PIPER_VOICE \
  LOCAL_LLM_MODEL LOCAL_LLM_CTX LOCAL_LLM_THREADS LOCAL_LLM_MAX_TOKENS LOCAL_LLM_TEMPERATURE \
  QUOTA_TEXT_PER_DAY QUOTA_VISION_PER_DAY QUOTA_IMAGE_PER_DAY QUOTA_TTS_PER_DAY; do
  [[ -n "${!var:-}" ]] && common_env+=("$var=${!var}")
done

echo "providers: mode=${PROVIDER_MODE:-offline} image=${IMAGE_PROVIDER:-follows mode}"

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
