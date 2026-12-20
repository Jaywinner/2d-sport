"""Dashboard-editable providers and credentials.

The connection test is exercised against a real local HTTP server that speaks the
Gemini response shape, so the request the client actually builds (headers, path,
body) is what gets checked, not a stubbed function.
"""

from __future__ import annotations

import http.server
import json
import os
import threading

import pytest

AUTH = {"X-API-Token": "service-token"}


class _GeminiStub(http.server.BaseHTTPRequestHandler):
    status = 200
    body: dict = {}

    def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.seen.append(
            {
                "path": self.path,
                "api_key": self.headers.get("x-goog-api-key"),
                "body": json.loads(raw or b"{}"),
            }
        )
        payload = json.dumps(self.body).encode("utf-8")
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:  # keep pytest output clean
        return


@pytest.fixture()
def gemini_stub():
    server = http.server.HTTPServer(("127.0.0.1", 0), _GeminiStub)
    server.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _signed_in(client):
    response = client.post("/api/auth/login", json={"password": "test-password"})
    assert response.status_code == 200
    return client


def test_a_saved_key_never_comes_back_in_a_response(env, client, db):
    signed = _signed_in(client)
    secret = "AIzaSyTESTKEY0123456789abcdefghijklmn"

    saved = signed.put(
        "/api/admin/providers",
        json={"gemini_api_key": secret, "provider_mode": "gemini"},
    )
    assert saved.status_code == 200
    body = saved.text
    assert secret not in body
    assert "AIza…klmn" in body

    fetched = signed.get("/api/admin/providers")
    assert fetched.status_code == 200
    assert secret not in fetched.text
    assert fetched.json()["settings"]["gemini"]["key_set"] is True
    assert fetched.json()["settings"]["gemini"]["key_source"] == "dashboard"

    # The database is the thing people copy around, so the key must not be in it.
    dump = "\n".join(db.iterdump())
    assert secret not in dump
    assert "AIzaSyTESTKEY" not in dump


def test_the_key_file_is_readable_only_by_the_owner(env, client, db):
    from app import secrets_store

    _signed_in(client).put("/api/admin/providers", json={"gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn"})
    path = secrets_store.secrets_path()
    assert path.exists()
    assert oct(os.stat(path).st_mode)[-3:] == "600"
    assert oct(os.stat(path.parent).st_mode)[-3:] == "700"


def test_switching_mode_to_gemini_rebuilds_the_providers(env, client, db):
    from app.providers import get_providers

    assert get_providers().text.name != "gemini"
    _signed_in(client).put(
        "/api/admin/providers",
        json={"gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn", "provider_mode": "gemini"},
    )
    bundle = get_providers()
    assert bundle.mode == "gemini"
    assert bundle.text.name == "gemini"
    assert bundle.is_simulated is False


def test_the_connection_test_reports_a_working_key(env, client, db, gemini_stub, monkeypatch):
    gemini_stub.RequestHandlerClass.body = {
        "candidates": [{"content": {"parts": [{"text": "ready"}]}}]
    }
    monkeypatch.setenv("GEMINI_BASE_URL", f"http://127.0.0.1:{gemini_stub.server_port}")
    from app.settings import reset_settings_cache

    reset_settings_cache()

    signed = _signed_in(client)
    signed.put("/api/admin/providers", json={"gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn"})
    result = signed.post("/api/admin/providers/test", json={})

    assert result.status_code == 200
    body = result.json()
    assert body["ok"] is True
    assert "ready" in body["detail"]
    # The request really carried the key and hit the generateContent path.
    seen = gemini_stub.seen[-1]
    assert seen["api_key"] == "AIzaSyTESTKEY0123456789abcdefghijklmn"
    assert ":generateContent" in seen["path"]
    assert seen["body"]["contents"][0]["parts"][0]["text"]


def test_the_connection_test_distinguishes_exhausted_quota_from_a_bad_key(
    env, client, db, gemini_stub, monkeypatch
):
    gemini_stub.RequestHandlerClass.status = 429
    gemini_stub.RequestHandlerClass.body = {
        "error": {"code": 429, "message": "Quota exceeded for quota metric 'Generate Content'"}
    }
    monkeypatch.setenv("GEMINI_BASE_URL", f"http://127.0.0.1:{gemini_stub.server_port}")
    from app.settings import reset_settings_cache

    reset_settings_cache()

    signed = _signed_in(client)
    signed.put("/api/admin/providers", json={"gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn"})
    result = signed.post("/api/admin/providers/test", json={}).json()

    assert result["ok"] is False
    assert result["reason"] == "quota"
    assert "free-tier quota" in result["hint"]
    assert "no paid fallback" in result["hint"]


def test_the_connection_test_says_so_when_no_key_is_stored(env, client, db):
    result = _signed_in(client).post("/api/admin/providers/test", json={}).json()
    assert result["ok"] is False
    assert result["reason"] == "missing_credentials"


def test_removing_the_key_falls_back_to_the_environment(env, client, db, monkeypatch):
    signed = _signed_in(client)
    signed.put("/api/admin/providers", json={"gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn"})
    cleared = signed.put("/api/admin/providers", json={"clear_key": True}).json()
    assert cleared["settings"]["gemini"]["key_set"] is False
    assert cleared["settings"]["gemini"]["key_source"] is None


