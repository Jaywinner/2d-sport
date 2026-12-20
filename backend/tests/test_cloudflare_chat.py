"""Workers AI as the text and vision provider.

The Gemini free tier meters text requests per day, so a spent allowance used to
stop the studio mid-episode. These tests hold the Cloudflare chat client to the
same contract the pipeline relies on: JSON out, quota and licence problems
reported as blocking conditions rather than retried forever.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.settings import CloudflareImageConfig
from app.providers.base import ProviderError, ProviderUnavailable
from app.providers.cloudflare import (
    build_cloudflare_chat_provider,
    build_cloudflare_vision_provider,
)

TEXT_PATH = "/accounts/acct/ai/run/@cf/openai/gpt-oss-120b"
VISION_PATH = "/accounts/acct/ai/run/@cf/meta/llama-4-scout-17b-16e-instruct"

SCHEMA = {
    "type": "object",
    "required": ["claim"],
    "properties": {"claim": {"type": "string"}},
}


class _Stub(BaseHTTPRequestHandler):
    """Speaks the Workers AI /ai/run shape, one canned reply per path."""

    replies: dict[str, tuple[int, object]] = {}
    seen: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        _Stub.seen.append({"path": self.path, "body": body, "auth": self.headers.get("authorization")})
        status, payload = _Stub.replies.get(self.path, (200, {}))
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        if status == 429:  # keep the paced retry from stalling the suite
            self.send_header("retry-after", "0")
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *args):  # keep the test output clean
        return


@pytest.fixture()
def stub():
    _Stub.replies = {}
    _Stub.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def _config(stub) -> CloudflareImageConfig:
    return CloudflareImageConfig(
        account_id="acct",
        api_token="token",
        base_url=f"http://127.0.0.1:{stub.server_address[1]}",
        text_model="@cf/openai/gpt-oss-120b",
        vision_model="@cf/meta/llama-4-scout-17b-16e-instruct",
        timeout=10,
    )


def _completion(content: str) -> dict:
    return {"success": True, "result": {"choices": [{"message": {"content": content}}]}}


def test_generate_json_returns_the_object(stub):
    _Stub.replies[TEXT_PATH] = (200, _completion('{"claim": "x"}'))
    provider = build_cloudflare_chat_provider(_config(stub))
    assert provider.generate_json("Ask", schema=SCHEMA) == {"claim": "x"}
    assert provider.describe()["provider"] == "cloudflare"


def test_json_is_recovered_from_a_fenced_or_chatty_reply(stub):
    for reply in (
        '```json\n{"claim": "fenced"}\n```',
        'Sure. Here it is:\n{"claim": "chatty"}\nHope that helps.',
    ):
        _Stub.replies[TEXT_PATH] = (200, _completion(reply))
        provider = build_cloudflare_chat_provider(_config(stub))
        assert provider.generate_json("Ask", schema=SCHEMA) == {
            "claim": "fenced" if "fenced" in reply else "chatty"
        }


def test_the_schema_travels_with_the_prompt(stub):
    _Stub.replies[TEXT_PATH] = (200, _completion('{"claim": "x"}'))
    build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    body = _Stub.seen[-1]["body"]
    assert body["response_format"] == {"type": "json_object"}
    assert '"claim"' in body["messages"][-1]["content"]
    assert _Stub.seen[-1]["auth"] == "Bearer token"


def test_reasoning_models_get_room_for_their_thinking(stub):
    """gpt-oss spends max_tokens on reasoning, so a small budget truncates the JSON."""
    _Stub.replies[TEXT_PATH] = (200, _completion('{"claim": "x"}'))
    provider = build_cloudflare_chat_provider(_config(stub))
    provider.generate_json("Ask", schema=SCHEMA, max_output_tokens=64)
    assert _Stub.seen[-1]["body"]["max_tokens"] >= 4096


def test_a_spent_allowance_blocks_instead_of_retrying(stub):
    _Stub.replies[TEXT_PATH] = (
        429,
        {"success": False, "errors": [{"message": "rate limited"}]},
    )
    provider = build_cloudflare_chat_provider(_config(stub))
    with pytest.raises(ProviderUnavailable) as excinfo:
        provider.generate_json("Ask", schema=SCHEMA)
    assert excinfo.value.reason == "quota"
    # one paced retry, then it reports: it must not hammer a spent allowance
    assert len([r for r in _Stub.seen if r["path"].endswith("gpt-oss-120b")]) == 2


def test_a_licence_gate_names_the_action_and_is_never_accepted(stub):
    _Stub.replies[VISION_PATH] = (
        403,
        {
            "success": False,
            "errors": [
                {
                    "message": "AiError: Model Agreement: Prior to using this model, you "
                    "must submit the prompt 'agree'."
                }
            ],
        },
    )
    provider = build_cloudflare_vision_provider(_config(stub))
    with pytest.raises(ProviderUnavailable) as excinfo:
        provider.inspect_image(b"png", mime_type="image/png", prompt="look", schema=SCHEMA)
    assert excinfo.value.reason == "agreement"
    assert "will not accept a licence" in str(excinfo.value)


def test_a_bad_token_blocks_with_credentials(stub):
    _Stub.replies[TEXT_PATH] = (
        401,
        {"success": False, "errors": [{"message": "Authentication error"}]},
    )
    with pytest.raises(ProviderUnavailable) as excinfo:
        build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    assert excinfo.value.reason == "credentials"


def test_vision_sends_the_image_as_a_data_uri(stub):
    _Stub.replies[VISION_PATH] = (
        200,
        _completion('{"subject_visible": true, "score": 92}'),
    )
    provider = build_cloudflare_vision_provider(_config(stub))
    result = provider.inspect_image(
        b"\x89PNG", mime_type="image/png", prompt="a manager", schema=SCHEMA
    )
    assert result["score"] == 92
    parts = _Stub.seen[-1]["body"]["messages"][-1]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "a manager" in parts[0]["text"]


def test_a_server_error_is_retryable_and_a_400_is_not(stub):
    _Stub.replies[TEXT_PATH] = (503, {"success": False})
    with pytest.raises(ProviderError) as excinfo:
        build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    assert excinfo.value.retryable is True

    _Stub.replies[TEXT_PATH] = (
        400,
        {"success": False, "errors": [{"message": "Bad input: model does not exist"}]},
    )
    with pytest.raises(ProviderError) as excinfo:
        build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    assert excinfo.value.retryable is False


def test_missing_credentials_are_reported_before_any_request(stub):
    config = CloudflareImageConfig(account_id=None, api_token=None, base_url="http://127.0.0.1:1")
    with pytest.raises(ProviderUnavailable) as excinfo:
        build_cloudflare_chat_provider(config).generate_json("Ask", schema=SCHEMA)
    assert excinfo.value.reason == "credentials"
    assert _Stub.seen == []


def test_a_long_script_gets_a_budget_it_can_fit_in(stub):
    from app.providers.cloudflare import JSON_TOKEN_CEILING, JSON_TOKEN_FLOOR, _budget

    assert _budget(None) == JSON_TOKEN_FLOOR
    assert _budget(16384) == 16384
    # the pipeline asks for 24576 on research; no Workers AI model here has that much
    assert _budget(24576) == JSON_TOKEN_CEILING


def test_changing_a_model_on_the_dashboard_rebuilds_the_providers(env, db):
    """A cached bundle kept the old model until the process restarted."""
    from app import runtime_config
    from app.providers import get_providers, reset_provider_cache

    reset_provider_cache()
    runtime_config.set_overrides(
        {
            "text_provider": "cloudflare",
            "cloudflare_text_model": "@cf/mistralai/mistral-small-3.1-24b-instruct",
        },
        actor="test",
    )
    assert get_providers().text.model == "@cf/mistralai/mistral-small-3.1-24b-instruct"

    runtime_config.set_overrides(
        {"cloudflare_text_model": "@cf/meta/llama-4-scout-17b-16e-instruct"}, actor="test"
    )
    assert get_providers().text.model == "@cf/meta/llama-4-scout-17b-16e-instruct"
    reset_provider_cache()


def test_a_spent_daily_allocation_says_so_and_names_the_reset(stub):
    """A per-minute window and a spent day are both 429; only the body tells them apart."""
    _Stub.replies[TEXT_PATH] = (
        429,
        {
            "success": False,
            "errors": [
                {
                    "message": "AiError: you have used up your daily free allocation of "
                    "10,000 neurons, please upgrade to Cloudflare's Workers Paid plan"
                }
            ],
        },
    )
    with pytest.raises(ProviderUnavailable) as excinfo:
        build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    message = str(excinfo.value)
    assert "daily free allocation" in message
    assert "00:00 UTC" in message
    assert "will not move to a paid plan" in message


def test_a_per_minute_limit_is_reported_as_one(stub):
    _Stub.replies[TEXT_PATH] = (
        429,
        {"success": False, "errors": [{"message": "AiError: rate limit exceeded, retry shortly"}]},
    )
    with pytest.raises(ProviderUnavailable) as excinfo:
        build_cloudflare_chat_provider(_config(stub)).generate_json("Ask", schema=SCHEMA)
    assert "clears within a minute" in str(excinfo.value)
