"""Pollinations.AI — free, keyless text and image generation.

Every other provider here needs an account and a key, and every keyed free tier is
metered per day. When those allowances are spent the studio can either stop or use
a service that asks for nothing but a prompt. Pollinations is that service: no
signup, no key, one endpoint that takes a prompt and returns text, another that
takes a prompt and returns an image.

Three things learned from using it, all of which shaped this module:

* **Pacing, not quota.** The anonymous tier allows one reply every 45 seconds per
  network, shared between text and images. A scene loop hits that constantly, so a
  refusal is waited out inside the call rather than reported as an exhausted
  quota — otherwise every episode would park itself until midnight.
* **The JSON endpoint is fragile.** ``POST /openai`` resolves its default model to
  an alias it then rejects ("Invalid model or alias") when a sampling parameter is
  attached, and does so intermittently. The plain ``GET /{prompt}`` route is far
  steadier, so short prompts go there first and the JSON route is the fallback.
* **No vision.** The free endpoint refuses image input, so inspection stays with
  the configured vision provider. Free mode therefore runs the rule-based
  inspector, and the dashboard says so instead of implying a model looked at it.

Failures are still mapped, never papered over: a wait we cannot sit through
becomes ``ProviderUnavailable(reason="quota")`` and the worker parks the job.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any, Callable
from urllib.parse import quote

import httpx

from ..settings import PollinationsConfig
from .base import GeneratedImage, ImageProvider, ProviderError, ProviderUnavailable, TextProvider

logger = logging.getLogger(__name__)

# The anonymous tier caps output at 1024px on the long side and silently returns
# that size whatever it is asked for, so there is no point requesting more: the
# provider asks for the capped size and upscales locally to the render size.
_SIZES = {
    "16:9": (1024, 576),
    "9:16": (576, 1024),
    "1:1": (1024, 1024),
    "4:5": (864, 1080),
}

# What the pipeline is handed: large enough for the 1920x1080 stage, above the
# inspector's 1024px short-side floor. Flat vector art upscales cleanly with
# Lanczos; the alternative is a scene blocked for being 1024x576.
_RENDER_SIZES = {
    "16:9": (2048, 1152),
    "9:16": (1152, 2048),
    "1:1": (1440, 1440),
    "4:5": (1152, 1440),
}

# Beyond this a prompt goes to the POST route: long URLs are rejected outright.
_GET_PROMPT_LIMIT = 2200

_FREE_LIMIT = re.compile(r"Retry after (\d+)\s*s", re.IGNORECASE)
_ALIAS_ERROR = "Invalid model or alias"
MAX_PACED_WAITS = 8


class _RateLimited(Exception):
    """Internal: the free tier asked us to wait; it did not refuse us."""

    def __init__(self, wait_seconds: float) -> None:
        super().__init__(f"rate limited for {wait_seconds:.0f}s")
        self.wait_seconds = wait_seconds


def _size_for(aspect_ratio: str) -> tuple[int, int]:
    return _SIZES.get(aspect_ratio, _SIZES["16:9"])


def _render_size_for(aspect_ratio: str) -> tuple[int, int]:
    return _RENDER_SIZES.get(aspect_ratio, _RENDER_SIZES["16:9"])


# The anonymous tier stamps "pollinations.ai" into the bottom-right corner and
# ignores nologo=true. The stamped band is cut away and the rest scaled back to the
# stage size; equal fractions come off both dimensions, so 16:9 survives the crop.
WATERMARK_CROP = 0.07


def _upscale(data: bytes, target: tuple[int, int]) -> tuple[bytes, tuple[int, int], tuple[int, int]]:
    """Crop the stamped corner, enlarge to the stage size. Returns (jpeg, from, to)."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        source = image.size
        width, height = source
        cropped = image.convert("RGB").crop(
            (0, 0, int(width * (1 - WATERMARK_CROP)), int(height * (1 - WATERMARK_CROP)))
        )
    if cropped.size == target:
        buffer = io.BytesIO()
        cropped.save(buffer, format="JPEG", quality=92)
        return buffer.getvalue(), source, cropped.size
    resized = cropped.resize(target, Image.LANCZOS)
    buffer = io.BytesIO()
    resized.save(buffer, format="JPEG", quality=92)
    return buffer.getvalue(), source, target


def _retry_hint(response: httpx.Response) -> float | None:
    match = _FREE_LIMIT.search(response.text or "")
    if match:
        return float(match.group(1)) + 2.0
    header = response.headers.get("retry-after")
    if header and header.strip().isdigit():
        return float(header.strip()) + 2.0
    return None


