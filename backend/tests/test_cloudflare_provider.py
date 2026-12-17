"""Cloudflare Workers AI image provider.

These tests run the provider against a real local HTTP server so the request the
provider actually builds is inspected on the wire: headers, JSON vs multipart
body, size parameters, prompt fitting and error mapping.
"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from app.providers.base import ProviderError, ProviderUnavailable
from app.providers.cloudflare import CloudflareImageProvider, fit_prompt
from app.settings import CloudflareImageConfig

# A 1x1 JPEG, enough to prove the bytes travel through untouched.
JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300ffffffffffffffffffffffff"
    "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
    "ffc00011080001000103012200021101031101ffc4001f00000105010101010101000000"
    "00000000000102030405060708090a0bffc400b5100002010303020403050504040000017d"
    "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282"
    "090a161718191a25262728292a3435363738393a434445464748494a535455565758595a6364"
    "65666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7"
    "a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6"
    "e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbfcffd9"
)


class _Recorder:
    """Captures the last request the provider made."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.content_type = ""
        self.body = b""
        self.status = 200
        self.payload: dict | bytes | None = None
        # Scripted (status, payload) sequence, consumed one per request.
        self.script: list[tuple[int, dict | bytes]] = []
        self.requests: list[bytes] = []

    def as_json(self) -> dict:
        assert "json" in self.content_type, self.content_type
        return json.loads(self.body)

    def as_text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


@pytest.fixture(autouse=True)
def _clear_learned_params():
    from app.providers import cloudflare

    cloudflare._LEARNED_PARAMS.clear()
    yield
    cloudflare._LEARNED_PARAMS.clear()


@pytest.fixture()
def recorder():
    state = _Recorder()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server API
            length = int(self.headers.get("content-length", 0))
            state.headers = {k.lower(): v for k, v in self.headers.items()}
            state.content_type = state.headers.get("content-type", "")
            state.body = self.rfile.read(length)
            state.requests.append(state.body)
            status, payload = (
                state.script.pop(0) if state.script else (state.status, state.payload)
            )
            if isinstance(payload, bytes):
                body = payload
                mime = "image/jpeg"
            else:
                body = json.dumps(payload or {}).encode()
                mime = "application/json"
            self.send_response(status)
            self.send_header("content-type", mime)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # keep pytest output clean
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_port}/client/v4"
    yield state
    server.shutdown()
    server.server_close()


def _provider(recorder, **overrides) -> CloudflareImageProvider:
    config = CloudflareImageConfig(
        account_id="acct-123",
        api_token="token-abc",
        model=overrides.pop("model", "@cf/black-forest-labs/flux-1-schnell"),
        base_url=recorder.base_url,
        steps=overrides.pop("steps", 4),
        timeout=10,
    )
    return CloudflareImageProvider(config)


def test_json_model_request_and_base64_reply(recorder):
    recorder.payload = {"success": True, "result": {"image": base64.b64encode(JPEG).decode()}}
    image = _provider(recorder).generate("A flat vector illustration of a football pitch")

    assert image.provider == "cloudflare"
    assert image.data == JPEG
    assert image.mime_type == "image/jpeg"
    assert recorder.headers["authorization"] == "Bearer token-abc"
    body = recorder.as_json()
    assert body["prompt"].startswith("A flat vector illustration")
    assert body["steps"] == 4
    # flux-1-schnell rejects both `seed` and `width`/`height`; sending them is a 400.
    assert "seed" not in body
    assert "width" not in body and "height" not in body


def test_sdxl_model_receives_16_by_9_size(recorder):
    recorder.payload = {"result": {"image": base64.b64encode(JPEG).decode()}}
    _provider(recorder, model="@cf/bytedance/stable-diffusion-xl-lightning").generate(
        "pitch", aspect_ratio="16:9"
    )
    body = recorder.as_json()
    assert (body["width"], body["height"]) == (1024, 576)
    assert "steps" not in body


def test_raw_image_response_is_accepted(recorder):
    recorder.payload = JPEG
    image = _provider(recorder).generate("pitch")
    assert image.data == JPEG
    assert image.mime_type == "image/jpeg"


def test_multipart_model_sends_reference_images(recorder):
    recorder.payload = {"result": {"image": base64.b64encode(JPEG).decode()}}
    _provider(recorder, model="@cf/black-forest-labs/flux-2-dev").generate(
        "the manager, arms folded",
        reference_images=[(JPEG, "image/jpeg")],
    )
    assert "multipart/form-data" in recorder.content_type
    body = recorder.as_text()
    assert 'name="prompt"' in body
    assert 'name="input_image"' in body
    assert 'name="seed"' not in body


def test_prompt_is_fitted_to_the_2048_character_cap(recorder):
    recorder.payload = {"result": {"image": base64.b64encode(JPEG).decode()}}
    long_prompt = "SCENE BRIEF " + ("filler " * 500) + "STYLE TAIL keep flat vector editorial"
    _provider(recorder).generate(long_prompt)
    sent = recorder.as_json()["prompt"]
    assert len(sent) <= 2048
    assert sent.startswith("SCENE BRIEF")
    assert sent.endswith("keep flat vector editorial")


