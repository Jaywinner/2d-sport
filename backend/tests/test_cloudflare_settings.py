"""Cloudflare credentials and the Workers AI connection test.

The probe is exercised against a real local HTTP server that answers the two
Cloudflare endpoints, so the paths, the bearer header and the error mapping are
what get checked rather than a stubbed function.
"""

from __future__ import annotations

import http.server
import json
import threading

import pytest

ACCOUNT = "023e105f4ecef8ad9ca31a8372d0c353"


class _CloudflareStub(http.server.BaseHTTPRequestHandler):
    verify_status = 200
    verify_body: dict = {"result": {"id": "tok", "status": "active"}, "success": True}
    models_status = 200
    models_body: dict = {
        "result": [
            {"name": "@cf/black-forest-labs/flux-1-schnell"},
            {"name": "@cf/stabilityai/stable-diffusion-xl-base-1.0"},
        ],
        "success": True,
    }

    def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        self.server.seen.append(
            {"path": self.path, "auth": self.headers.get("Authorization")}
        )
        if self.path.startswith("/client/v4/user/tokens/verify"):
            status, body = self.verify_status, self.verify_body
        elif "/ai/models/search" in self.path:
            status, body = self.models_status, self.models_body
        else:
            status, body = 404, {"success": False}
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args) -> None:
        return


@pytest.fixture()
def cloudflare_stub(monkeypatch):
    # The handler class is shared, so a status set by one test would leak into the
    # next one; every test starts from the defaults.
    _CloudflareStub.verify_status = 200
    _CloudflareStub.verify_body = {"result": {"id": "tok", "status": "active"}, "success": True}
    _CloudflareStub.models_status = 200
    server = http.server.HTTPServer(("127.0.0.1", 0), _CloudflareStub)
    server.seen = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CLOUDFLARE_API_BASE", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()
    server.server_close()


def _signed_in(client):
    response = client.post("/api/auth/login", json={"password": "test-password"})
    assert response.status_code == 200
    return client


def test_credentials_are_saved_without_being_returned(env, client, db):
    signed = _signed_in(client)
    token = "cf-token-abcdefghijklmnopqrstuvwxyz0123456789"

    saved = signed.put(
        "/api/admin/providers",
        json={
            "cloudflare_account_id": ACCOUNT,
            "cloudflare_api_token": token,
            "image_provider": "cloudflare",
        },
    )
    assert saved.status_code == 200
    assert token not in saved.text

    settings = saved.json()["settings"]["cloudflare"]
    assert settings["account_id"] == ACCOUNT
    assert settings["token_set"] is True
    assert settings["token_source"] == "dashboard"
    assert settings["token_hint"] == "cf-t…6789"
    assert saved.json()["settings"]["capabilities"]["image"] == "cloudflare"


def test_the_token_is_stored_outside_the_database(env, client, db):
    from app import secrets_store

    token = "cf-token-abcdefghijklmnopqrstuvwxyz0123456789"
    _signed_in(client).put("/api/admin/providers", json={"cloudflare_api_token": token})
    assert secrets_store.get("cloudflare_api_token") == token
    rows = db.execute("SELECT value FROM runtime_settings").fetchall()
    assert all(token not in row["value"] for row in rows)


def test_a_working_token_and_account_are_reported_without_spending_neurons(
    env, client, db, cloudflare_stub
):
    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={"cloudflare_account_id": ACCOUNT, "cloudflare_api_token": "cf-good-token-1234567890"},
    )
    result = signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()

    assert result["ok"] is True
    assert "Workers AI is reachable" in result["detail"]
    paths = [entry["path"] for entry in cloudflare_stub.seen]
    assert any("tokens/verify" in path for path in paths)
    assert any(f"/accounts/{ACCOUNT}/ai/models/search" in path for path in paths)
    # A generation would spend the free allowance; the probe must not ask for one.
    assert not any("/ai/run/" in path for path in paths)
    assert cloudflare_stub.seen[0]["auth"] == "Bearer cf-good-token-1234567890"


def test_a_rejected_token_says_so(env, client, db, cloudflare_stub):
    cloudflare_stub.RequestHandlerClass.verify_status = 401
    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={"cloudflare_account_id": ACCOUNT, "cloudflare_api_token": "cf-bad-token-1234567890"},
    )
    result = signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()
    assert result["ok"] is False
    assert result["reason"] == "auth"
    assert "Workers AI permission" in result["detail"]


