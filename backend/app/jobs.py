"""Persistent job queue.

Jobs live in SQLite so they survive restarts, dashboard reloads and the worker
being redeployed. A worker claims a job with a lease, heartbeats while it works,
and the lease is reclaimed by another worker if the process dies.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import timedelta
from typing import Any

from .security import iso, utcnow
from .settings import get_settings

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "BLOCKED", "APPROVED"}


def create_episode(
    conn: sqlite3.Connection,
    *,
    topic: str,
    description: str | None,
    audience: str | None,
    tone: str | None,
    target_duration_sec: int,
    extra_instructions: str | None,
    provider_mode: str,
    is_pilot: bool = False,
) -> str:
    episode_id = uuid.uuid4().hex[:12]
    now = iso()
    conn.execute(
        """INSERT INTO episodes(id, title, topic, description, audience, tone,
            target_duration_sec, extra_instructions, status, progress, created_at, updated_at,
            provider_mode, is_pilot)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            episode_id,
            topic[:120],
            topic,
            description,
            audience,
            tone,
            target_duration_sec,
            extra_instructions,
            "QUEUED",
            0.0,
            now,
            now,
            provider_mode,
            1 if is_pilot else 0,
        ),
    )
    enqueue_job(conn, episode_id, reason="episode created")
    return episode_id


def enqueue_job(
    conn: sqlite3.Connection, episode_id: str, *, reason: str = "resume", payload: dict[str, Any] | None = None
) -> str | None:
    """Queue a job unless an active one already exists for the episode."""
    active = conn.execute(
        "SELECT id FROM jobs WHERE episode_id=? AND status IN ('QUEUED','RUNNING')",
        (episode_id,),
    ).fetchone()
    if active:
        return None
    settings = get_settings()
    job_id = uuid.uuid4().hex[:12]
    now = iso()
    conn.execute(
        """INSERT INTO jobs(id, episode_id, stage, status, progress, attempts, max_attempts,
            payload, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (job_id, episode_id, "QUEUED", "QUEUED", 0.0, 0, settings.job_max_attempts,
         json.dumps({"reason": reason, **(payload or {})}), now, now),
    )
    conn.execute(
        "UPDATE episodes SET status='QUEUED', stage_detail=?, error=NULL, updated_at=? WHERE id=?",
        (reason, now, episode_id),
    )
    return job_id


def claim_next_job(conn: sqlite3.Connection) -> dict[str, Any] | None:
    settings = get_settings()
    now = utcnow()
    lease = iso(now + timedelta(seconds=settings.job_lease_seconds))
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status='QUEUED' "
            "AND (run_after IS NULL OR run_after <= ?) ORDER BY created_at LIMIT 1",
            (iso(now),),
        ).fetchone()
        if row is None:
            conn.execute("COMMIT")
            return None
        conn.execute(
            "UPDATE jobs SET status='RUNNING', attempts=attempts+1, lease_until=?, "
            "heartbeat_at=?, started_at=COALESCE(started_at, ?), updated_at=? WHERE id=?",
            (lease, iso(now), iso(now), iso(now), row["id"]),
        )
        conn.execute("COMMIT")
        job = dict(row)
        job["attempts"] = int(job.get("attempts") or 0) + 1
        job["status"] = "RUNNING"
        return job
    except Exception:
        conn.execute("ROLLBACK")
        raise


def finish_job(conn: sqlite3.Connection, job_id: str, status: str, error: str | None = None) -> None:
    conn.execute(
        "UPDATE jobs SET status=?, error=?, finished_at=?, lease_until=NULL, updated_at=? WHERE id=?",
        (status, error[:2000] if error else None, iso(), iso(), job_id),
    )


def requeue_job(conn: sqlite3.Connection, job_id: str, error: str) -> None:
    conn.execute(
        "UPDATE jobs SET status='QUEUED', error=?, lease_until=NULL, updated_at=? WHERE id=?",
        (error[:2000], iso(), job_id),
    )


def defer_job(
    conn: sqlite3.Connection, job_id: str, resume_at: str, error: str
) -> None:
    """Park a job until a daily allowance resets, keeping its progress."""
    conn.execute(
        "UPDATE jobs SET status='QUEUED', run_after=?, error=?, lease_until=NULL, updated_at=? "
        "WHERE id=?",
        (resume_at, error[:2000], iso(), job_id),
    )


def recover_stale_jobs(conn: sqlite3.Connection) -> int:
    """Re-queue jobs whose worker disappeared (expired lease)."""
    now = iso()
    rows = conn.execute(
        "SELECT id, attempts, max_attempts FROM jobs WHERE status='RUNNING' AND lease_until IS NOT NULL "
        "AND lease_until < ?",
        (now,),
    ).fetchall()
    recovered = 0
    for row in rows:
        if int(row["attempts"]) >= int(row["max_attempts"]):
            finish_job(conn, row["id"], "FAILED", "Worker lease expired and retries are exhausted")
        else:
            conn.execute(
                "UPDATE jobs SET status='QUEUED', lease_until=NULL, updated_at=?, "
                "error='Worker lease expired; job re-queued' WHERE id=?",
                (iso(), row["id"]),
            )
            recovered += 1
    return recovered


def episode_jobs(conn: sqlite3.Connection, episode_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM jobs WHERE episode_id=? ORDER BY created_at DESC", (episode_id,)
    ).fetchall()
    return [dict(row) for row in rows]


def job_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
    return {row["status"]: row["n"] for row in rows}
