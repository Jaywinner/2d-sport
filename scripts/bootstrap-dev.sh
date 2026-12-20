#!/usr/bin/env bash
# Install what a fresh container needs before scripts/serve-live.sh will start.
#
# A recycled sandbox loses the system packages but keeps the workspace, so this
# restores ffmpeg, ffprobe and espeak-ng and then checks the language deps. Safe
# to run repeatedly: it only installs what is missing.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

packages=()
command -v ffmpeg >/dev/null || packages+=("ffmpeg")
command -v ffprobe >/dev/null || packages+=("ffmpeg")
command -v espeak-ng >/dev/null || packages+=("espeak-ng")

if ((${#packages[@]})); then
  SUDO=""
  if [[ $EUID -ne 0 ]]; then SUDO="sudo"; fi
  echo "installing: ${packages[*]}"
  $SUDO apt-get update -qq
  $SUDO apt-get install -y -qq "${packages[@]}"
fi

if [[ ! -x "$ROOT/backend/.venv/bin/python" ]]; then
  echo "creating backend virtualenv"
  python3 -m venv "$ROOT/backend/.venv"
fi
# The venv may be built by uv, which installs no pip of its own.
if "$ROOT/backend/.venv/bin/python" -c "import fastapi, pytest" >/dev/null 2>&1; then
  echo "backend dependencies present"
elif "$ROOT/backend/.venv/bin/python" -m pip --version >/dev/null 2>&1; then
  "$ROOT/backend/.venv/bin/python" -m pip install -q -r "$ROOT/backend/requirements.txt"
else
  echo "backend dependencies missing and the venv has no pip: reinstall it with uv" >&2
  exit 1
fi

if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
  echo "installing frontend dependencies"
  (cd "$ROOT/frontend" && npm ci --silent)
fi

if [[ ! -d "$ROOT/remotion/node_modules" ]]; then
  echo "installing remotion dependencies"
  (cd "$ROOT/remotion" && npm ci --silent)
fi

"$ROOT/backend/.venv/bin/python" "$ROOT/scripts/preflight.py"
echo "ready: run scripts/serve-live.sh"
