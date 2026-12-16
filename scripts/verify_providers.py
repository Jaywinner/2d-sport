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
from typing import Any
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.settings import get_settings  # noqa: E402


def _ok(message: str) -> None:
    print(f"  ok    {message}")


def _warn(message: str) -> None:
    print(f"  warn  {message}")


def _fail(message: str) -> None:
    print(f"  FAIL  {message}")


def _list_models(settings) -> tuple[set[str], str | None]:
    """Every model name the key can see, following pagination.

    The catalogue is informational: a model id can work without appearing in this
    list, so absence is a warning and only a real call proves availability.
    """
    import httpx

    names: set[str] = set()
    token: str | None = None
    url = f"{settings.gemini.base_url.rstrip('/')}/{settings.gemini.api_version}/models"
    for _ in range(10):
        params: dict[str, Any] = {"key": settings.gemini.api_key, "pageSize": 1000}
        if token:
            params["pageToken"] = token
        try:
            response = httpx.get(url, params=params, timeout=30)
        except httpx.HTTPError as exc:
            return names, f"could not reach the Gemini API: {exc}"
        if response.status_code != 200:
            return names, f"model list returned {response.status_code}: {response.text[:160]}"
        payload = response.json()
        for entry in payload.get("models", []):
            names.add(str(entry.get("name", "")).removeprefix("models:"))
        token = payload.get("nextPageToken")
        if not token:
            break
    return names, None


def check_gemini(settings, failures: list[str], *, with_narration: bool) -> None:
    print("Gemini")
    if not settings.gemini.configured:
        if settings.provider_mode == "gemini":
            _fail("PROVIDER_MODE=gemini but GEMINI_API_KEY is unset; every job would block")
            failures.append("gemini")
        else:
            _warn("GEMINI_API_KEY is not set, skipping")
        return

    available, error = _list_models(settings)
    if error:
        _fail(error)
        failures.append("gemini")
        return
    _ok(f"API key accepted; {len(available)} models visible")

    from app.providers.gemini import build_gemini_providers

    text, vision, image, tts = build_gemini_providers(settings.gemini)

    # A real call is the only proof: model ids can be aliases that the catalogue
    # does not list, and listing does not prove the capability.
    try:
        answer = text.generate_text("Reply with the single word: ready", max_output_tokens=64)
    except Exception as exc:  # noqa: BLE001 - report, do not crash the check
        _fail(f"text model {settings.gemini.text_model} failed: {exc}")
        _suggest(settings.gemini.text_model, available)
        failures.append("gemini-text")
    else:
        _ok(f"text model {settings.gemini.text_model} replied: {answer.strip()[:40]!r}")

    # The pipeline's research and storyboard stages depend on schema-constrained
    # output, which fails differently from plain text.
    try:
        structured = text.generate_json(
            "Name one football tactic and how many outfield players it typically uses.",
            schema={
                "type": "object",
                "properties": {
                    "tactic": {"type": "string"},
                    "players": {"type": "integer"},
                },
                "required": ["tactic", "players"],
            },
            max_output_tokens=800,
        )
    except Exception as exc:  # noqa: BLE001
        _fail(f"structured output with {settings.gemini.text_model} failed: {exc}")
        failures.append("gemini-json")
    else:
        _ok(f"structured output returned {structured}")

    sample = _probe_image()
    try:
        verdict = vision.inspect_image(
            sample,
            mime_type="image/png",
            prompt="Count the shapes. Reply as JSON: {\"shapes\": <int>, \"colour\": \"<name>\"}",
            schema={
                "type": "object",
                "properties": {"shapes": {"type": "integer"}, "colour": {"type": "string"}},
                "required": ["shapes", "colour"],
            },
        )
    except Exception as exc:  # noqa: BLE001
        _fail(f"vision model {settings.gemini.vision_model} failed: {exc}")
        _suggest(settings.gemini.vision_model, available)
        failures.append("gemini-vision")
    else:
        _ok(f"vision model {settings.gemini.vision_model} inspected a test image: {verdict}")

    if with_narration:
        try:
            audio = tts.synthesize(
                "Football is a game of space, and space is created by movement.",
                voice=settings.gemini.tts_voice,
            )
        except Exception as exc:  # noqa: BLE001
            _fail(f"narration model {settings.gemini.tts_model} failed: {exc}")
            failures.append("gemini-tts")
        else:
            out = Path("/tmp/provider-check-narration.wav")
            out.write_bytes(audio.data)
            _ok(
                f"narration synthesised: {len(audio.data)} bytes, {audio.mime_type}, "
                f"voice {audio.voice} -> {out}"
            )

    if settings.image_provider in ("", "gemini"):
        if settings.gemini.image_model in available:
            _ok(f"image model {settings.gemini.image_model} is listed for this key")
        else:
            _warn(
                f"image model {settings.gemini.image_model} is not in the catalogue; "
                "Gemini image models are not on the free tier"
            )


