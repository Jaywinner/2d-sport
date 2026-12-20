"""Provider selection.

``PROVIDER_MODE=gemini`` -> real Google Gemini calls.
``PROVIDER_MODE=offline`` -> deterministic local providers (clearly labelled).

Capabilities can be split across vendors, one environment variable each:
``TEXT_PROVIDER``, ``VISION_PROVIDER``, ``IMAGE_PROVIDER``, ``TTS_PROVIDER``. The
intended production setup is ``PROVIDER_MODE=gemini`` (research, vision, narration)
plus ``IMAGE_PROVIDER=cloudflare`` (free-tier illustrations on Workers AI). The
per-capability overrides also let a partly exhausted free tier stay useful: Gemini
meters text requests per day, so illustrations and narration can be real while
research runs on the offline provider, clearly labelled as simulated.

There is deliberately no automatic fallback between providers: if quota is
exhausted the job blocks and reports it, per the operating requirements.
"""

from __future__ import annotations

from .. import runtime_config
from ..settings import get_settings
from .base import ProviderBundle
from .cloudflare import build_cloudflare_providers
from .local import build_local_text_provider
from .piper import build_piper_tts
from .pollinations import build_pollinations_providers
from .vector import build_vector_image_provider
from .gemini import build_gemini_providers
from .offline import build_offline_providers

_bundle: ProviderBundle | None = None
_bundle_key: tuple[str, ...] | None = None


def _selection() -> tuple[str, ...]:
    # Dashboard overrides are included here, and the credential fingerprint is part
    # of the key, so pasting a new API key rebuilds the providers instead of reusing
    # a client holding the old one.
    gemini = runtime_config.gemini_config()
    cloudflare = runtime_config.cloudflare_config()
    return (
        runtime_config.provider_mode(),
        runtime_config.capability("text"),
        runtime_config.capability("vision"),
        runtime_config.capability("image"),
        runtime_config.capability("tts"),
        runtime_config.credential_fingerprint(),
        # Model names belong in the key too: without them a model changed on the
        # dashboard kept the old provider until the process restarted.
        gemini.text_model,
        gemini.vision_model,
        gemini.image_model,
        gemini.tts_model,
        cloudflare.text_model,
        cloudflare.vision_model,
        cloudflare.model,
    )


def _build(kind: str):
    """Return (text, vision, image, tts) for one vendor."""
    settings = get_settings()
    if kind == "gemini":
        return build_gemini_providers(runtime_config.gemini_config())
    if kind in {"free", "pollinations"}:
        if kind == "pollinations":
            text, image = build_pollinations_providers(settings.pollinations)
            offline = build_offline_providers()
            return (text, offline[1], image, offline[3])
        # Keyless live services: Pollinations for research, script and artwork,
        # local Piper for narration. Vision has no free keyless option, so the
        # rule-based inspector stays and the dashboard says so.
        text, _ = build_pollinations_providers(settings.pollinations)
        offline = build_offline_providers()
        tts = build_piper_tts(settings.piper) if settings.piper.available else offline[3]
        # Artwork is drawn, not diffused: the keyless image endpoints cap at
        # 1024x576, watermark the frame and rate-limit, and upscaling that to
        # 1080p is what made the first free episodes look soft.
        return (text, offline[1], build_vector_image_provider(), tts)
    if kind == "local":
        # Local model for text, local Piper for narration; the other two slots are
        # stand-ins that are only used when a capability explicitly asks for them.
        offline = build_offline_providers()
        tts = build_piper_tts(settings.piper) if settings.piper.available else offline[3]
        return (build_local_text_provider(settings.local_llm), offline[1], offline[2], tts)
    if kind == "vector":
        # The studio's own illustrator. Only meaningful in the image slot.
        offline = build_offline_providers()
        return (offline[0], offline[1], build_vector_image_provider(), offline[3])
    if kind == "cloudflare":
        # Workers AI serves words, pictures and the inspector; narration stays with
        # whichever provider the tts capability selects.
        return build_cloudflare_providers(runtime_config.cloudflare_config())
    if kind == "offline":
        return build_offline_providers()
    raise ValueError(
        f"Unknown provider {kind!r}: use gemini, cloudflare, pollinations, "
        "vector (images), local, free or offline"
    )


