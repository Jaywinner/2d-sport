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
    assert status["models"]["image"] == "@cf/black-forest-labs/flux-1-schnell"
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