def test_fit_prompt_leaves_short_prompts_untouched():
    assert fit_prompt("short brief") == "short brief"


def test_missing_credentials_raise_unavailable():
    provider = CloudflareImageProvider(CloudflareImageConfig(account_id=None, api_token=None))
    with pytest.raises(ProviderUnavailable) as excinfo:
        provider.generate("pitch")
    assert excinfo.value.reason == "credentials"


def test_rate_limit_maps_to_quota_block(recorder):
    recorder.status = 429
    recorder.payload = {"errors": [{"message": "daily neuron limit"}]}
    with pytest.raises(ProviderUnavailable) as excinfo:
        _provider(recorder).generate("pitch")
    assert excinfo.value.reason == "quota"


def test_bad_token_is_reported_as_a_credentials_problem(recorder):
    recorder.status = 403
    recorder.payload = {"errors": [{"message": "Authentication error"}]}
    with pytest.raises(ProviderUnavailable) as excinfo:
        _provider(recorder).generate("pitch")
    assert excinfo.value.reason == "credentials"


def test_server_error_is_retryable(recorder):
    recorder.status = 500
    recorder.payload = {"errors": [{"message": "model overloaded"}]}
    with pytest.raises(ProviderError) as excinfo:
        _provider(recorder).generate("pitch")
    assert excinfo.value.retryable is True


def test_reply_without_an_image_is_an_error(recorder):
    recorder.payload = {"result": {}, "success": True}
    with pytest.raises(ProviderError):
        _provider(recorder).generate("pitch")


def test_unsupported_parameter_is_dropped_and_remembered(recorder):
    """Cloudflare answers 400 naming the offending property; the call must survive.

    This is the real failure seen on flux-1-schnell, which rejected `seed` with
    "Additional or unevaluated properties '/seed' ... not allowed".
    """
    good = {"result": {"image": base64.b64encode(JPEG).decode()}}
    recorder.script = [
        (400, {"errors": [{"message": "AiError: Bad input: Error: Additional or unevaluated properties '/steps' at '/' not allowed"}]}),
        (200, good),
        (200, good),
    ]
    provider = _provider(recorder)
    first = provider.generate("pitch")
    assert first.data == JPEG
    assert "steps" not in recorder.requests[-1].decode() or b"steps" not in recorder.requests[-1]

    # The second scene must not pay the discovery request again.
    provider.generate("pitch")
    assert len(recorder.requests) == 3


def test_unrelated_400_is_not_retried_forever(recorder):
    recorder.script = [
        (400, {"errors": [{"message": "AiError: prompt is required"}]}),
    ]
    with pytest.raises(ProviderError) as excinfo:
        _provider(recorder).generate("pitch")
    assert "400" in str(excinfo.value)
    assert len(recorder.requests) == 1


def test_rejected_property_parser_handles_several_names():
    from app.providers.cloudflare import _rejected_properties

    detail = "Bad input: Additional or unevaluated properties '/seed', '/width' at '/' not allowed"
    assert _rejected_properties(detail) == {"seed", "width"}
    assert _rejected_properties("AiError: prompt is required") == set()


def test_client_is_reused_when_injected(recorder):
    recorder.payload = {"result": {"image": base64.b64encode(JPEG).decode()}}
    with httpx.Client(timeout=10) as client:
        provider = CloudflareImageProvider(
            CloudflareImageConfig(
                account_id="acct", api_token="token", base_url=recorder.base_url
            ),
            client=client,
        )
        provider.generate("pitch")
        provider.generate("pitch")
    assert recorder.body


def test_rate_limit_is_retried_once_then_succeeds(recorder, monkeypatch):
    """Workers AI throttles per minute as well as per day; a burst is not a dead end."""
    from app.providers import cloudflare

    waits: list[float] = []
    monkeypatch.setattr(cloudflare.time, "sleep", lambda seconds: waits.append(seconds))
    recorder.script = [
        (429, {"errors": [{"message": "rate limited"}]}),
        (200, {"result": {"image": base64.b64encode(JPEG).decode()}}),
    ]

    image = _provider(recorder).generate("A flat vector illustration of a football pitch")

    assert image.data == JPEG
    assert len(recorder.requests) == 2
    assert waits and 1.0 <= waits[0] <= 120.0


def test_second_rate_limit_is_a_quota_block(recorder, monkeypatch):
    """Two refusals in a row means the daily allowance is gone; stop, do not hammer."""
    from app.providers import cloudflare

    monkeypatch.setattr(cloudflare.time, "sleep", lambda seconds: None)
    recorder.script = [
        (429, {"errors": [{"message": "rate limited"}]}),
        (429, {"errors": [{"message": "rate limited"}]}),
    ]

    with pytest.raises(ProviderUnavailable) as failure:
        _provider(recorder).generate("pitch")

    assert failure.value.reason == "quota"
    assert len(recorder.requests) == 2