def get_providers() -> ProviderBundle:
    global _bundle, _bundle_key
    key = _selection()
    if _bundle is not None and _bundle_key == key:
        return _bundle

    mode, text_kind, vision_kind, image_kind, tts_kind = key[:5]
    built: dict[str, tuple] = {}

    def vendor(kind: str) -> tuple:
        if kind not in built:
            built[kind] = _build(kind)
        return built[kind]

    text = vendor(text_kind)[0]
    vision = vendor(vision_kind)[1]
    image = vendor(image_kind)[2]
    tts = vendor(tts_kind)[3]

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
    gemini = runtime_config.gemini_config()
    image_is_cloudflare = bundle.image.name == "cloudflare"
    cloudflare = runtime_config.cloudflare_config()
    vision_is_rules = bundle.has_rule_based_vision
    return {
        "mode": bundle.mode,
        "simulated": bundle.is_simulated,
        "providers": bundle.describe(),
        "models": {
            "text": (
                cloudflare.text_model if bundle.text.name == "cloudflare" else gemini.text_model
            ),
            "vision": (
                cloudflare.vision_model
                if bundle.vision.name == "cloudflare"
                else gemini.vision_model
            ),
            "image": cloudflare.model if image_is_cloudflare else gemini.image_model,
            "tts": gemini.tts_model,
            "tts_voice": gemini.tts_voice,
        },
        "gemini_key_configured": bool(gemini.api_key),
        "gemini_key_source": runtime_config.gemini_key_source(),
        "gemini_key_hint": runtime_config.describe()["gemini"]["key_hint"],
        "cloudflare_configured": bool(runtime_config.cloudflare_config().configured),
        "cloudflare_account_id": runtime_config.cloudflare_config().account_id or "",
        "cloudflare_token_source": runtime_config.cloudflare_token_source(),
        "pollinations": {
            "text_model": settings.pollinations.text_model,
            "image_model": settings.pollinations.image_model,
        },
        "piper_voice": settings.piper.voice if settings.piper.available else None,
        "local_model": settings.local_llm.model_path.name if settings.local_llm.available else None,
        "vision_is_rule_based": vision_is_rules,
        "notice": _notice(bundle),
    }


def _notice(bundle: ProviderBundle) -> str:
    if bundle.text.name == "local-llama":
        narration = (
            "a local Piper voice"
            if bundle.tts.name == "piper"
            else "offline espeak — install a Piper voice for a real narrator"
        )
        return (
            "LOCAL MODE: research, script and storyboard run on a local quantised model "
            f"({get_settings().local_llm.model_path.name}), illustrations come from "
            f"{bundle.image.name} and narration is {narration}. Nothing is metered."
        )
    if bundle.text.name == "pollinations":
        vision = (
            "Illustration inspection is rule-based (dimensions, blankness, text and palette "
            "checks) because no free keyless vision model is available; approve scenes by eye."
            if bundle.has_rule_based_vision
            else "Illustration inspection uses a vision model."
        )
        narration = (
            f"narration is a local Piper voice ({bundle.tts.name})"
            if bundle.tts.name == "piper"
            else "narration is offline espeak — install a Piper voice for a real narrator"
        )
        source = (
            "illustrations are drawn by the studio's own vector illustrator"
            if bundle.image.name == "vector-studio"
            else "illustrations come from Pollinations.AI"
        )
        words = (
            "research and script run on a local model"
            if bundle.text.name == "local-llama"
            else "research and script come from Pollinations.AI"
        )
        return f"FREE MODE: {words}, {source} (keyless, free), {narration}. {vision}"
    if bundle.is_simulated:
        return (
            "DRY RUN: offline providers in use. No external AI service is called and no "
            "research is performed."
        )
    if bundle.image.name == "cloudflare":
        return "Live Gemini text, vision and narration with Cloudflare Workers AI illustrations."
    return "Live Gemini providers."