def test_a_token_without_workers_ai_permission_is_a_separate_problem(
    env, client, db, cloudflare_stub
):
    cloudflare_stub.RequestHandlerClass.models_status = 403
    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={"cloudflare_account_id": ACCOUNT, "cloudflare_api_token": "cf-scoped-token-1234567890"},
    )
    result = signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()
    assert result["ok"] is False
    assert result["reason"] == "permission"
    assert "Add the Workers AI permission" in result["detail"]


def test_a_wrong_account_id_is_named_as_the_problem(env, client, db, cloudflare_stub):
    cloudflare_stub.RequestHandlerClass.models_status = 404
    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={"cloudflare_account_id": ACCOUNT, "cloudflare_api_token": "cf-token-1234567890ab"},
    )
    result = signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()
    assert result["ok"] is False
    assert result["reason"] == "account"
    assert ACCOUNT in result["detail"]


def test_missing_credentials_are_reported_before_a_call_is_made(env, client, db):
    signed = _signed_in(client)
    assert (
        signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()["reason"]
        == "missing_credentials"
    )
    signed.put("/api/admin/providers", json={"cloudflare_api_token": "cf-token-1234567890ab"})
    assert (
        signed.post("/api/admin/providers/test", json={"target": "cloudflare"}).json()["reason"]
        == "missing_account"
    )


def test_removing_the_token_falls_back_to_the_environment(env, client, db):
    from app import secrets_store

    signed = _signed_in(client)
    signed.put("/api/admin/providers", json={"cloudflare_api_token": "cf-token-1234567890ab"})
    assert secrets_store.get("cloudflare_api_token") is not None
    signed.put("/api/admin/providers", json={"clear_cloudflare_token": True})
    assert secrets_store.get("cloudflare_api_token") is None


def test_the_cloudflare_routes_require_a_session(env, client, db):
    assert client.put("/api/admin/providers", json={"cloudflare_api_token": "x"}).status_code == 401
    assert client.post("/api/admin/providers/test", json={"target": "cloudflare"}).status_code == 401


def test_selecting_cloudflare_actually_builds_the_workers_ai_provider(env, client, db):
    """The setting has to reach the factory, not just the settings table."""
    from app.providers import get_providers, reset_provider_cache

    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={
            "cloudflare_account_id": ACCOUNT,
            "cloudflare_api_token": "cf-token-abcdefghijklmnopqrstuvwxyz0123456789",
            "image_provider": "cloudflare",
        },
    )
    reset_provider_cache()
    bundle = get_providers()
    assert bundle.image.name == "cloudflare"
    assert bundle.image.config.model.startswith("@cf/")


def test_switching_the_image_provider_back_to_gemini_drops_cloudflare(env, client, db):
    from app.providers import get_providers, reset_provider_cache

    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={
            "cloudflare_account_id": ACCOUNT,
            "cloudflare_api_token": "cf-token-abcdefghijklmnopqrstuvwxyz0123456789",
            "image_provider": "cloudflare",
            "gemini_api_key": "AIzaSyTESTKEY0123456789abcdefghijklmn",
            "provider_mode": "gemini",
        },
    )
    signed.put("/api/admin/providers", json={"image_provider": "gemini"})
    reset_provider_cache()
    assert get_providers().image.name == "gemini"


