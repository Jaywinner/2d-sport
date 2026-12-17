#!/usr/bin/env bash
# Download the keyless model files the free provider stack needs.
#
# Both files live on Hugging Face and are fetched once. Nothing here needs an
# account, a token or a card. Re-running is safe: existing files are kept unless
# --force is passed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODELS_DIR="${LOCAL_LLM_DIR:-$ROOT/backend/var/models}"
VOICES_DIR="${PIPER_DIR:-$ROOT/backend/var/voices}"
LLM_FILE="qwen2.5-3b-instruct-q4_k_m.gguf"
VOICE="en_GB-alan-medium"
FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

LLM_URL="https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/$LLM_FILE"
VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium"

fetch() {
  local url="$1" target="$2" minimum="$3"
  if [ -f "$target" ] && [ "$FORCE" -eq 0 ]; then
    local size
    size=$(stat -c %s "$target")
    if [ "$size" -ge "$minimum" ]; then
      echo "kept   $(basename "$target") ($((size / 1024 / 1024)) MB)"
      return
    fi
    echo "small  $(basename "$target") — refetching"
  fi
  echo "fetch  $(basename "$target")"
  curl -fL --retry 3 --retry-delay 5 -o "$target.part" "$url"
  mv "$target.part" "$target"
  echo "done   $(basename "$target") ($(($(stat -c %s "$target") / 1024 / 1024)) MB)"
}

mkdir -p "$MODELS_DIR" "$VOICES_DIR"
fetch "$LLM_URL" "$MODELS_DIR/$LLM_FILE" 1000000000
fetch "$VOICE_URL/$VOICE.onnx" "$VOICES_DIR/$VOICE.onnx" 10000000
fetch "$VOICE_URL/$VOICE.onnx.json" "$VOICES_DIR/$VOICE.onnx.json" 1000

echo
echo "Local text model:  LOCAL_LLM_MODEL=$MODELS_DIR/$LLM_FILE"
echo "Piper voice:       PIPER_VOICE_MODEL=$VOICES_DIR/$VOICE.onnx"
echo "The Piper config next to the voice file is required; keep the two together."
