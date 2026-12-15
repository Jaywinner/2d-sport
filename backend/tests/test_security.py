"""Authentication, password hashing and signed media URLs."""

from __future__ import annotations

import time


def test_password_hash_round_trip(env):
    from app.security import hash_password, verify_password

    stored = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", stored)
    assert not verify_password("wrong password", stored)
    assert not verify_password("", stored)
    # A different salt must not verify against the same password hash.
    assert not verify_password("correct horse battery staple", hash_password("other"))


def test_password_matches_settings(env):
    from app.security import password_matches_settings

    assert password_matches_settings("test-password")
    assert not password_matches_settings("nope")


def test_signed_media_url_rejects_tampering(env):
    from app.security import make_signed_media_url, verify_media_signature
    from urllib.parse import parse_qs, urlparse

    url = make_signed_media_url("episodes/abc/video/episode.mp4", ttl_seconds=60)
    query = parse_qs(urlparse(url).query)
    key = urlparse(url).path.split("/api/media/", 1)[1]
    assert verify_media_signature(key, query["exp"][0], query["sig"][0])

    # A different key with the same signature must fail.
    assert not verify_media_signature("episodes/other/video/episode.mp4", query["exp"][0], query["sig"][0])
    # A forged expiry must fail.
    assert not verify_media_signature(key, str(int(query["exp"][0]) + 600), query["sig"][0])
    assert not verify_media_signature(key, query["exp"][0], "deadbeef")


def test_signed_media_url_expires(env):
    from app.security import make_signed_media_url, verify_media_signature
    from urllib.parse import parse_qs, urlparse

    url = make_signed_media_url("episodes/abc/video/episode.mp4", ttl_seconds=1)
    query = parse_qs(urlparse(url).query)
    key = urlparse(url).path.split("/api/media/", 1)[1]
    time.sleep(1.2)
    assert not verify_media_signature(key, query["exp"][0], query["sig"][0])


def test_login_rate_limit_blocks_after_failures(env, db):
    from app.security import login_rate_limited, record_login_attempt
    from app.settings import get_settings

    settings = get_settings()
    for _ in range(settings.login_max_attempts):
        record_login_attempt(db, "203.0.113.9", success=False)
    assert login_rate_limited(db, "203.0.113.9")
    # Another address is unaffected.
    assert not login_rate_limited(db, "203.0.113.10")


def test_login_endpoint_returns_token_and_session(env, client):
    bad = client.post("/api/auth/login", json={"password": "wrong"})
    assert bad.status_code == 401

    ok = client.post("/api/auth/login", json={"password": "test-password"})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert token

    session = client.get("/api/auth/session", headers={"Authorization": f"Bearer {token}"})
    assert session.status_code == 200
    assert session.json()["email"] == "studio@localhost"


def test_protected_endpoint_requires_auth(env, client):
    assert client.get("/api/episodes").status_code == 401
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/admin/cleanup").status_code == 401


def test_service_token_grants_access(env, client):
    response = client.get("/api/episodes", headers={"X-API-Token": "service-token"})
    assert response.status_code == 200


def test_media_requires_signature_or_session(env, client):
    assert client.get("/api/media/episodes/x/video/episode.mp4").status_code in {401, 403, 404}