def _suggest(configured: str, available: set[str]) -> None:
    """Point at the closest catalogue entries when a model id is rejected."""
    stem = configured.split("-")[0]
    candidates = sorted(m for m in available if m.startswith(stem))[:12]
    if candidates:
        _warn(f"catalogue has: {', '.join(candidates)}")


def _probe_image() -> bytes:
    """A tiny deterministic PNG, so the vision check needs no fixture file."""
    from io import BytesIO

    from PIL import Image, ImageDraw

    buffer = BytesIO()
    image = Image.new("RGB", (64, 64), (31, 52, 70))
    ImageDraw.Draw(image).rectangle((16, 16, 48, 48), fill=(225, 169, 75))
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def check_production_schemas(settings, failures: list[str]) -> None:
    """Send the schemas the pipeline actually uses.

    Gemini rejects a schema it considers too expensive, and it does so per schema,
    so a small toy schema can pass while the research or storyboard stage fails
    minutes into a render. These calls are cheap and catch that in seconds.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
    from app.providers import get_providers
    from app.schemas import (
        IMAGE_INSPECTION_SCHEMA,
        RESEARCH_SCHEMA,
        SCRIPT_SCHEMA,
        STORYBOARD_SCHEMA,
    )

    text = get_providers().text
    probes = [
        ("research", RESEARCH_SCHEMA, "Return a minimal research brief as JSON."),
        ("script", SCRIPT_SCHEMA, "Return a one-section script as JSON."),
        ("storyboard", STORYBOARD_SCHEMA, "Return a one-scene storyboard as JSON."),
        ("image-inspection", IMAGE_INSPECTION_SCHEMA, "Return a passing inspection as JSON."),
    ]
    for name, schema, prompt in probes:
        try:
            text.generate_json(prompt, schema=schema, max_output_tokens=1200)
        except Exception as exc:  # noqa: BLE001
            _fail(f"{name} schema rejected: {exc}")
            failures.append(f"schema-{name}")
        else:
            _ok(f"{name} schema accepted")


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
        f"(params: {', '.join(image.metadata.get('params') or [])})"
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
    parser.add_argument(
        "--schemas",
        action="store_true",
        help="also send the pipeline's production schemas, which fail separately",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="print every Gemini model this key can see, then exit",
    )
    args = parser.parse_args()

    settings = get_settings()
    print(f"PROVIDER_MODE={settings.provider_mode} IMAGE_PROVIDER={settings.image_provider or '(follow mode)'}")

    if args.list_models:
        if not settings.gemini.configured:
            print("GEMINI_API_KEY is not set")
            return 1
        names, error = _list_models(settings)
        if error:
            print(error)
            return 1
        for name in sorted(names):
            print(name)
        return 0

    failures: list[str] = []

    check_gemini(settings, failures, with_narration=not args.skip_narration)
    if args.schemas:
        check_production_schemas(settings, failures)
    check_cloudflare(settings, failures, args.aspect)

    if failures:
        print(f"\nUnusable: {', '.join(failures)}")
        return 1
    print("\nAll configured providers responded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
