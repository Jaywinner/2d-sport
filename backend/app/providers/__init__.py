"""Provider selection.

``PROVIDER_MODE=gemini`` -> real Google Gemini calls.
``PROVIDER_MODE=offline`` -> deterministic local providers (clearly labelled).

There is deliberately no automatic fallback between the two: if Gemini quota is
exhausted the job blocks and reports it, per the operating requirements.
"""

from __future__ import annotations

from ..settings import get_settings
from .base import ProviderBundle
from .gemini import build_gemini_providers
from .offline import build_offline_providers

_bundle: ProviderBundle | None = None


def get_providers() -> ProviderBundle:
    global _bundle
    settings = get_settings()
    if _bundle is not None and _bundle.mode == settings.provider_mode:
        return _bundle
    if settings.provider_mode == "gemini":
        text, vision, image, tts = build_gemini_providers(settings.gemini)
    else:
        text, vision, image, tts = build_offline_providers()
    _bundle = ProviderBundle(
        mode=settings.provider_mode, text=text, vision=vision, image=image, tts=tts
    )
    return _bundle


def reset_provider_cache() -> None:
    global _bundle
    _bundle = None


def provider_status() -> dict:
    settings = get_settings()
    bundle = get_providers()
    return {
        "mode": bundle.mode,
        "simulated": bundle.is_simulated,
        "providers": bundle.describe(),
        "models": {
            "text": settings.gemini.text_model,
            "vision": settings.gemini.vision_model,
            "image": settings.gemini.image_model,
            "tts": settings.gemini.tts_model,
            "tts_voice": settings.gemini.tts_voice,
        },
        "gemini_key_configured": settings.gemini.configured,
        "notice": (
            "DRY RUN: offline providers in use. No external AI service is called and no "
            "research is performed."
            if bundle.is_simulated
            else "Live Gemini providers."
        ),
    }
