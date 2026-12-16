#!/usr/bin/env python3
"""Verify the AI providers before you trust a production run.

Run this after setting credentials and before creating an episode:

    backend/.venv/bin/python scripts/verify_providers.py

It checks, against the live services:

* Gemini: the API key works, and each configured model id exists for this key.
* Gemini TTS: a short synthesis returns real audio.
* Cloudflare Workers AI: one image comes back, and its size and type are reported.

Nothing here writes to the studio database or spends more than a few Neurons. It
exits non-zero if a provider is configured but unusable, so it is safe to use in a
deploy gate.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.settings import get_settings  # noqa: E402


def _ok(message: str) -> None:
    print(f"  ok    {message}")


def _warn(message: str) -> None:
    print(f"  warn  {message}")


def _fail(message: str) -> None:
    print(f"  FAIL  {message}")


def check_gemini(settings, failures: list[str], *, with_narration: bool) -> None:
    import httpx

    print("Gemini")
    if not settings.gemini.configured:
        if settings.provider_mode == "gemini":
            _fail("PROVIDER_MODE=gemini but GEMINI_API_KEY is unset; every job would block")
            failures.append("gemini")
        else:
            _warn("GEMINI_API_KEY is not set, skipping")
        return

    url = f"{settings.gemini.base_url.rstrip('/')}/{settings.gemini.api_version}/models"
    try:
        response = httpx.get(url, params={"key": settings.gemini.api_key}, timeout=30)
    except httpx.HTTPError as exc:
        _fail(f"could not reach the Gemini API: {exc}")
        failures.append("gemini")
        return
    if response.status_code != 200:
        _fail(f"model list returned {response.status_code}: {response.text[:160]}")
        failures.append("gemini")
        return
    _ok("API key accepted")

    available = {
        m.get("name", "").removeprefix("models:")
        for m in response.json().get("models", [])
    }
    wanted = {
        "text": settings.gemini.text_model,
        "vision": settings.gemini.vision_model,
        "tts": settings.gemini.tts_model,
    }
    if settings.image_provider in ("", "gemini"):
        wanted["image"] = settings.gemini.image_model
    for capability, model in wanted.items():
        if model in available:
            _ok(f"{capability} model {model} is available")
        else:
            _fail(f"{capability} model {model} is not available to this key")
            failures.append(f"gemini-{capability}")

    if with_narration and "tts" in wanted and wanted["tts"] in available:
        from app.providers.gemini import build_gemini_providers

        _, _, _, tts = build_gemini_providers(settings.gemini)
        try:
            audio = tts.synthesize("Football is a game of space.", voice=settings.gemini.tts_voice)
        except Exception as exc:  # noqa: BLE001 - report, do not crash the check
            _fail(f"narration synthesis failed: {exc}")
            failures.append("gemini-tts")
            return
        _ok(
            f"narration synthesised: {len(audio.data)} bytes, {audio.mime_type}, "
            f"voice {audio.voice}"
        )
        out = Path("/tmp/provider-check-narration.wav")
        out.write_bytes(audio.data)
        _ok(f"sample written to {out}")


def check_cloudflare(settings, failures: list[str], aspect: str) -> None:
    print("Cloudflare Workers AI")
    if settings.image_provider != "cloudflare":
        _warn(f"IMAGE_PROVIDER is {settings.image_provider or 'unset'}, skipping")
        return
    if not settings.cloudflare.configured:
        _fail("IMAGE_PROVIDER=cloudflare but CLOUDFLARE_ACCOUNT_ID/CLOUDFLARE_API_TOKEN are unset")
        failures.append("cloudflare")
        return

    from app.providers.cloudflare import build_cloudflare_image_provider

    provider = build_cloudflare_image_provider(settings.cloudflare)
    prompt = (
        "Flat vector editorial illustration, deep navy background, a football pitch seen "
        "from above, two teams of simple figures, warm yellow accents, no text."
    )
    try:
        image = provider.generate(prompt, aspect_ratio=aspect, scene_meta={"scene_id": "S01", "attempt": 1})
    except Exception as exc:  # noqa: BLE001 - report, do not crash the check
        _fail(f"image generation failed: {exc}")
        failures.append("cloudflare")
        return

    _ok(
        f"{image.model} returned {len(image.data)} bytes of {image.mime_type} "
        f"(seed {image.metadata.get('seed')})"
    )
    suffix = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(
        image.mime_type, "bin"
    )
    out = Path(f"/tmp/provider-check-image.{suffix}")
    out.write_bytes(image.data)
    _ok(f"sample written to {out}")

    try:
        from PIL import Image

        with Image.open(out) as pil:
            _ok(f"decoded as {pil.format} {pil.size[0]}x{pil.size[1]}")
            if pil.size[0] < 512:
                _warn("image is small; check the model's output size")
    except Exception as exc:  # noqa: BLE001
        _fail(f"returned bytes are not a readable image: {exc}")
        failures.append("cloudflare")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aspect", default="16:9", help="aspect ratio for the test image")
    parser.add_argument("--skip-narration", action="store_true", help="skip the TTS call")
    args = parser.parse_args()

    settings = get_settings()
    print(f"PROVIDER_MODE={settings.provider_mode} IMAGE_PROVIDER={settings.image_provider or '(follow mode)'}")
    failures: list[str] = []

    check_gemini(settings, failures, with_narration=not args.skip_narration)
    check_cloudflare(settings, failures, args.aspect)

    if failures:
        print(f"\nUnusable: {', '.join(failures)}")
        return 1
    print("\nAll configured providers responded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