def _paced(call: Callable[[], Any], *, what: str) -> Any:
    """Run a call, waiting out the free tier's 45-second pacing.

    Waiting costs nothing and keeps the episode moving. Only a wait we cannot sit
    through — too many in a row — is reported as unavailable, which parks the job.
    """
    waits = 0
    while True:
        try:
            return call()
        except _RateLimited as limited:
            waits += 1
            if waits > MAX_PACED_WAITS:
                raise ProviderUnavailable(
                    f"Pollinations kept {what} rate limited after {MAX_PACED_WAITS} waits "
                    f"(last hint {limited.wait_seconds:.0f}s). Its anonymous tier allows one "
                    "reply every 45 seconds per network.",
                    reason="quota",
                ) from limited
            logger.info(
                "Pollinations %s rate limited; waiting %.0fs (wait %d/%d)",
                what,
                limited.wait_seconds,
                waits,
                MAX_PACED_WAITS,
            )
            time.sleep(limited.wait_seconds)


class PollinationsClient:
    def __init__(self, config: PollinationsConfig, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client

    def _request_client(self) -> httpx.Client:
        return self._client or httpx.Client(timeout=self.config.timeout, follow_redirects=True)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.token:
            headers["Authorization"] = f"Bearer {self.config.token}"
        return headers

    def _raise_for_status(self, response: httpx.Response) -> None:
        if response.status_code in (401, 403):
            raise ProviderUnavailable(
                "Pollinations rejected the request. If POLLINATIONS_TOKEN is set, check it; "
                "the service is otherwise keyless.",
                reason="credentials",
            )
        if response.status_code in (429, 402):
            raise _RateLimited(_retry_hint(response) or 45.0)
        if response.status_code in (502, 503, 504):
            # "The Classic API is at its limit right now. Retry after 10s" — the same
            # pacing, expressed as an outage.
            hint = _retry_hint(response)
            if hint is not None:
                raise _RateLimited(hint)
            raise ProviderError(
                f"Pollinations is temporarily unavailable ({response.status_code}).",
                retryable=True,
            )
        if response.status_code >= 400:
            detail = response.text[:300].replace("\n", " ")
            raise ProviderError(
                f"Pollinations returned {response.status_code}: {detail}", retryable=True
            )

    # --- text -----------------------------------------------------------------

    def _get_text(self, prompt: str) -> str:
        client = self._request_client()
        owns_client = self._client is None
        base = self.config.text_url.rsplit("/openai", 1)[0]
        url = f"{base}/{quote(prompt, safe='')}"
        try:
            response = client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError(f"Pollinations request failed: {exc}") from exc
        finally:
            if owns_client:
                client.close()
        self._raise_for_status(response)
        text = response.text.strip()
        if not text:
            raise ProviderError("Pollinations returned an empty reply", retryable=True)
        return text

    def _post_text(self, messages: list[dict[str, str]]) -> str:
        client = self._request_client()
        owns_client = self._client is None
        body: dict[str, Any] = {"messages": messages}
        if self.config.text_model:
            body["model"] = self.config.text_model
        try:
            response = client.post(self.config.text_url, json=body, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ProviderError(f"Pollinations request failed: {exc}") from exc
        finally:
            if owns_client:
                client.close()
        self._raise_for_status(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError(f"Pollinations returned a non-JSON reply: {exc}") from exc
        choices = payload.get("choices") or []
        if not choices:
            raise ProviderError(
                f"Pollinations reply had no choices: {str(payload)[:200]}", retryable=True
            )
        content = (choices[0].get("message") or {}).get("content")
        if isinstance(content, list):
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        text = (content or "").strip()
        if not text:
            raise ProviderError("Pollinations returned an empty reply", retryable=True)
        return text

    def complete(self, prompt: str, system: str | None = None) -> str:
        """Return a text completion, preferring the steadier GET route."""
        combined = f"{system}\n\n{prompt}" if system else prompt

        def long_route() -> str:
            messages: list[dict[str, str]] = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            try:
                return self._post_text(messages)
            except ProviderError as exc:
                if _ALIAS_ERROR not in str(exc):
                    raise
                # The service failed to resolve its own default alias; retrying
                # without a model name lets it choose again.
                logger.info("Pollinations rejected the model alias; retrying with its default")
                self.config.text_model = ""
                return self._post_text(messages)

        if len(combined) <= _GET_PROMPT_LIMIT:
            try:
                return _paced(lambda: self._get_text(combined), what="text")
            except ProviderUnavailable:
                raise
            except ProviderError as exc:
                logger.info("Pollinations GET route failed (%s); trying the JSON route", exc)
        return _paced(long_route, what="text")

    # --- images ---------------------------------------------------------------

    def image(self, prompt: str, *, width: int, height: int, model: str, seed: int) -> bytes:
        params = {
            "width": width,
            "height": height,
            "model": model,
            "seed": seed,
            "nologo": "true",
            "referrer": "football-story-studio",
        }
        url = f"{self.config.image_url}/{quote(prompt[:1800])}"

        def once() -> bytes:
            client = self._request_client()
            owns_client = self._client is None
            try:
                response = client.get(url, params=params)
            except httpx.HTTPError as exc:
                raise ProviderError(f"Pollinations image request failed: {exc}") from exc
            finally:
                if owns_client:
                    client.close()
            self._raise_for_status(response)
            if not response.content:
                raise ProviderError("Pollinations returned an empty image", retryable=True)
            return response.content

        return _paced(once, what="image")


class PollinationsTextProvider(TextProvider):
    name = "pollinations"

    def __init__(self, client: PollinationsClient) -> None:
        self.client = client

    def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        # The endpoint enforces no schema, so the shape is stated in the prompt and
        # validated by the caller. A malformed reply is retried once: a second
        # chance is cheaper than a failed episode.
        instruction = (
            "Reply with a single JSON object and nothing else — no prose, no code fence. "
            "It must satisfy this JSON Schema:\n"
            f"{json.dumps(schema, separators=(',', ':'))}"
        )
        last: ProviderError | None = None
        for _ in range(2):
            text = self.client.complete(f"{prompt}\n\n{instruction}", system)
            try:
                return _json_from_text(text)
            except ProviderError as exc:
                last = exc
                logger.warning("Pollinations JSON reply unusable: %s", exc)
        raise last or ProviderError("Pollinations returned no JSON", retryable=True)

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        return self.client.complete(prompt, system)


# Diffusion models weight the opening words, and the anonymous Flux endpoint drifts
# towards photography when a scene mentions a stadium or a crowd. The style lock
# repeats the studio's look at the front of the prompt, where it is actually read.
_STYLE_LOCK = (
    "flat vector editorial illustration, screen-printed poster, bold simplified "
    "shapes, thin outlines, limited palette of navy, amber and cream, no photograph, "
    "no realistic rendering, no text"
)


class PollinationsImageProvider(ImageProvider):
    name = "pollinations"

    def __init__(self, client: PollinationsClient) -> None:
        self.client = client

    def generate(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
        reference_images: list[tuple[bytes, str]] | None = None,
        negative_prompt: str | None = None,
        model: str | None = None,
        scene_meta: dict[str, Any] | None = None,
    ) -> GeneratedImage:
        width, height = _size_for(aspect_ratio)
        text = prompt
        if negative_prompt:
            text = f"{text}\n\nAvoid: {negative_prompt}."
        # A stable seed per scene keeps a retry close to the previous attempt instead
        # of rerolling the composition, which is what the art direction asks for.
        seed = _seed_for(scene_meta, text)
        chosen = model or self.client.config.image_model
        started = time.monotonic()
        styled = f"{_STYLE_LOCK}. {text}"
        data = self.client.image(styled, width=width, height=height, model=chosen, seed=seed)
        data, source, final = _upscale(data, _render_size_for(aspect_ratio))
        logger.info(
            "Pollinations image requested %dx%d, got %dx%d, delivered %dx%d (model=%s) in %.1fs",
            width,
            height,
            source[0],
            source[1],
            final[0],
            final[1],
            chosen,
            time.monotonic() - started,
        )
        return GeneratedImage(
            data=data,
            mime_type="image/jpeg",
            model=chosen,
            provider=self.name,
            width=final[0],
            height=final[1],
            metadata={
                "aspect_ratio": aspect_ratio,
                "seed": seed,
                "source_size": list(source),
                "upscaled": list(source) != list(final),
                "watermark_crop": WATERMARK_CROP,
                # The free tier has no image-to-image, so references shape the prompt
                # only. Recorded so the QA record is not misleading.
                "references_sent": 0,
                "references_available": len(reference_images or []),
            },
        )


def _json_from_text(text: str) -> dict[str, Any]:
    """Pull a JSON object out of a reply that may be fenced or prefixed."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        parts = cleaned.split("```")
        cleaned = (parts[1] if len(parts) > 1 else cleaned).strip()
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Pollinations returned invalid JSON: {exc}") from exc
    raise ProviderError("Pollinations returned no JSON object", retryable=True)


def _seed_for(scene_meta: dict[str, Any] | None, prompt: str) -> int:
    """Stable per scene, attempt and round.

    Attempt and round belong in the seed: a regeneration that keeps the prompt
    identical would otherwise draw the same picture again, and the operator would
    be told three times that the scene failed for the same reason.
    """
    key = ""
    if scene_meta:
        key = "|".join(
            str(scene_meta.get(part) or "")
            for part in ("scene_id", "attempt", "round")
        )
    digest = hashlib.sha256(f"{key}|{prompt}".encode()).hexdigest()
    return int(digest[:8], 16) % 2_147_483_647


def build_pollinations_providers(config: PollinationsConfig) -> tuple[TextProvider, ImageProvider]:
    client = PollinationsClient(config)
    return PollinationsTextProvider(client), PollinationsImageProvider(client)