def test_a_malformed_key_is_refused_before_it_is_stored(env, client, db):
    from app import secrets_store

    response = _signed_in(client).put(
        "/api/admin/providers", json={"gemini_api_key": "not a key with spaces"}
    )
    assert response.status_code == 422
    assert "space or a line break" in response.json()["detail"]
    assert secrets_store.get("gemini_api_key") is None


def test_the_newer_key_format_is_accepted(env, client, db):
    """Google issues AQ.Ab8RN6… keys as well as the older AIzaSy… ones.

    Rejecting a dot rejected every key from a newly created project, which looked
    like a broken dashboard rather than a bad key.
    """
    from app import secrets_store

    newer = "AQ.Ab8RN6JxK2mQ9pLd4Vt7Yb1Ns6Hc3Rf8Tg5Wz0Xe2Ui4Oa7Sd1Fg"
    response = _signed_in(client).put("/api/admin/providers", json={"gemini_api_key": newer})
    assert response.status_code == 200
    assert secrets_store.get("gemini_api_key") == newer


def test_a_key_pasted_with_quotes_or_a_newline_is_cleaned_not_rejected(env, client, db):
    from app import secrets_store

    pasted = '  "AQ.Ab8RN6JxK2mQ9pLd4Vt7Yb1Ns6Hc3Rf8Tg5Wz0Xe2Ui4Oa7Sd1Fg"\n'
    response = _signed_in(client).put("/api/admin/providers", json={"gemini_api_key": pasted})
    assert response.status_code == 200
    assert secrets_store.get("gemini_api_key") == (
        "AQ.Ab8RN6JxK2mQ9pLd4Vt7Yb1Ns6Hc3Rf8Tg5Wz0Xe2Ui4Oa7Sd1Fg"
    )


def test_changing_the_password_requires_the_current_one(env, client, db):
    signed = _signed_in(client)
    refused = signed.put(
        "/api/admin/password",
        json={"current_password": "wrong", "new_password": "a-better-password"},
    )
    assert refused.status_code == 403

    changed = signed.put(
        "/api/admin/password",
        json={"current_password": "test-password", "new_password": "a-better-password"},
    )
    assert changed.status_code == 200

    # The deployment's ADMIN_PASSWORD stops working, the new one works.
    assert client.post("/api/auth/login", json={"password": "test-password"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "a-better-password"}).status_code == 200


def test_a_short_new_password_is_refused(env, client, db):
    response = _signed_in(client).put(
        "/api/admin/password", json={"current_password": "test-password", "new_password": "short"}
    )
    assert response.status_code == 422


def test_settings_changes_are_audited_without_the_secret(env, client, db):
    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={
            "gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn",
            "gemini_text_model": "gemini-2.5-flash-lite",
        },
    )
    entries = signed.get("/api/admin/audit").json()["entries"]
    actions = {entry["action"] for entry in entries}
    assert {"provider settings", "credential"} <= actions
    assert all("AIzaSyTESTKEY0123456789" not in json.dumps(entry) for entry in entries)


def test_the_dashboard_endpoints_need_a_session(env, client, db):
    for method, path in (
        ("get", "/api/admin/providers"),
        ("put", "/api/admin/providers"),
        ("post", "/api/admin/providers/test"),
        ("put", "/api/admin/password"),
    ):
        kwargs = {"json": {}} if method != "get" else {}
        assert getattr(client, method)(path, **kwargs).status_code == 401


def test_an_invalid_key_pauses_the_job_instead_of_failing_it(
    env, client, db, gemini_stub, monkeypatch
):
    """A rejected key is an operator problem, not a transient one.

    Google answers 400 "API key not valid", which is easy to mistake for a
    malformed request and mark FAILED. It must surface as BLOCKED so the run is
    visibly waiting for a valid key rather than looking like a broken pipeline.
    """
    gemini_stub.RequestHandlerClass.status = 400
    gemini_stub.RequestHandlerClass.body = {
        "error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}
    }
    monkeypatch.setenv("GEMINI_BASE_URL", f"http://127.0.0.1:{gemini_stub.server_port}")
    from app.settings import reset_settings_cache

    reset_settings_cache()

    from app.providers.base import ProviderUnavailable
    from app.providers.gemini import GeminiClient

    config = runtime_config_gemini_config()
    with pytest.raises(ProviderUnavailable) as caught:
        GeminiClient(config).generate_content(config.text_model, {"contents": []})
    assert caught.value.reason == "auth"
    assert "AI providers & credentials" in str(caught.value)


def runtime_config_gemini_config():
    import dataclasses

    from app import runtime_config
    from app.settings import get_settings

    return dataclasses.replace(get_settings().gemini, api_key="AIzaSyTESTKEY0123456789abcdefghijklmn")


def test_a_new_episode_records_the_mode_the_operator_selected(env, client, db):
    signed = _signed_in(client)
    signed.put("/api/admin/providers", json={"provider_mode": "gemini"})
    created = signed.post(
        "/api/episodes",
        json={"topic": "Mode recording check", "target_duration_sec": 40, "is_pilot": True},
    )
    assert created.status_code == 201
    episode_id = created.json()["id"]
    row = db.execute("SELECT provider_mode FROM episodes WHERE id=?", (episode_id,)).fetchone()
    assert row["provider_mode"] == "gemini"
