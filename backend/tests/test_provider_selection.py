"""Provider selection: capabilities can be split across vendors.

The production target is Gemini for research, vision and narration with Cloudflare
Workers AI for illustrations, so the selection logic has to prove that mixture
works and that a misconfiguration is loud instead of silently falling back.
"""

from __future__ import annotations

import pytest

from app.providers import get_providers, provider_status, reset_provider_cache


@pytest.fixture(autouse=True)
def _clean_provider_cache():
    reset_provider_cache()
    yield
    reset_provider_cache()


def _reload_settings(monkeypatch, **env):
    from app.settings import reset_settings_cache

    for key, value in env.items():
        monkeypatch.setenv(key, value)
    reset_settings_cache()


def test_offline_mode_uses_only_offline_providers(env):
    bundle = get_providers()
    assert bundle.text.name == "offline-template"
    assert bundle.image.name == "offline-flat-vector"
    assert bundle.is_simulated is True


def test_image_provider_can_be_cloudflare_while_text_stays_offline(env, monkeypatch):
    _reload_settings(
        monkeypatch,
        IMAGE_PROVIDER="cloudflare",
        CLOUDFLARE_ACCOUNT_ID="acct",
        CLOUDFLARE_API_TOKEN="token",
    )
    bundle = get_providers()
    assert bundle.image.name == "cloudflare"
    assert bundle.text.name == "offline-template"
    # A single real capability does not make the episode a dry run, but the status
    # still reports per-capability providers so the UI can say which is which.
    assert provider_status()["providers"]["image"] == "cloudflare"
    assert provider_status()["providers"]["tts"] == "offline-espeak"


def test_gemini_mode_with_cloudflare_images_is_the_production_target(env, monkeypatch):
    _reload_settings(
        monkeypatch,
        PROVIDER_MODE="gemini",
        GEMINI_API_KEY="test-key",
        IMAGE_PROVIDER="cloudflare",
        CLOUDFLARE_ACCOUNT_ID="acct",
        CLOUDFLARE_API_TOKEN="token",
    )
    bundle = get_providers()
    assert bundle.text.name == "gemini"
    assert bundle.vision.name == "gemini"
    assert bundle.tts.name == "gemini"
    assert bundle.image.name == "cloudflare"
    assert bundle.is_simulated is False
    status = provider_status()
    assert status["models"]["image"] == "@cf/black-forest-labs/flux-2-klein-9b"
    assert status["cloudflare_configured"] is True


def test_unknown_image_provider_fails_loudly(env, monkeypatch):
    _reload_settings(monkeypatch, IMAGE_PROVIDER="midjourney")
    with pytest.raises(ValueError):
        get_providers()


def test_missing_cloudflare_credentials_is_reported_as_a_warning(env, monkeypatch):
    _reload_settings(monkeypatch, IMAGE_PROVIDER="cloudflare")
    from app.settings import get_settings

    warnings = " ".join(get_settings().validate())
    assert "CLOUDFLARE_ACCOUNT_ID" in warnings
    assert "block" in warnings


def test_gemini_mode_with_offline_images_flags_a_partial_dry_run(env, monkeypatch):
    _reload_settings(
        monkeypatch, PROVIDER_MODE="gemini", GEMINI_API_KEY="test-key", IMAGE_PROVIDER="offline"
    )
    bundle = get_providers()
    assert bundle.text.name == "gemini"
    assert bundle.image.name == "offline-flat-vector"
    assert bundle.is_simulated is True


def test_episode_reports_which_provider_produced_each_asset(db, episode_id):
    """The dashboard reads per-asset providers, not just the configured mode."""
    from app.main import _episode_providers, _episode_or_404

    db.execute(
        """INSERT INTO illustrations(id, episode_id, scene_id, attempt, correction_round, prompt,
            characters, storage_key, width, height, mime_type, size_bytes, status, provider, model,
            created_at)
           VALUES('ill1', ?, 'S01', 1, 1, 'p', '[]', 'k', 1920, 1080, 'image/jpeg', 10,
                  'APPROVED', 'cloudflare', '@cf/black-forest-labs/flux-1-schnell', 'now')""",
        (episode_id,),
    )
    db.commit()
    row = _episode_or_404(db, episode_id)
    providers = _episode_providers(row, db)
    assert providers["images"] == ["cloudflare"]
    # Narration was never generated in this fixture, so it reports nothing rather
    # than inventing a vendor.
    assert providers["narration"] == []
    assert providers["simulated"] is True  # the episode itself ran in offline mode


