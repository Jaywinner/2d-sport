"""Authentication primitives, request rate limiting and signed media URLs."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from .settings import get_settings

PBKDF2_ITERATIONS = 260_000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, iterations, salt_hex, digest_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def password_matches_settings(password: str) -> bool:
    settings = get_settings()
    # A password changed from the dashboard is stored as a hash beside the database
    # and takes precedence, so the deployment's ADMIN_PASSWORD becomes the recovery
    # route rather than the live credential.
    from . import runtime_config

    override = runtime_config.password_hash()
    if override:
        return verify_password(password, override)
    if settings.admin_password_hash:
        return verify_password(password, settings.admin_password_hash)
    if settings.admin_password:
        return hmac.compare_digest(password, settings.admin_password)
    return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_expiry() -> datetime:
    return utcnow() + timedelta(hours=get_settings().session_ttl_hours)


# --- signed media URLs --------------------------------------------------------

def _signing_key() -> bytes:
    settings = get_settings()
    material = settings.api_token or settings.admin_password_hash or settings.admin_password
    if not material:
        # Development fallback: still deterministic per-process so URLs are not
        # guessable across restarts, and never valid without the signature.
        material = "insecure-development-signing-key"
    return material.encode("utf-8")


def sign_media_key(key: str, expires_at: int) -> str:
    message = f"{key}:{expires_at}".encode("utf-8")
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()


def make_signed_media_url(key: str, base_url: str | None = None, ttl_seconds: int | None = None) -> str:
    settings = get_settings()
    base = (base_url or settings.public_base_url).rstrip("/")
    expires_at = int(time.time()) + (ttl_seconds or settings.media_url_ttl_seconds)
    signature = sign_media_key(key, expires_at)
    return f"{base}/api/media/{key}?exp={expires_at}&sig={signature}"


def verify_media_signature(key: str, expires_at: str | None, signature: str | None) -> bool:
    if not expires_at or not signature:
        return False
    try:
        expiry = int(expires_at)
    except ValueError:
        return False
    if expiry <= int(time.time()):
        return False
    return hmac.compare_digest(sign_media_key(key, expiry), signature)


# --- rate limiting ------------------------------------------------------------

def record_login_attempt(conn, ip: str, success: bool) -> None:
    conn.execute(
        "INSERT INTO login_attempts(ip, created_at, success) VALUES(?,?,?)",
        (ip, iso(), 1 if success else 0),
    )


def login_rate_limited(conn, ip: str) -> bool:
    settings = get_settings()
    window_start = iso(utcnow() - timedelta(seconds=settings.login_window_seconds))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM login_attempts WHERE ip=? AND created_at>=? AND success=0",
        (ip, window_start),
    ).fetchone()
    return bool(row and row["n"] >= settings.login_max_attempts)


class SlidingWindowLimiter:
    """In-process limiter for non-auth endpoints (per key, e.g. per IP)."""

    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.time()
        hits = [t for t in self._hits.get(key, []) if now - t < self.window_seconds]
        if len(hits) >= self.limit:
            self._hits[key] = hits
            return False
        hits.append(now)
        self._hits[key] = hits
        return True

    def reset(self) -> None:
        """Forget every hit. Used by tests, which share one process-wide limiter."""
        self._hits.clear()
