"""Settings the operator can change from the dashboard without a redeploy.

Environment variables stay the deployment defaults. These overrides sit on top of
them, so a phone can switch providers, point at a renamed Gemini model or paste a
fresh key while the worker keeps running. Non-secret values live in SQLite; the
API key and the password hash live in :mod:`app.secrets_store`.

The API process and the worker are separate processes, so the cache is short-lived
and keyed by a fingerprint of the effective credentials: a write in one process is
visible to the other within a few seconds, and a rotated key rebuilds providers
instead of reusing the old client.
"""

from __future__ import annotations

import dataclasses
import hashlib
import threading
import time
from typing import Any

from . import secrets_store
from .db import connect
from .security import iso
from .settings import CloudflareImageConfig, GeminiConfig, get_settings

# Only these may be overridden. Anything else in the table is ignored, so a stray
# row cannot rewrite arbitrary settings.
MODE_KEYS = {"provider_mode", "text_provider", "vision_provider", "image_provider", "tts_provider"}
MODEL_KEYS = {
    "cloudflare_account_id",
    "cloudflare_image_model",
    "cloudflare_text_model",
    "cloudflare_vision_model",
    "gemini_text_model",
    "gemini_vision_model",
    "gemini_image_model",
    "gemini_tts_model",
    "gemini_tts_voice",
}
ALLOWED_KEYS = MODE_KEYS | MODEL_KEYS

_CACHE_TTL = 5.0
_lock = threading.Lock()
_cache: tuple[float, dict[str, str]] | None = None


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def overrides() -> dict[str, str]:
    """Current overrides, cached briefly to keep the pipeline off the database."""
    global _cache
    with _lock:
        if _cache and (time.monotonic() - _cache[0]) < _CACHE_TTL:
            return _cache[1]
    try:
        with connect() as conn:
            rows = conn.execute("SELECT key, value FROM runtime_settings").fetchall()
        values = {row["key"]: row["value"] for row in rows if row["key"] in ALLOWED_KEYS}
    except Exception:
        # A missing table during a migration, or a locked database, must not stop a
        # job: fall back to the environment, which is always valid.
        values = {}
    with _lock:
        _cache = (time.monotonic(), values)
    return values


def set_overrides(values: dict[str, str | None], actor: str) -> dict[str, str]:
    """Write the given overrides. ``None`` or an empty string removes one."""
    unknown = set(values) - ALLOWED_KEYS
    if unknown:
        raise ValueError(f"Unknown setting(s): {', '.join(sorted(unknown))}")
    with connect() as conn:
        for key, value in values.items():
            if value is None or value == "":
                conn.execute("DELETE FROM runtime_settings WHERE key=?", (key,))
            else:
                conn.execute(
                    "INSERT INTO runtime_settings(key, value, updated_by, updated_at) VALUES(?,?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                    "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                    (key, value.strip(), actor, iso()),
                )
    invalidate()
    return overrides()


# --- effective values ---------------------------------------------------------

def provider_mode() -> str:
    return overrides().get("provider_mode") or get_settings().provider_mode


def capability(kind: str) -> str:
    """Per-capability provider, falling back to the mode."""
    return overrides().get(f"{kind}_provider") or getattr(get_settings(), f"{kind}_provider") or provider_mode()


def ai_caps() -> dict[str, int]:
    """Daily AI caps, with the local guard lifted where the vendor meters Neurons.

    The caps exist to stop the studio before a small free tier refuses it. Workers
    AI meters Neurons for a whole day and answers 429 when they are gone, so a
    second local cap only turns a workable allowance into a blocked episode: a
    twenty-scene episode needs twenty inspections and one more call per retry.
    Narration keeps its cap, because Gemini TTS counts requests, not neurons.
    """
    caps = dict(get_settings().ai_caps())
    for kind in ("text", "vision", "image"):
        if capability(kind) == "cloudflare":
            caps[kind] = 0
    return caps


def gemini_api_key() -> str | None:
    return secrets_store.get("gemini_api_key") or get_settings().gemini.api_key


