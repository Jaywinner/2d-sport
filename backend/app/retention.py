"""Temporary-media retention and cleanup.

Policy
------
* Completed episodes: objects expire ``RETENTION_DAYS`` after the video passed QA
  (never from submission time). Their promised window is never shortened by a
  later job failing.
* Failed or abandoned episodes: objects are removed after ``FAILED_RETENTION_HOURS``
  so broken runs do not accumulate.
* Active episodes are never touched.
* Deletion is idempotent and retried up to ``CLEANUP_MAX_DELETE_ATTEMPTS``.
* Every run is logged in ``cleanup_runs`` and visible to administrators.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from typing import Any

from .security import iso, parse_iso, utcnow
from .settings import get_settings
from .storage import StorageError, get_storage

ACTIVE_STATUSES = {
    "QUEUED",
    "RESEARCHING",
    "SCRIPTING",
    "STORYBOARDING",
    "GENERATING_IMAGES",
    "INSPECTING_IMAGES",
    "GENERATING_NARRATION",
    "RENDERING",
    "INSPECTING_VIDEO",
    "AWAITING_APPROVAL",
    "APPROVED",
    "UPLOADING",
}

FAILED_STATUSES = {"FAILED", "BLOCKED"}


def _active_episode_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT id FROM episodes WHERE status IN ({}) AND deleted_at IS NULL".format(
            ",".join("?" for _ in ACTIVE_STATUSES)
        ),
        tuple(ACTIVE_STATUSES),
    ).fetchall()
    return {row["id"] for row in rows}


def run_cleanup(
    conn: sqlite3.Connection, *, now: str | None = None, dry_run: bool = False
) -> dict[str, Any]:
    settings = get_settings()
    moment = now or iso()
    run_id = conn.execute(
        "INSERT INTO cleanup_runs(started_at, status) VALUES(?, 'RUNNING')", (moment,)
    ).lastrowid
    storage = get_storage()
    protected = _active_episode_ids(conn)
    deleted: list[str] = []
    failures: list[dict[str, str]] = []
    bytes_freed = 0

    candidates = conn.execute(
        "SELECT * FROM storage_objects WHERE deleted_at IS NULL AND delete_attempts < ? "
        "ORDER BY created_at",
        (settings.cleanup_max_delete_attempts,),
    ).fetchall()

    for row in candidates:
        key = row["key"]
        episode_id = row["episode_id"]
        if episode_id and episode_id in protected:
            continue
        if not _is_deletable(conn, row, moment, settings):
            continue
        if dry_run:
            deleted.append(key)
            bytes_freed += int(row["size_bytes"] or 0)
            continue
        try:
            storage.delete(key)
            conn.execute(
                "UPDATE storage_objects SET deleted_at=?, last_error=NULL WHERE key=?", (moment, key)
            )
            deleted.append(key)
            bytes_freed += int(row["size_bytes"] or 0)
        except (StorageError, Exception) as exc:  # noqa: BLE001 - record and continue
            conn.execute(
                "UPDATE storage_objects SET delete_attempts=delete_attempts+1, last_error=? WHERE key=?",
                (str(exc)[:500], key),
            )
            failures.append({"key": key, "error": str(exc)[:300]})

    purged_metadata = _purge_expired_metadata(conn, moment, settings, dry_run=dry_run)
    _mark_expired_episodes(conn, moment, dry_run=dry_run)

    status = "COMPLETED" if not failures else "COMPLETED_WITH_ERRORS"
    conn.execute(
        "UPDATE cleanup_runs SET finished_at=?, deleted_count=?, failed_count=?, bytes_freed=?, "
        "details=?, status=? WHERE id=?",
        (
            iso(),
            len(deleted),
            len(failures),
            bytes_freed,
            json.dumps(
                {
                    "deleted": deleted[:200],
                    "failures": failures[:50],
                    "purged_metadata": purged_metadata,
                    "dry_run": dry_run,
                }
            ),
            status,
            run_id,
        ),
    )
    return {
        "run_id": run_id,
        "deleted": len(deleted),
        "failed": len(failures),
        "bytes_freed": bytes_freed,
        "status": status,
        "dry_run": dry_run,
    }


def _is_deletable(
    conn: sqlite3.Connection, row: sqlite3.Row, moment: str, settings
) -> bool:
    episode_id = row["episode_id"]
    episode = None
    if episode_id:
        found = conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        episode = dict(found) if found else None

    expires_at = parse_iso(row["expires_at"])
    moment_dt = parse_iso(moment) or utcnow()

    if expires_at and expires_at <= moment_dt:
        return True

    if episode and episode["status"] in FAILED_STATUSES and not episode.get("qa_passed_at"):
        created = parse_iso(episode["created_at"])
        if created and moment_dt - created > timedelta(hours=settings.failed_retention_hours):
            return True

    # Orphaned objects (no episode row at all) older than the failed-retention window.
    if not episode:
        created = parse_iso(row["created_at"])
        if created and moment_dt - created > timedelta(hours=settings.failed_retention_hours):
            return True
    return False


def _mark_expired_episodes(conn: sqlite3.Connection, moment: str, *, dry_run: bool) -> None:
    if dry_run:
        return
    rows = conn.execute(
        "SELECT id FROM episodes WHERE deleted_at IS NULL AND expires_at IS NOT NULL "
        "AND expires_at <= ? AND status NOT IN ({})".format(",".join("?" for _ in ACTIVE_STATUSES)),
        (moment, *ACTIVE_STATUSES),
    ).fetchall()
    for row in rows:
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM storage_objects WHERE episode_id=? AND deleted_at IS NULL",
            (row["id"],),
        ).fetchone()["n"]
        if remaining == 0:
            conn.execute(
                "UPDATE episodes SET deleted_at=?, stage_detail='Temporary media expired', updated_at=? "
                "WHERE id=?",
                (moment, iso(), row["id"]),
            )


def _purge_expired_metadata(
    conn: sqlite3.Connection, moment: str, settings, *, dry_run: bool
) -> dict[str, int]:
    """Drop heavy JSON for episodes whose media is long gone."""
    cutoff = iso((parse_iso(moment) or utcnow()) - timedelta(days=settings.retention_days + 23))
    stale = conn.execute(
        "SELECT id FROM episodes WHERE deleted_at IS NOT NULL AND deleted_at <= ?", (cutoff,)
    ).fetchall()
    counts = {"research": 0, "scripts": 0, "storyboards": 0, "events": 0}
    if dry_run:
        return counts
    for row in stale:
        for table in ("research", "scripts", "storyboards"):
            cursor = conn.execute(f"DELETE FROM {table} WHERE episode_id=?", (row["id"],))
            counts[table] += cursor.rowcount or 0
    cursor = conn.execute("DELETE FROM job_events WHERE created_at <= ?", (cutoff,))
    counts["events"] = cursor.rowcount or 0
    return counts


def cleanup_status(conn: sqlite3.Connection) -> dict[str, Any]:
    runs = conn.execute(
        "SELECT * FROM cleanup_runs ORDER BY id DESC LIMIT 10"
    ).fetchall()
    pending = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes),0) AS bytes FROM storage_objects "
        "WHERE deleted_at IS NULL AND expires_at IS NOT NULL AND expires_at <= ?",
        (iso(),),
    ).fetchone()
    failures = conn.execute(
        "SELECT key, delete_attempts, last_error FROM storage_objects "
        "WHERE deleted_at IS NULL AND delete_attempts > 0 ORDER BY delete_attempts DESC LIMIT 20"
    ).fetchall()
    return {
        "runs": [
            {
                **{k: row[k] for k in row.keys() if k != "details"},
                "details": json.loads(row["details"]) if row["details"] else None,
            }
            for row in runs
        ],
        "pending_expired": {"objects": pending["n"], "bytes": pending["bytes"]},
        "delete_failures": [dict(row) for row in failures],
    }
