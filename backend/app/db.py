"""SQLite metadata store.

Only job metadata, story content and asset *references* live here. Video files,
illustrations and audio always live in object storage; the database stores keys
and sizes, never blobs.

SQLite is used because the deployment target is a single always-on instance with
a persistent disk. WAL mode + ``busy_timeout`` give us safe concurrent access
from the API process, the worker process and the cleanup process.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .settings import get_settings

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    topic TEXT NOT NULL,
    description TEXT,
    audience TEXT,
    tone TEXT,
    target_duration_sec INTEGER NOT NULL DEFAULT 600,
    extra_instructions TEXT,
    status TEXT NOT NULL DEFAULT 'QUEUED',
    stage_detail TEXT,
    progress REAL NOT NULL DEFAULT 0,
    error TEXT,
    qa_verdict TEXT,
    qa_score REAL,
    approval_status TEXT NOT NULL DEFAULT 'PENDING',
    approved_at TEXT,
    approved_by TEXT,
    completed_at TEXT,
    qa_passed_at TEXT,
    expires_at TEXT,
    deleted_at TEXT,
    video_key TEXT,
    video_size INTEGER,
    video_duration_sec REAL,
    storage_bytes INTEGER NOT NULL DEFAULT 0,
    provider_mode TEXT,
    is_pilot INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'QUEUED',
    progress REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    error TEXT,
    payload TEXT,
    lease_until TEXT,
    heartbeat_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    episode_id TEXT,
    level TEXT NOT NULL DEFAULT 'info',
    stage TEXT,
    message TEXT NOT NULL,
    data TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    claim TEXT NOT NULL,
    source_title TEXT NOT NULL,
    url TEXT,
    publisher TEXT,
    published_at TEXT,
    supporting TEXT,
    confidence TEXT NOT NULL DEFAULT 'medium',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research (
    episode_id TEXT PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scripts (
    episode_id TEXT PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    estimated_duration_sec REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS storyboards (
    episode_id TEXT PRIMARY KEY REFERENCES episodes(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    scene_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS illustrations (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    scene_id TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    correction_round INTEGER NOT NULL DEFAULT 0,
    prompt TEXT NOT NULL,
    characters TEXT,
    storage_key TEXT,
    width INTEGER,
    height INTEGER,
    mime_type TEXT,
    size_bytes INTEGER,
    score REAL,
    breakdown TEXT,
    feedback TEXT,
    critical_defects TEXT,
    image_sha TEXT,
    status TEXT NOT NULL DEFAULT 'GENERATED',
    provider TEXT,
    model TEXT,
    reviewed_by TEXT,
    review_note TEXT,
    override INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS narration_segments (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    scene_id TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    storage_key TEXT,
    duration_sec REAL,
    size_bytes INTEGER,
    voice TEXT,
    model TEXT,
    provider TEXT,
    status TEXT NOT NULL DEFAULT 'GENERATED',
    qa TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_reports (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    verdict TEXT NOT NULL,
    score REAL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS storage_objects (
    key TEXT PRIMARY KEY,
    episode_id TEXT,
    kind TEXT NOT NULL,
    size_bytes INTEGER,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    deleted_at TEXT,
    delete_attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);

CREATE TABLE IF NOT EXISTS cleanup_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    deleted_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    bytes_freed INTEGER NOT NULL DEFAULT 0,
    details TEXT,
    status TEXT NOT NULL DEFAULT 'RUNNING'
);

CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    role TEXT,
    description TEXT NOT NULL,
    palette TEXT,
    reference_key TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    created_at TEXT NOT NULL,
    success INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

-- Every metered AI call, so a daily budget is enforced before the vendor refuses.
CREATE TABLE IF NOT EXISTS ai_spend (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    episode_id TEXT,
    units INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_spend_day ON ai_spend(day, kind);

-- Dashboard-editable settings, layered over the environment. Secrets are not
-- stored here: an API key lives in the credentials file (app/secrets_store.py).
CREATE TABLE IF NOT EXISTS runtime_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);

-- Who changed what, so a settings change is never invisible.
CREATE TABLE IF NOT EXISTS admin_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT,
    action TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit(created_at);

-- Content-addressed replies: the same prompt never costs a second request.
CREATE TABLE IF NOT EXISTS ai_cache (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_episode ON jobs(episode_id);
CREATE INDEX IF NOT EXISTS idx_job_events_episode ON job_events(episode_id, created_at);
CREATE INDEX IF NOT EXISTS idx_illustrations_episode ON illustrations(episode_id, scene_id);
CREATE INDEX IF NOT EXISTS idx_narration_episode ON narration_segments(episode_id, scene_id);
CREATE INDEX IF NOT EXISTS idx_objects_episode ON storage_objects(episode_id);
CREATE INDEX IF NOT EXISTS idx_objects_expiry ON storage_objects(expires_at);
CREATE INDEX IF NOT EXISTS idx_episodes_status ON episodes(status);
"""


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    settings = get_settings()
    db_path = path or settings.database_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = _connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that older databases are missing. Safe to run every boot."""
    added = {
        "illustrations": {
            "correction_round": "INTEGER NOT NULL DEFAULT 0",
            # Pixel digest, so the same artwork is never paid to inspect twice.
            "image_sha": "TEXT",
        },
        # A job that paused on a quota waits here until the allowance resets.
        "jobs": {"run_after": "TEXT"},
        # Correction rounds spent on this episode; a human retry restores it.
        "episodes": {"correction_attempts": "INTEGER NOT NULL DEFAULT 0"},
    }
    for table, columns in added.items():
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def init_db(path: Path | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
