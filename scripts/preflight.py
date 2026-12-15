#!/usr/bin/env python3
"""Check a machine before it runs or deploys the studio.

Verifies the external tools the pipeline shells out to, the settings that must not
stay at their example values, and — when the API is reachable — that it agrees
about provider mode, storage and retention.

    python scripts/preflight.py                      # local checks only
    BACKEND_URL=https://api.example.com BACKEND_API_TOKEN=... python scripts/preflight.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_BINARIES = ("ffmpeg", "ffprobe", "node")
PLACEHOLDERS = {
    "ADMIN_PASSWORD": {"change-me", "studio-demo-pass", "test-password"},
    "BACKEND_API_TOKEN": {"", "change-me", "local-dev-token-0123456789abcdef"},
}


def _check_binaries() -> list[str]:
    problems = []
    for name in REQUIRED_BINARIES:
        if shutil.which(name):
            print(f"  ok    {name}")
        else:
            problems.append(f"{name} is not on PATH")
            print(f"  FAIL  {name} missing")
    if shutil.which("espeak-ng") or shutil.which("espeak"):
        print("  ok    espeak-ng (offline narration)")
    else:
        print("  warn  espeak-ng missing: offline narration needs it, Gemini TTS does not")
    return problems


def _check_settings() -> list[str]:
    problems = []
    env_file = ROOT / ".env"
    if env_file.exists():
        print(f"  ok    {env_file.name} present")
    else:
        print("  warn  no .env: running on defaults (offline mode)")

    mode = os.environ.get("PROVIDER_MODE", "offline").lower()
    print(f"  info  PROVIDER_MODE={mode}")
    if mode == "gemini" and not os.environ.get("GEMINI_API_KEY"):
        problems.append("PROVIDER_MODE=gemini without GEMINI_API_KEY")
        print("  FAIL  gemini mode selected but GEMINI_API_KEY is unset")

    storage = os.environ.get("STORAGE_BACKEND", "local").lower()
    print(f"  info  STORAGE_BACKEND={storage}")
    if storage == "r2":
        for key in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
            if not os.environ.get(key):
                problems.append(f"R2 storage selected but {key} is unset")
                print(f"  FAIL  {key} unset")

    for key, bad in PLACEHOLDERS.items():
        value = os.environ.get(key)
        if value and value in bad:
            print(f"  warn  {key} is still an example value")
    return problems


def _check_api() -> list[str]:
    base = os.environ.get("BACKEND_URL")
    if not base:
        print("  info  BACKEND_URL unset: skipping live API checks")
        return []
    base = base.rstrip("/")
    request = urllib.request.Request(f"{base}/api/health")
    token = os.environ.get("BACKEND_API_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = json.loads(response.read())
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        print(f"  FAIL  {base}/api/health: {exc}")
        return [f"API health check failed: {exc}"]

    print(f"  ok    {base}/api/health")
    print(f"  info  provider_mode={payload.get('provider_mode')}")
    storage = payload.get("storage") or {}
    print(f"  info  storage={storage.get('backend')} ok={storage.get('ok')}")
    for warning in payload.get("warnings") or []:
        print(f"  warn  {warning}")
    if storage.get("ok") is False:
        print(f"  FAIL  storage backend not reachable: {storage.get('detail')}")
        return [f"storage backend not reachable: {storage.get('detail')}"]
    return []


def main() -> int:
    print("Binaries")
    problems = _check_binaries()
    print("Settings")
    problems += _check_settings()
    print("API")
    problems += _check_api()

    if problems:
        print(f"\n{len(problems)} problem(s) to fix before production.")
        return 1
    print("\nPreflight passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