def test_thinking_config_matches_model_family():
    """Gemini 3+ uses thinkingLevel, 2.5 uses thinkingBudget, older models neither.

    Sending the wrong key is a 400, and leaving thinking on silently empties short
    replies by spending the output budget before the answer.
    """
    from app.providers.gemini import _thinking_config
    from app.settings import GeminiConfig

    config = GeminiConfig(api_key="k", thinking_level="low", thinking_budget=0)
    assert _thinking_config(config, "gemini-3.5-flash") == {"thinkingLevel": "low"}
    assert _thinking_config(config, "gemini-4-neon") == {"thinkingLevel": "low"}
    assert _thinking_config(config, "gemini-2.5-flash-preview-tts") == {"thinkingBudget": 0}
    assert _thinking_config(config, "gemma-4-31b-it") == {}


def test_thinking_config_can_be_left_to_the_server():
    from app.providers.gemini import _thinking_config
    from app.settings import GeminiConfig

    config = GeminiConfig(api_key="k", thinking_level="default")
    assert _thinking_config(config, "gemini-3.5-flash") == {}


def test_max_tokens_without_text_is_reported_as_a_budget_problem():
    from app.providers.base import ProviderError
    from app.providers.gemini import _parse_json

    payload = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
    with pytest.raises(ProviderError) as excinfo:
        _parse_json(payload)
    assert "output budget" in str(excinfo.value)


def test_structured_reply_survives_a_code_fence():
    from app.providers.gemini import _parse_json

    payload = {
        "candidates": [
            {"content": {"parts": [{"text": '```json\n{"tactic": "gegenpress"}\n```'}]}}
        ]
    }
    assert _parse_json(payload) == {"tactic": "gegenpress"}


class _StubClient:
    """Stands in for the HTTP client: replays payloads, counts calls."""

    def __init__(self, payloads):
        from app.settings import GeminiConfig

        self.config = GeminiConfig(api_key="k", text_model="gemini-3.5-flash")
        self.payloads = list(payloads)
        self.bodies = []

    def generate_content(self, model, body):
        # Snapshot: the provider mutates its body between attempts, and the request
        # that was actually sent is what this test is about.
        import copy

        self.bodies.append(copy.deepcopy(body))
        return self.payloads.pop(0)


def test_empty_reply_is_retried_with_a_larger_budget():
    """A thinking model can spend the whole budget before answering; grow it."""
    from app.providers.gemini import GeminiTextProvider

    empty = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
    good = {"candidates": [{"content": {"parts": [{"text": "ready"}]}}]}
    client = _StubClient([empty, good])
    provider = GeminiTextProvider(client)

    assert provider.generate_text("hi", max_output_tokens=64) == "ready"
    assert client.bodies[0]["generationConfig"]["maxOutputTokens"] == 64
    assert client.bodies[1]["generationConfig"]["maxOutputTokens"] == 256
    assert client.bodies[1]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}


def test_persistent_empty_replies_stop_after_two_attempts():
    from app.providers.base import ProviderError
    from app.providers.gemini import GeminiTextProvider

    empty = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
    client = _StubClient([empty, empty, empty, empty])
    with pytest.raises(ProviderError):
        GeminiTextProvider(client).generate_text("hi", max_output_tokens=64)
    assert len(client.bodies) == 2


