"""Seven-day retention: expiry starts at QA pass, cleanup protects live work."""

from __future__ import annotations

from datetime import timedelta

import pytest


def _make_episode(db, *, status: str, qa_passed_at: str | None = None) -> str:
    from app import jobs
    from app.security import iso, utcnow

    episode_id = jobs.create_episode(
        db,
        topic="retention test",
        description=None,
        audience="fans",
        tone="informative",
        target_duration_sec=45,
        extra_instructions=None,
        provider_mode="offline",
        is_pilot=True,
    )
    db.execute(
        "UPDATE episodes SET status=?, qa_passed_at=? WHERE id=?",
        (status, qa_passed_at, episode_id),
    )
    return episode_id


def test_expiry_is_set_from_qa_pass_not_submission(db):
    from app import assets
    from app.security import iso, parse_iso, utcnow

    episode_id = _make_episode(db, status="AWAITING_APPROVAL")
    created = parse_iso(db.execute("SELECT created_at FROM episodes WHERE id=?", (episode_id,)).fetchone()[0])
    key = assets.save_bytes(db, episode_id, "video", "episode.mp4", b"v" * 10, "video/mp4")

    # Mirrors what video QA does when a render passes.
    passed_at = utcnow()
    expires_at = assets.expires_in_days(7, start=passed_at)
    db.execute("UPDATE episodes SET expires_at=?, qa_passed_at=? WHERE id=?", (expires_at, iso(passed_at), episode_id))
    assets.set_episode_expiry(db, episode_id, expires_at)

    expires = parse_iso(db.execute("SELECT expires_at FROM episodes WHERE id=?", (episode_id,)).fetchone()[0])
    object_expires = parse_iso(
        db.execute("SELECT expires_at FROM storage_objects WHERE key=?", (key,)).fetchone()[0]
    )
    assert expires is not None
    assert object_expires is not None
    assert abs((object_expires - expires).total_seconds()) < 1
    # Seven days after the QA pass, and therefore more than seven days after creation.
    assert abs((expires - (passed_at + timedelta(days=7))).total_seconds()) < 2
    assert expires > created + timedelta(days=6, hours=23)


def test_cleanup_deletes_expired_objects_only(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    expired_key = assets.save_bytes(db, episode_id, "illustration", "old.png", b"x" * 10, "image/png")
    live_key = assets.save_bytes(db, episode_id, "narration", "new.mp3", b"y" * 10, "audio/mpeg")

    past = iso(utcnow() - timedelta(hours=1))
    future = iso(utcnow() + timedelta(days=3))
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?", (past, expired_key))
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?", (future, live_key))
    # Mark the episode finished so nothing protects it.
    db.execute("UPDATE episodes SET status='COMPLETED' WHERE id=?", (episode_id,))

    result = retention.run_cleanup(db)
    assert result["deleted"] == 1
    assert assets.exists(expired_key) is False
    assert assets.exists(live_key) is True


def test_cleanup_never_touches_active_episodes(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    key = assets.save_bytes(db, episode_id, "illustration", "live.png", b"z" * 10, "image/png")
    # Even an object whose expiry has passed stays while the episode is in production.
    db.execute(
        "UPDATE storage_objects SET expires_at=? WHERE key=?",
        (iso(utcnow() - timedelta(days=30)), key),
    )
    db.execute("UPDATE episodes SET status='RENDERING' WHERE id=?", (episode_id,))

    result = retention.run_cleanup(db)
    assert result["deleted"] == 0
    assert assets.exists(key) is True


def test_failed_jobs_expire_after_the_failed_window(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    key = assets.save_bytes(db, episode_id, "illustration", "failed.png", b"z" * 10, "image/png")
    db.execute("UPDATE episodes SET status='FAILED', created_at=? WHERE id=?",
               (iso(utcnow() - timedelta(hours=72)), episode_id))

    result = retention.run_cleanup(db)
    assert result["deleted"] == 1
    assert assets.exists(key) is False


def test_completed_episode_keeps_its_promised_window(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    key = assets.save_bytes(db, episode_id, "video", "episode.mp4", b"v" * 10, "video/mp4")
    passed_at = iso(utcnow() - timedelta(days=1))
    db.execute(
        "UPDATE episodes SET status='COMPLETED', qa_passed_at=?, expires_at=? WHERE id=?",
        (passed_at, assets.expires_in_days(7, start=utcnow() - timedelta(days=1)), episode_id),
    )
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?", (assets.expires_in_days(6), key))

    assert retention.run_cleanup(db)["deleted"] == 0
    assert assets.exists(key) is True


def test_dry_run_deletes_nothing(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    key = assets.save_bytes(db, episode_id, "illustration", "old.png", b"x" * 10, "image/png")
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?",
               (iso(utcnow() - timedelta(hours=2)), key))
    db.execute("UPDATE episodes SET status='COMPLETED' WHERE id=?", (episode_id,))

    result = retention.run_cleanup(db, dry_run=True)
    assert result["deleted"] == 1
    assert assets.exists(key) is True


def test_cleanup_retries_and_records_failures(db, episode_id, monkeypatch):
    from app import assets, retention
    from app.security import iso, utcnow
    from app.storage import StorageError

    key = assets.save_bytes(db, episode_id, "illustration", "flaky.png", b"x" * 10, "image/png")
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?",
               (iso(utcnow() - timedelta(hours=2)), key))
    db.execute("UPDATE episodes SET status='COMPLETED' WHERE id=?", (episode_id,))

    class FlakyStorage:
        name = "flaky"

        def __init__(self):
            self.calls = 0

        def delete(self, key):
            self.calls += 1
            raise StorageError("simulated network failure")

    flaky = FlakyStorage()
    monkeypatch.setattr(retention, "get_storage", lambda: flaky)

    first = retention.run_cleanup(db)
    assert first["failed"] == 1
    row = db.execute("SELECT delete_attempts, last_error FROM storage_objects WHERE key=?", (key,)).fetchone()
    assert row["delete_attempts"] == 1
    assert "simulated network failure" in row["last_error"]

    second = retention.run_cleanup(db)
    assert second["failed"] == 1
    assert db.execute(
        "SELECT delete_attempts FROM storage_objects WHERE key=?", (key,)
    ).fetchone()["delete_attempts"] == 2

    # Once the provider recovers the object is deleted and the error cleared.
    monkeypatch.undo()
    third = retention.run_cleanup(db)
    assert third["deleted"] == 1
    assert assets.exists(key) is False


def test_cleanup_runs_are_logged_for_admins(db, episode_id):
    from app import assets, retention
    from app.security import iso, utcnow

    key = assets.save_bytes(db, episode_id, "illustration", "old.png", b"x" * 10, "image/png")
    db.execute("UPDATE storage_objects SET expires_at=? WHERE key=?",
               (iso(utcnow() - timedelta(hours=2)), key))
    db.execute("UPDATE episodes SET status='COMPLETED' WHERE id=?", (episode_id,))

    retention.run_cleanup(db)
    status = retention.cleanup_status(db)
    assert status["runs"][0]["status"] == "COMPLETED"
    assert status["runs"][0]["deleted_count"] == 1