def gemini_key_source() -> str | None:
    if secrets_store.get("gemini_api_key"):
        return "dashboard"
    if get_settings().gemini.api_key:
        return "environment"
    return None


def gemini_config() -> GeminiConfig:
    """The Gemini configuration with dashboard overrides applied."""
    base = get_settings().gemini
    values = overrides()
    changes: dict[str, Any] = {"api_key": gemini_api_key()}
    for key, field in (
        ("gemini_text_model", "text_model"),
        ("gemini_vision_model", "vision_model"),
        ("gemini_image_model", "image_model"),
        ("gemini_tts_model", "tts_model"),
        ("gemini_tts_voice", "tts_voice"),
    ):
        if values.get(key):
            changes[field] = values[key]
    return dataclasses.replace(base, **changes)


def cloudflare_api_token() -> str | None:
    return secrets_store.get("cloudflare_api_token") or get_settings().cloudflare.api_token


def cloudflare_token_source() -> str | None:
    if secrets_store.get("cloudflare_api_token"):
        return "dashboard"
    if get_settings().cloudflare.api_token:
        return "environment"
    return None


def cloudflare_config() -> CloudflareImageConfig:
    """Workers AI configuration with dashboard overrides applied."""
    base = get_settings().cloudflare
    values = overrides()
    changes: dict[str, Any] = {"api_token": cloudflare_api_token()}
    if values.get("cloudflare_account_id"):
        changes["account_id"] = values["cloudflare_account_id"]
    if values.get("cloudflare_image_model"):
        changes["model"] = values["cloudflare_image_model"]
    if values.get("cloudflare_text_model"):
        changes["text_model"] = values["cloudflare_text_model"]
    if values.get("cloudflare_vision_model"):
        changes["vision_model"] = values["cloudflare_vision_model"]
    return dataclasses.replace(base, **changes)


def password_hash() -> str | None:
    """A password hash set from the dashboard, which wins over the environment."""
    return secrets_store.get("admin_password_hash")


def credential_fingerprint() -> str:
    """Short digest of the effective credentials, for cache invalidation."""
    material = (
        f"{gemini_api_key() or ''}|{cloudflare_api_token() or ''}|"
        f"{password_hash() or ''}"
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def describe() -> dict[str, Any]:
    values = overrides()
    return {
        "provider_mode": provider_mode(),
        "provider_mode_source": "dashboard" if values.get("provider_mode") else "environment",
        "capabilities": {
            kind: capability(kind) for kind in ("text", "vision", "image", "tts")
        },
        "gemini": {
            "key_set": bool(gemini_api_key()),
            "key_source": gemini_key_source(),
            "key_hint": secrets_store.hint(gemini_api_key()),
            "models": {
                "text": gemini_config().text_model,
                "vision": gemini_config().vision_model,
                "image": gemini_config().image_model,
                "tts": gemini_config().tts_model,
                "voice": gemini_config().tts_voice,
            },
        },
        "cloudflare": {
            "configured": bool(cloudflare_config().configured),
            "account_id": cloudflare_config().account_id or "",
            "account_id_source": (
                "dashboard" if values.get("cloudflare_account_id") else "environment"
            ),
            "token_set": bool(cloudflare_api_token()),
            "token_source": cloudflare_token_source(),
            "token_hint": secrets_store.hint(cloudflare_api_token()),
            "model": cloudflare_config().model,
            "model_source": (
                "dashboard" if values.get("cloudflare_image_model") else "environment"
            ),
            "text_model": cloudflare_config().text_model,
            "text_model_source": (
                "dashboard" if values.get("cloudflare_text_model") else "environment"
            ),
            "vision_model": cloudflare_config().vision_model,
            "vision_model_source": (
                "dashboard" if values.get("cloudflare_vision_model") else "environment"
            ),
        },
        "password": {
            "from_dashboard": bool(password_hash()),
            "source": "dashboard" if password_hash() else "environment",
        },
        "overrides": values,
    }
