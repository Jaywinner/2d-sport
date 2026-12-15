"""Asset bookkeeping: object storage plus the metadata rows that track expiry.

Every uploaded object is registered in ``storage_objects`` so cleanup can delete
it later, report sizes, and be retried safely. Nothing in this module writes to
disk paths that the browser can guess; access is always through signed URLs or
authenticated API calls.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from .security import iso, utcnow
from .settings import get_settings
from .storage import LocalStorage, StorageError, get_storage


def asset_key(episode_id: str, kind: str, filename: str) -> str:
    safe = os.path.basename(filename).replace(" ", "_")
    return f"episodes/{episode_id}/{kind}/{safe}"


def register_object(
    conn: sqlite3.Connection,
    key: str,
    *,
    episode_id: str | None,
    kind: str,
    size: int,
    expires_at: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO storage_objects(key, episode_id, kind, size_bytes, created_at, expires_at)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(key) DO UPDATE SET
            size_bytes=excluded.size_bytes,
            expires_at=COALESCE(excluded.expires_at, storage_objects.expires_at)
        """,
        (key, episode_id, kind, size, iso(), expires_at),
    )


def save_bytes(
    conn: sqlite3.Connection,
    episode_id: str,
    kind: str,
    filename: str,
    data: bytes,
    content_type: str | None = None,
    expires_at: str | None = None,
) -> str:
    key = asset_key(episode_id, kind, filename)
    storage = get_storage()
    info = storage.upload_bytes(key, data, content_type or mimetypes.guess_type(filename)[0])
    register_object(conn, key, episode_id=episode_id, kind=kind, size=info.size, expires_at=expires_at)
    return key


def save_file(
    conn: sqlite3.Connection,
    episode_id: str,
    kind: str,
    filename: str,
    path: str,
    content_type: str | None = None,
    expires_at: str | None = None,
) -> tuple[str, int]:
    key = asset_key(episode_id, kind, filename)
    storage = get_storage()
    info = storage.upload_file(key, path, content_type or mimetypes.guess_type(filename)[0])
    size = info.size or Path(path).stat().st_size
    register_object(conn, key, episode_id=episode_id, kind=kind, size=size, expires_at=expires_at)
    return key, size


def read_bytes(key: str) -> bytes:
    return get_storage().download_bytes(key)


def exists(key: str) -> bool:
    return get_storage().exists(key)


def signed_url(key: str) -> str:
    return get_storage().signed_url(key)


def delete_object(conn: sqlite3.Connection, key: str) -> bool:
    """Delete from storage and mark the row. Raises StorageError on provider failure."""
    storage = get_storage()
    deleted = storage.delete(key)
    conn.execute(
        "UPDATE storage_objects SET deleted_at=?, last_error=NULL WHERE key=?", (iso(), key)
    )
    return deleted


def record_delete_failure(conn: sqlite3.Connection, key: str, error: str) -> None:
    conn.execute(
        "UPDATE storage_objects SET delete_attempts=delete_attempts+1, last_error=? WHERE key=?",
        (error[:500], key),
    )


def set_episode_expiry(conn: sqlite3.Connection, episode_id: str, expires_at: str) -> None:
    conn.execute(
        "UPDATE storage_objects SET expires_at=? WHERE episode_id=? AND deleted_at IS NULL",
        (expires_at, episode_id),
    )


def episode_bytes(conn: sqlite3.Connection, episode_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(size_bytes),0) AS total FROM storage_objects "
        "WHERE episode_id=? AND deleted_at IS NULL",
        (episode_id,),
    ).fetchone()
    return int(row["total"] or 0)


def total_bytes(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(size_bytes),0) AS total FROM storage_objects WHERE deleted_at IS NULL"
    ).fetchone()
    return int(row["total"] or 0)


def storage_usage(conn: sqlite3.Connection) -> dict:
    settings = get_settings()
    used = total_bytes(conn)
    quota = settings.r2.quota_bytes if settings.storage_backend == "r2" else None
    rows = conn.execute(
        "SELECT kind, COUNT(*) AS objects, COALESCE(SUM(size_bytes),0) AS bytes "
        "FROM storage_objects WHERE deleted_at IS NULL GROUP BY kind ORDER BY bytes DESC"
    ).fetchall()
    return {
        "backend": settings.storage_backend,
        "used_bytes": used,
        "quota_bytes": quota,
        "quota_used_pct": round((used / quota) * 100, 1) if quota else None,
        "by_kind": [dict(row) for row in rows],
        "objects": conn.execute(
            "SELECT COUNT(*) AS n FROM storage_objects WHERE deleted_at IS NULL"
        ).fetchone()["n"],
    }


def has_capacity(conn: sqlite3.Connection, required_bytes: int = 0) -> tuple[bool, str]:
    """Guard so a full free tier pauses production instead of overflowing it."""
    settings = get_settings()
    if settings.storage_backend != "r2":
        return True, "local storage (no quota enforced)"
    used = total_bytes(conn)
    quota = settings.r2.quota_bytes
    if used + required_bytes >= quota:
        return False, (
            f"Storage quota reached: {used / 1024**3:.2f} GB of {quota / 1024**3:.2f} GB used. "
            "Delete expired episodes or raise R2_QUOTA_BYTES after checking your plan."
        )
    return True, "ok"


def materialise(key: str, dest_dir: str) -> str:
    """Return a local filesystem path for an object (needed by the renderer)."""
    storage = get_storage()
    target = Path(dest_dir) / Path(key).name
    if isinstance(storage, LocalStorage):
        source = storage.local_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if source != target:
            shutil.copyfile(source, target)
        return str(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    storage.download_to_file(key, str(target))
    return str(target)


def temp_dir(prefix: str = "fss-") -> str:
    path = tempfile.mkdtemp(prefix=prefix)
    return path


def expires_in_days(days: int, start: datetime | None = None) -> str:
    return iso((start or utcnow()) + timedelta(days=days))


def probe_assets(conn: sqlite3.Connection, episode_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT key, kind, size_bytes, created_at, expires_at, deleted_at FROM storage_objects "
        "WHERE episode_id=? ORDER BY created_at",
        (episode_id,),
    ).fetchall()
    return [dict(row) for row in rows]


__all__ = [
    "StorageError",
    "asset_key",
    "delete_object",
    "episode_bytes",
    "exists",
    "expires_in_days",
    "has_capacity",
    "materialise",
    "probe_assets",
    "read_bytes",
    "record_delete_failure",
    "register_object",
    "save_bytes",
    "save_file",
    "set_episode_expiry",
    "signed_url",
    "storage_usage",
    "temp_dir",
    "total_bytes",
]
