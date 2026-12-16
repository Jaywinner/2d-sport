"""HTTP API behaviour: episode lifecycle, guards and media delivery."""

from __future__ import annotations

import pytest

AUTH = {"X-API-Token": "service-token"}


def _create(client, **overrides):
    payload = {
        "topic": "Why does everyone want to play like Pep Guardiola?",
        "target_duration_sec": 45,
        "is_pilot": True,
    }
    payload.update(overrides)
    return client.post("/api/episodes", json=payload, headers=AUTH)


def test_health_and_config(env, client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    config = client.get("/api/config", headers=AUTH)
    assert config.status_code == 200
    body = config.json()
    assert body["providers"]["mode"] == "offline"
    assert body["retention_days"] == 7
    assert body["storage"]["backend"] == "local"
    # Secrets are never exposed.
    assert "api_token" not in body
    assert "admin_password" not in body


def test_create_episode_queues_a_job(env, client, db):
    response = _create(client)
    assert response.status_code == 201
    episode_id = response.json()["id"]

    job = db.execute("SELECT * FROM jobs WHERE episode_id=?", (episode_id,)).fetchone()
    assert job is not None
    assert job["status"] == "QUEUED"


def test_duplicate_topic_is_rejected(env, client):
    assert _create(client).status_code == 201
    duplicate = _create(client)
    assert duplicate.status_code == 409


def test_short_topics_are_rejected(env, client):
    assert _create(client, topic="abc").status_code == 422
    assert _create(client, target_duration_sec=5).status_code == 422


def test_approval_requires_a_passed_qa(env, client, db):
    episode_id = _create(client).json()["id"]
    db.execute("UPDATE episodes SET status='RENDERING' WHERE id=?", (episode_id,))
    response = client.post(f"/api/episodes/{episode_id}/approve", json={"note": "ok"}, headers=AUTH)
    assert response.status_code == 409

    db.execute(
        "UPDATE episodes SET status='AWAITING_APPROVAL', qa_verdict='FAIL' WHERE id=?", (episode_id,)
    )
    assert client.post(f"/api/episodes/{episode_id}/approve", json={}, headers=AUTH).status_code == 409

    db.execute(
        "UPDATE episodes SET status='AWAITING_APPROVAL', qa_verdict='PASS_WITH_WARNINGS' WHERE id=?",
        (episode_id,),
    )
    approved = client.post(f"/api/episodes/{episode_id}/approve", json={"note": "watched it"}, headers=AUTH)
    assert approved.status_code == 200
    row = db.execute("SELECT status, approval_status, approved_by FROM episodes WHERE id=?", (episode_id,)).fetchone()
    assert row["status"] == "APPROVED"
    assert row["approval_status"] == "APPROVED"
    assert row["approved_by"] == "service"

    audit = db.execute(
        "SELECT message FROM job_events WHERE episode_id=? ORDER BY id DESC LIMIT 1", (episode_id,)
    ).fetchone()
    assert audit is not None and "approval" in audit["message"].lower()


def test_download_is_unavailable_before_render(env, client):
    episode_id = _create(client).json()["id"]
    assert client.get(f"/api/episodes/{episode_id}/download", headers=AUTH).status_code == 404


def test_delete_now_removes_objects(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    key = assets.save_bytes(db, episode_id, "video", "episode.mp4", b"v" * 32, "video/mp4")
    db.execute(
        "UPDATE episodes SET status='AWAITING_APPROVAL', qa_verdict='PASS', video_key=? WHERE id=?",
        (key, episode_id),
    )
    db.execute("UPDATE jobs SET status='COMPLETED' WHERE episode_id=?", (episode_id,))

    response = client.post(f"/api/episodes/{episode_id}/delete-now", headers=AUTH)
    assert response.status_code == 200
    assert not assets.exists(key)
    row = db.execute("SELECT deleted_at FROM episodes WHERE id=?", (episode_id,)).fetchone()
    assert row["deleted_at"] is not None


def test_delete_now_stops_handing_out_dead_asset_keys(env, client, db):
    """Deleting media must not leave the API advertising files that no longer exist."""
    from app import assets

    episode_id = _create(client).json()["id"]
    image_key = assets.save_bytes(db, episode_id, "illustration", "S01.png", b"i" * 16, "image/png")
    audio_key = assets.save_bytes(db, episode_id, "narration", "S01.mp3", b"a" * 16, "audio/mpeg")
    db.execute(
        "INSERT INTO illustrations(id, episode_id, scene_id, attempt, prompt, status, storage_key, created_at) "
        "VALUES('ill-1', ?, 'S01', 1, 'prompt', 'APPROVED', ?, '2026-01-01T00:00:00+00:00')",
        (episode_id, image_key),
    )
    db.execute(
        "INSERT INTO narration_segments(episode_id, scene_id, voice, text, text_hash, storage_key, duration_sec, created_at) "
        "VALUES(?, 'S01', 'Kore', 'Why does everyone copy it?', 'hash', ?, 8.0, '2026-01-01T00:00:00+00:00')",
        (episode_id, audio_key),
    )

    db.execute("UPDATE jobs SET status='COMPLETED' WHERE episode_id=?", (episode_id,))
    assert client.post(f"/api/episodes/{episode_id}/delete-now", headers=AUTH).status_code == 200

    detail = client.get(f"/api/episodes/{episode_id}", headers=AUTH).json()
    assert [item["storage_key"] for item in detail["illustrations"]] == [None]
    assert [item["storage_key"] for item in detail["narration"]] == [None]


def test_delete_now_is_blocked_while_rendering(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    assets.save_bytes(db, episode_id, "illustration", "S01.png", b"i" * 16, "image/png")
    db.execute("UPDATE episodes SET status='RENDERING' WHERE id=?", (episode_id,))
    response = client.post(f"/api/episodes/{episode_id}/delete-now", headers=AUTH)
    assert response.status_code == 409


def test_signed_media_url_serves_the_video(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    key = assets.save_bytes(db, episode_id, "video", "episode.mp4", b"0123456789" * 4, "video/mp4")
    url = assets.signed_url(key)

    served = client.get(url)
    assert served.status_code == 200
    assert served.content == b"0123456789" * 4
    assert served.headers["content-type"].startswith("video/mp4")

    # A signed URL for another key cannot be reused.
    forged = url.replace("episode.mp4", "other.mp4")
    assert client.get(forged).status_code in {403, 404}


def test_media_route_accepts_a_logged_in_session(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    key = assets.save_bytes(db, episode_id, "illustration", "S01.png", b"pngdata", "image/png")
    login = client.post("/api/auth/login", json={"password": "test-password"})
    token = login.json()["token"]

    response = client.get(f"/api/media/{key}", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.content == b"pngdata"


def test_illustration_review_requires_auth_and_records_reviewer(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    assets.save_bytes(db, episode_id, "illustration", "S01.png", b"x" * 8, "image/png")
    db.execute(
        """INSERT INTO illustrations(id, episode_id, scene_id, attempt, prompt, characters,
           storage_key, mime_type, size_bytes, status, provider, model, created_at, score)
           VALUES('ill9', ?, 'S01', 1, 'p', '[]', ?, 'image/png', 8, 'REJECTED', 'offline',
                  'offline', '2026-01-01T00:00:00+00:00', 55)""",
        (episode_id, assets.asset_key(episode_id, "illustration", "S01.png")),
    )

    assert client.post(
        f"/api/episodes/{episode_id}/illustrations/ill9/review",
        json={"action": "approve"},
    ).status_code == 401

    approved = client.post(
        f"/api/episodes/{episode_id}/illustrations/ill9/review",
        json={"action": "approve", "note": "looks right"},
        headers=AUTH,
    )
    assert approved.status_code == 200
    row = db.execute("SELECT status, reviewed_by FROM illustrations WHERE id='ill9'").fetchone()
    assert row["status"] == "MANUAL_APPROVED"
    assert row["reviewed_by"] == "service"


def test_dashboard_reports_storage_and_counts(env, client, db):
    from app import assets

    episode_id = _create(client).json()["id"]
    assets.save_bytes(db, episode_id, "video", "episode.mp4", b"v" * 100, "video/mp4")
    dashboard = client.get("/api/dashboard", headers=AUTH).json()
    assert dashboard["totals"]["episodes"] >= 1
    assert dashboard["storage"]["used_bytes"] >= 100
    assert dashboard["storage"]["backend"] == "local"
    assert dashboard["providers"]["mode"] == "offline"


def test_admin_cleanup_endpoint_is_admin_only(env, client):
    assert client.get("/api/admin/cleanup").status_code == 401
    status = client.get("/api/admin/cleanup", headers=AUTH)
    assert status.status_code == 200
    assert "runs" in status.json()


def test_unknown_episode_returns_404(env, client):
    assert client.get("/api/episodes/doesnotexist", headers=AUTH).status_code == 404