def test_the_real_model_name_can_be_saved(env, client, db):
    """The first live save failed here: "@cf/..." is a vendor path, not a token.

    The generic settings pattern refused the slash and the at-sign, so the whole
    save — account ID and token included — was rejected with 422.
    """
    signed = _signed_in(client)
    for model in (
        "@cf/black-forest-labs/flux-1-schnell",
        "@cf/stabilityai/stable-diffusion-xl-base-1.0",
    ):
        saved = signed.put(
            "/api/admin/providers",
            json={"cloudflare_image_model": model, "image_provider": "cloudflare"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["settings"]["cloudflare"]["model"] == model
        assert saved.json()["settings"]["cloudflare"]["model_source"] == "dashboard"


def test_a_model_name_cannot_smuggle_a_path_or_a_space(env, client, db):
    signed = _signed_in(client)
    for model in ("../etc/passwd", "bad model", "@cf/x;rm -rf /", "@cf/x\nrm"):
        response = signed.put("/api/admin/providers", json={"cloudflare_image_model": model})
        assert response.status_code == 422, (model, response.text)
        assert "Invalid value for cloudflare_image_model" in response.text


def test_a_saved_model_reaches_the_provider(env, client, db):
    from app.providers import get_providers, reset_provider_cache

    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={
            "cloudflare_account_id": ACCOUNT,
            "cloudflare_api_token": "cf-token-abcdefghijklmnopqrstuvwxyz0123456789",
            "cloudflare_image_model": "@cf/stabilityai/stable-diffusion-xl-base-1.0",
            "image_provider": "cloudflare",
        },
    )
    reset_provider_cache()
    assert get_providers().image.config.model == (
        "@cf/stabilityai/stable-diffusion-xl-base-1.0"
    )


def test_the_split_the_operator_asked_for_is_one_call(env, client, db):
    """Cloudflare for words, pictures and inspection; Gemini for voice only."""
    from app.providers import get_providers, reset_provider_cache

    signed = _signed_in(client)
    response = signed.put(
        "/api/admin/providers",
        json={
            "text_provider": "cloudflare",
            "vision_provider": "cloudflare",
            "image_provider": "cloudflare",
            "tts_provider": "gemini",
            "cloudflare_account_id": ACCOUNT,
            "cloudflare_api_token": "cf-token-abcdefghijklmnopqrstuvwxyz0123456789",
        },
    )
    assert response.status_code == 200, response.text
    reset_provider_cache()
    bundle = get_providers()
    assert bundle.text.name == "cloudflare"
    assert bundle.vision.name == "cloudflare"
    assert bundle.image.name == "cloudflare"
    assert bundle.tts.name == "gemini"
    assert bundle.text.model.startswith("@cf/")


def test_cloudflare_models_are_editable_and_typed(env, client, db):
    signed = _signed_in(client)
    saved = signed.put(
        "/api/admin/providers",
        json={
            "cloudflare_text_model": "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
            "cloudflare_vision_model": "@cf/meta/llama-4-scout-17b-16e-instruct",
        },
    )
    assert saved.status_code == 200, saved.text
    cloudflare = saved.json()["settings"]["cloudflare"]
    assert cloudflare["text_model"] == "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    assert cloudflare["text_model_source"] == "dashboard"
    assert cloudflare["vision_model"] == "@cf/meta/llama-4-scout-17b-16e-instruct"


def test_a_scored_rubric_is_read_on_the_scale_it_was_written(env, client, db):
    """One model answered the six-criterion rubric out of ten; 8 must not mean 8/100."""
    from app.pipeline.illustrations import _normalise_inspection

    criteria = (
        "scene_accuracy",
        "composition",
        "character_consistency",
        "illustration_quality",
        "art_direction",
        "technical",
    )
    out_of_ten = {"score": {name: 9 for name in criteria}, "passed": True}
    assert _normalise_inspection(out_of_ten, 90.0).score.total == 90.0
    fraction = {"score": {name: 0.95 for name in criteria}, "passed": True}
    assert _normalise_inspection(fraction, 90.0).score.total == 95.0
    out_of_hundred = {"score": {name: 80 for name in criteria}, "passed": True}
    assert _normalise_inspection(out_of_hundred, 90.0).score.total == 80.0


def test_workers_ai_needs_no_second_daily_cap(env, client, db):
    """A 20-scene episode needs 20 inspections; a local cap of 24 blocked it."""
    from app import runtime_config

    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={
            "text_provider": "cloudflare",
            "vision_provider": "cloudflare",
            "image_provider": "cloudflare",
            "tts_provider": "gemini",
        },
    )
    caps = runtime_config.ai_caps()
    assert caps["text"] == 0 and caps["vision"] == 0 and caps["image"] == 0
    # narration keeps its cap: Gemini TTS meters requests per day, not neurons
    assert caps["tts"] > 0


def test_gemini_capabilities_keep_their_local_budget(env, client, db):
    from app import runtime_config

    signed = _signed_in(client)
    signed.put(
        "/api/admin/providers",
        json={"text_provider": "gemini", "vision_provider": "gemini", "image_provider": "gemini"},
    )
    caps = runtime_config.ai_caps()
    assert caps["text"] > 0 and caps["vision"] > 0 and caps["image"] > 0
