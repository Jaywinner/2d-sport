"""Provider selection.

``PROVIDER_MODE=gemini`` -> real Google Gemini calls.
``PROVIDER_MODE=offline`` -> deterministic local providers (clearly labelled).

Capabilities can be split across vendors with ``IMAGE_PROVIDER``. The intended
production setup is ``PROVIDER_MODE=gemini`` (research, vision, narration) plus
``IMAGE_PROVIDER=cloudflare`` (free-tier illustrations on Workers AI).

There is deliberately no automatic fallback between providers: if quota is
exhausted the job blocks and reports it, per the operating requirements.
"""

from __future__ import annotations

from ..settings import get_settings
from .base import ProviderBundle
from .cloudflare import build_cloudflare_image_provider
from .gemini import build_gemini_providers
from .offline import build_offline_providers

_bundle: ProviderBundle | None = None
_bundle_key: tuple[str, ...] | None = None


def _selection() -> tuple[str, str]:
    settings = get_settings()
    return settings.provider_mode, settings.image_provider or settings.provider_mode


def _image_provider_for(kind: str, fallback):
    settings = get_settings()
    if kind == "cloudflare":
        return build_cloudflare_image_provider(settings.cloudflare)
    if kind == "gemini":
        return build_gemini_providers(settings.gemini)[2]
    if kind == "offline":
        return build_offline_providers()[2]
    raise ValueError(f"Unknown IMAGE_PROVIDER {kind!r}: use gemini, cloudflare or offline")


def get_providers() -> ProviderBundle:
    global _bundle, _bundle_key
    key = _selection()
    if _bundle is not None and _bundle_key == key:
        return _bundle

    settings = get_settings()
    mode, image_kind = key

    if mode == "gemini":
        text, vision, image, tts = build_gemini_providers(settings.gemini)
    else:
        text, vision, image, tts = build_offline_providers()

    if image_kind != mode:
        image = _image_provider_for(image_kind, image)

    _bundle = ProviderBundle(mode=mode, text=text, vision=vision, image=image, tts=tts)
    _bundle_key = key
    return _bundle


def reset_provider_cache() -> None:
    global _bundle, _bundle_key
    _bundle = None
    _bundle_key = None


def provider_status() -> dict:
    settings = get_settings()
    bundle = get_providers()
    image_is_cloudflare = bundle.image.name == "cloudflare"
    return {
        "mode": bundle.mode,
        "simulated": bundle.is_simulated,
        "providers": bundle.describe(),
        "models": {
            "text": settings.gemini.text_model,
            "vision": settings.gemini.vision_model,
            "image": settings.cloudflare.model if image_is_cloudflare else settings.gemini.image_model,
            "tts": settings.gemini.tts_model,
            "tts_voice": settings.gemini.tts_voice,
        },
        "gemini_key_configured": settings.gemini.configured,
        "cloudflare_configured": settings.cloudflare.configured,
        "notice": _notice(bundle),
    }


def _notice(bundle: ProviderBundle) -> str:
    if bundle.is_simulated:
        return (
            "DRY RUN: offline providers in use. No external AI service is called and no "
            "research is performed."
        )
    if bundle.image.name == "cloudflare":
        return "Live Gemini text, vision and narration with Cloudflare Workers AI illustrations."
    return "Live Gemini providers."