def test_schema_filter_keeps_structure_and_drops_expensive_constraints():
    """Gemini rejects unknown keywords and cheap-looking-but-expensive constraints.

    Numeric bounds and array limits are what it calls "too many states for serving",
    so they go; field names that happen to look like keywords are data and stay.
    """
    from app.providers.gemini import sanitize_schema

    schema = {
        "type": "object",
        "additionalProperties": False,
        "$defs": {"x": {"type": "string"}},
        "properties": {
            "oneOf": {"type": "string"},
            "score": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 40,
                "uniqueItems": True,
            },
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "note": {"type": "string", "description": "x" * 400},
        },
        "required": ["score"],
    }
    cleaned = sanitize_schema(schema)
    assert cleaned == {
        "type": "object",
        "properties": {
            "oneOf": {"type": "string"},
            "score": {"type": "number"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "note": {"type": "string", "description": "x" * 160},
        },
        "required": ["score"],
    }


def test_schema_filter_keeps_short_enums_and_drops_long_ones():
    """The script's nine section kinds must survive, or the model invents labels.

    Dropping every enum above six values cost a live run: the model produced
    "hook_and_context" and failed validation. Long literals and huge enum sets are
    what Gemini objects to, not nine short words.
    """
    from app.providers.gemini import sanitize_schema

    kinds = ["hook", "context", "question", "background", "explanation", "example",
             "counterargument", "consequences", "conclusion"]
    assert sanitize_schema({"type": "string", "enum": kinds})["enum"] == kinds

    long_enum = {"type": "string", "enum": ["a" * 60, "b" * 60]}
    many_enum = {"type": "string", "enum": [f"v{i}" for i in range(40)]}
    assert sanitize_schema(long_enum) == {"type": "string"}
    assert sanitize_schema(many_enum) == {"type": "string"}


def test_capabilities_can_be_split_independently(monkeypatch):
    """A partly exhausted quota is usable: narration live, research simulated.

    Gemini meters text requests per day, so a real voice and real illustrations
    should not be held hostage by the text quota. Each capability picks its vendor
    from its own variable.
    """
    from app.providers import get_providers, reset_provider_cache
    from app.settings import reset_settings_cache

    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("TTS_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("VISION_PROVIDER", "offline")
    reset_settings_cache()
    reset_provider_cache()

    bundle = get_providers()
    assert bundle.text.name == "offline-template"
    assert bundle.vision.name == "offline-rule-inspector"
    assert bundle.tts.name == "gemini"

    reset_settings_cache()
    reset_provider_cache()


def test_unknown_capability_provider_is_reported():
    from app.settings import Settings

    warnings = Settings(provider_mode="gemini", text_provider="openai").validate()
    assert any("TEXT_PROVIDER" in warning for warning in warnings)


def test_request_body_drops_thinking_after_a_refusal():
    """Gemini 3.8 rejects thinkingLevel MINIMAL; the client must adapt, not fail.

    The family is not uniform, so a level accepted by one model can be a 400 on the
    next. Once a model refuses the control, every later request to it omits it.
    """
    from app.providers.gemini import GeminiClient
    from app.settings import GeminiConfig

    client = GeminiClient(GeminiConfig(api_key="k"))
    body = {
        "contents": [{"parts": [{"text": "hi"}]}],
        "generationConfig": {"maxOutputTokens": 64, "thinkingConfig": {"thinkingLevel": "minimal"}},
    }
    assert client._request_body("gemini-3.8-flash", body)["generationConfig"]["thinkingConfig"]

    client._no_thinking.add("gemini-3.8-flash")
    stripped = client._request_body("gemini-3.8-flash", body)
    assert "thinkingConfig" not in stripped["generationConfig"]
    assert stripped["generationConfig"]["maxOutputTokens"] == 64
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}


def test_local_and_offline_providers_are_not_metered(db):
    """A local model or a rule-based inspector must not spend a paid daily slot."""
    from app.providers.budgeted import budgeted_bundle
    from app.providers.offline import build_offline_providers

    text, vision, image, tts = build_offline_providers()
    bundle = budgeted_bundle(
        db,
        type("B", (), {"mode": "offline", "text": text, "vision": vision, "image": image, "tts": tts})(),
        {"text": 1, "vision": 1, "image": 1, "tts": 1},
    )
    # Two calls each would raise BudgetSpent if they were metered.
    for _ in range(2):
        bundle.text.generate_text("hello", system="be brief")
        bundle.image.generate("a football pitch, flat vector", aspect_ratio="16:9")
