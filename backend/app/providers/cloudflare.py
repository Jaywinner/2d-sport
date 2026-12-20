"""Cloudflare Workers AI image generation.

Workers AI hosts several text-to-image models on one REST endpoint, billed in
Neurons against a daily free allowance rather than per-token. That makes it the
free-tier option for illustrations while Gemini stays the text/vision/narration
provider.

Two request shapes are supported, because the models disagree:

* JSON models (``flux-1-schnell``, the Stable Diffusion family, Dreamshaper):
  ``{"prompt": ..., "steps": ..., "seed": ...}`` and a JSON reply carrying a
  base64 image. Only the SDXL family accepts ``width``/``height``, so those
  parameters are sent only for models known to take them.
* Multipart models (``flux-2-dev`` and friends): ``prompt`` plus optional input
  images, which is the only way to pass character references here.

Cloudflare caps ``prompt`` at 2048 characters, far below the art-direction brief
the pipeline composes, so prompts are fitted rather than truncated blindly: the
scene brief and the style tail survive, the middle is trimmed.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any

import httpx

from ..settings import CloudflareImageConfig
from .base import (
    GeneratedImage,
    ImageProvider,
    ProviderError,
    ProviderUnavailable,
    TextProvider,
    VisionProvider,
)

logger = logging.getLogger(__name__)

PROMPT_LIMIT = 2048

# Workers AI validates each model against its own JSON schema and rejects unknown
# properties outright ("Additional or unevaluated properties '/seed' ... not
# allowed"). The schemas are not uniform and they change, so this table is a
# starting point rather than the truth: `_negotiate_params` drops whatever the
# model complains about and remembers the answer for the rest of the process.
_SIZED_MODELS = ("stable-diffusion", "sdxl", "dreamshaper", "lightning", "flux-2", "leonardo")
# Only these two draw a clean 1280x720. SDXL and its relatives were trained on
# fixed buckets and 1280x720 is not one of them, so they keep 1024x576.
_WIDE_NATIVE_MODELS = ("flux-2", "leonardo")
_MULTIPART_MODELS = ("flux-2",)

# Flux 1 schnell is distilled for four steps. The Flux 2 and Leonardo models are
# not, and at four steps they return soft, unfinished frames, so each family gets
# the step count it was trained for rather than one number for all of them.
_STEPS_FOR_MODEL: tuple[tuple[str, int], ...] = (
    ("flux-1-schnell", 4),
    ("flux-2", 28),
    ("leonardo", 25),
    ("lightning", 4),
)

# Parameters a model family is documented to accept, beyond `prompt`.
_FAMILY_PARAMS: dict[str, set[str]] = {
    "flux-1": {"steps"},
    # Flux 2 and Leonardo take a true aspect ratio, so a 16:9 scene is drawn wide
    # instead of being cropped out of a square.
    "flux-2": {"width", "height", "steps"},
    "leonardo": {"width", "height", "num_steps"},
    "stable-diffusion": {"width", "height", "num_steps"},
    "sdxl": {"width", "height", "num_steps"},
    "dreamshaper": {"width", "height", "num_steps"},
    "lightning": {"width", "height", "num_steps"},
}

# Per-model overrides discovered at runtime, so a rejected property costs one extra
# request per process instead of one per scene.
_LEARNED_PARAMS: dict[str, set[str]] = {}


def _is_sized(model: str) -> bool:
    return any(marker in model for marker in _SIZED_MODELS)


def _is_multipart(model: str) -> bool:
    return any(marker in model for marker in _MULTIPART_MODELS)


def _family_params(model: str) -> set[str]:
    if model in _LEARNED_PARAMS:
        return set(_LEARNED_PARAMS[model])
    for family, params in _FAMILY_PARAMS.items():
        if family in model:
            return set(params)
    return set()


def _rejected_properties(detail: str) -> set[str]:
    """Names of parameters Cloudflare said it does not accept.

    The message reads "Additional or unevaluated properties '/seed' at '/' not
    allowed", sometimes with several names separated by commas.
    """
    marker = "properties"
    if marker not in detail:
        return set()
    fragment = detail.split(marker, 1)[1]
    fragment = fragment.split(" at ", 1)[0]
    names = set()
    for chunk in fragment.replace('"', "'").split(","):
        name = chunk.strip().strip("'/ ").strip()
        if name and name.replace("_", "").isalnum() and not name[0].isdigit():
            names.add(name)
    return names


def fit_prompt(prompt: str, limit: int = PROMPT_LIMIT) -> str:
    """Trim a long brief to the provider's limit without losing the brief.

    The tail of these prompts carries the framing and style instructions, so a
    plain ``prompt[:limit]`` would cut exactly the part that makes the picture
    usable. Keep the head and the tail, drop the middle.
    """
    prompt = prompt.strip()
    if len(prompt) <= limit:
        return prompt
    keep_tail = limit // 3
    head = prompt[: limit - keep_tail - 1].rstrip()
    tail = prompt[-keep_tail:].lstrip()
    return f"{head}\n{tail}"


class CloudflareImageProvider(ImageProvider):
    name = "cloudflare"

    def __init__(self, config: CloudflareImageConfig, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client

    @property
    def endpoint(self) -> str:
        return (
            f"{self.config.base_url.rstrip('/')}/accounts/{self.config.account_id}"
            f"/ai/run/{self.config.model}"
        )

    def _request_client(self) -> httpx.Client:
        if self._client is not None:
            return self._client
        return httpx.Client(timeout=self.config.timeout)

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
        if not self.config.configured:
            raise ProviderUnavailable(
                "Cloudflare Workers AI credentials are missing: set CLOUDFLARE_ACCOUNT_ID "
                "and CLOUDFLARE_API_TOKEN.",
                reason="credentials",
            )

        chosen_model = model or self.config.model
        text = fit_prompt(prompt)
        if negative_prompt:
            avoid = f"Avoid: {negative_prompt}."
            if len(text) + len(avoid) + 1 <= PROMPT_LIMIT:
                text = f"{text}\n{avoid}"

        headers = {"Authorization": f"Bearer {self.config.api_token}"}
        client = self._request_client()
        owns_client = self._client is None
        multipart = bool(_is_multipart(chosen_model) or reference_images)

        attempts = 0
        while True:
            attempts += 1
            try:
                response, sent = self._post(
                    client, headers, chosen_model, text, aspect_ratio, reference_images, multipart
                )
            except httpx.HTTPError as exc:
                raise ProviderError(f"Cloudflare Workers AI request failed: {exc}") from exc

            if response.status_code in (401, 403):
                if owns_client:
                    client.close()
                raise ProviderUnavailable(
                    "Cloudflare rejected the credentials. Check CLOUDFLARE_API_TOKEN has "
                    "Workers AI permission and CLOUDFLARE_ACCOUNT_ID is correct.",
                    reason="credentials",
                )
            if response.status_code == 429 and attempts < 2:
                # Workers AI limits requests per minute as well as Neurons per day, and
                # a scene loop fires as fast as the network allows. One paced retry
                # rides out the per-minute window; a real daily cap still blocks.
                delay = _retry_delay(response)
                logger.info("Workers AI rate limited; retrying in %.0fs", delay)
                time.sleep(delay)
                continue
            if response.status_code == 429:
                if owns_client:
                    client.close()
                raise ProviderUnavailable(_quota_message(_error_detail(response)), reason="quota")
            if response.status_code >= 400:
                if owns_client:
                    client.close()
                detail = _error_detail(response)
                raise ProviderError(
                    f"Cloudflare Workers AI returned {response.status_code}: {detail}",
                    retryable=True,
                )
            break

        if owns_client:
            client.close()

        data, mime = _extract_image(response)
        return GeneratedImage(
            data=data,
            mime_type=mime,
            model=chosen_model,
            provider=self.name,
            metadata={"aspect_ratio": aspect_ratio, "params": sorted(sent)},
        )

    def _post(
        self,
        client: httpx.Client,
        headers: dict[str, str],
        model: str,
        text: str,
        aspect_ratio: str,
        reference_images: list[tuple[bytes, str]] | None,
        multipart: bool,
    ) -> tuple[httpx.Response, set[str]]:
        """POST once, and re-POST without any parameter the model refuses.

        Cloudflare validates against a per-model schema and answers 400 with the
        offending property names. Guessing the schema wrong once per process is
        acceptable; doing it per scene is not, so the accepted set is cached.
        """
        allowed = _family_params(model)
        width, height = _size_for(aspect_ratio, model)
        steps = _steps_for(model, self.config.steps)
        sent: set[str] = set()

        for _ in range(3):
            fields: dict[str, Any] = {}
            if "steps" in allowed:
                fields["steps"] = steps
            if "num_steps" in allowed:
                fields["num_steps"] = steps
            if _is_sized(model):
                if "width" in allowed:
                    fields["width"] = width
                if "height" in allowed:
                    fields["height"] = height

            if multipart:
                data = {"prompt": text, **{k: str(v) for k, v in fields.items()}}
                response = client.post(
                    self.endpoint,
                    headers=headers,
                    data=data,
                    files=[
                        ("input_image", (f"reference{i}", payload, mime))
                        for i, (payload, mime) in enumerate(reference_images or [])
                    ],
                )
            else:
                response = client.post(
                    self.endpoint, headers=headers, json={"prompt": text, **fields}
                )

            sent = {"prompt", *fields}
            if response.status_code != 400:
                _LEARNED_PARAMS[model] = allowed
                return response, sent

            rejected = _rejected_properties(_error_detail(response))
            rejected &= allowed
            if not rejected:
                return response, sent
            allowed -= rejected

        return response, sent


def _steps_for(model: str, configured: int) -> int:
    """The step count for this family, unless the operator asked for more."""
    for marker, steps in _STEPS_FOR_MODEL:
        if marker in model:
            return max(configured, steps)
    return configured


def _size_for(aspect_ratio: str, model: str = "") -> tuple[int, int]:
    """Frame size for the aspect ratio, at the resolution the family draws at.

    A square-only family ignores this and returns 1024x1024; the renderer crops it.
    The sized families are asked for 16:9 directly, which is the difference between
    a composed widescreen frame and a square one with its top and bottom cut off.
    """
    wide = any(marker in model for marker in _WIDE_NATIVE_MODELS)
    if aspect_ratio == "9:16":
        return (720, 1280) if wide else (576, 1024)
    if aspect_ratio == "1:1":
        return 1024, 1024
    return (1280, 720) if wide else (1024, 576)


def _retry_delay(response: httpx.Response, default: float = 25.0) -> float:
    """Seconds to wait before one retry, honouring the server's own advice."""
    header = response.headers.get("retry-after")
    if header:
        try:
            return max(1.0, min(120.0, float(header)))
        except ValueError:
            pass
    return default


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200] or "no detail"
    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            return str(first.get("message") or first)[:200]
        return str(first)[:200]
    return str(payload.get("messages") or payload)[:200]


def _extract_image(response: httpx.Response) -> tuple[bytes, str]:
    """Cloudflare replies with JSON for some models and raw bytes for others."""
    content_type = (response.headers.get("content-type") or "").split(";")[0].strip()
    if content_type.startswith("image/"):
        return response.content, content_type

    try:
        payload = response.json()
    except ValueError as exc:
        raise ProviderError("Cloudflare returned neither an image nor JSON") from exc

    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict):
        encoded = result.get("image") or result.get("images")
        if isinstance(encoded, list) and encoded:
            encoded = encoded[0]
        if isinstance(encoded, str) and encoded:
            return _decode(encoded), _guess_mime(encoded, content_type)
    if isinstance(result, str) and result:
        return _decode(result), _guess_mime(result, content_type)
    raise ProviderError(f"Cloudflare reply carried no image: {str(payload)[:200]}")


def _decode(value: str) -> bytes:
    if value.startswith("data:"):
        value = value.split(",", 1)[-1]
    try:
        return base64.b64decode(value, validate=False)
    except Exception as exc:  # pragma: no cover - malformed provider payload
        raise ProviderError("Cloudflare returned an image that is not valid base64") from exc


def _guess_mime(encoded: str, content_type: str) -> str:
    if encoded.startswith("data:"):
        header = encoded[5:].split(";", 1)[0]
        if header:
            return header
    return "image/jpeg" if content_type != "image/png" else "image/png"


def build_cloudflare_image_provider(
    config: CloudflareImageConfig, client: httpx.Client | None = None
) -> ImageProvider:
    return CloudflareImageProvider(config, client=client)


# ------------------------------------------------------------------------ chat
#
# Workers AI also serves text and vision models on the same /ai/run endpoint, as
# chat completions. That matters when a Gemini free tier is spent: research,
# script and storyboard are the token-hungry stages, and a daily allowance of
# Neurons keeps the studio producing while narration stays on Gemini TTS.
#
# Two behaviours shape this client:
#
# * ``response_format: {"type": "json_object"}`` is honoured by the instruct
#   models but is a hint, not a guarantee, and reasoning models (gpt-oss) put
#   their thinking in a separate field. JSON is therefore extracted from the
#   content rather than trusted, and fences are stripped.
# * ``max_tokens`` covers the reasoning tokens too, so a budget sized for the
#   answer alone truncates mid-object. The floor keeps room for both.

JSON_TOKEN_FLOOR = 4096
# A ten-minute script is one large JSON object. Too small a ceiling truncates it
# mid-object, and the largest value is capped because models reject a budget above
# their context window.
JSON_TOKEN_CEILING = 16384

# Models that refuse to run until their licence is accepted in the Cloudflare
# dashboard. Accepting one is a legal agreement, so the studio never does it and
# reports exactly what the operator has to do.
_AGREEMENT_MARKERS = ("Model Agreement", "you must submit the prompt 'agree'")

# Cloudflare separates the two 429s only in the message body: a per-minute window
# clears by itself, a spent daily Neuron allocation clears at midnight UTC. Telling
# the operator "rate limit" when the day is gone sends them looking for the wrong
# problem, so the body is read.
_DAILY_ALLOCATION_MARKERS = ("daily free allocation", "neurons")


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


def _first_json_object(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of a reply that may be chatty.

    Instruct models sometimes wrap the object in prose or in a fenced block, and a
    truncated reply can still contain a smaller complete object. Both are handled
    here so the caller sees either a dict or a precise error.
    """
    cleaned = _strip_fences(text)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass

    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned[index:])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ProviderError(
        f"Cloudflare reply was not JSON: {cleaned[:200] or '(empty reply)'}"
    )


class CloudflareChatProvider(TextProvider):
    """Text/JSON reasoning on Workers AI."""

    name = "cloudflare"

    def __init__(self, config: CloudflareImageConfig, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client

    @property
    def model(self) -> str:
        return self.config.text_model

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "model": self.config.text_model,
            "metered": self.metered,
            "free_tier": "10,000 Neurons/day on the Workers Free plan",
        }

    def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        instruction = (
            "Reply with a single JSON object and nothing else. It must satisfy this "
            f"JSON Schema:\n{json.dumps(schema, separators=(',', ':'))}"
        )
        messages = _messages(prompt, system=system, instruction=instruction)
        content = self._chat(
            model or self.config.text_model,
            messages,
            max_tokens=_budget(max_output_tokens),
        )
        return _first_json_object(content)

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        messages = _messages(prompt, system=system)
        return self._chat(
            model or self.config.text_model, messages, max_tokens=_budget(max_output_tokens)
        ).strip()

    def _chat(
        self, model: str, messages: list[dict[str, Any]], *, max_tokens: int
    ) -> str:
        if not self.config.configured:
            raise ProviderUnavailable(
                "Cloudflare Workers AI credentials are missing: set CLOUDFLARE_ACCOUNT_ID "
                "and CLOUDFLARE_API_TOKEN.",
                reason="credentials",
            )
        body: dict[str, Any] = {
            "messages": messages,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        endpoint = (
            f"{self.config.base_url.rstrip('/')}/accounts/{self.config.account_id}"
            f"/ai/run/{model}"
        )
        headers = {"Authorization": f"Bearer {self.config.api_token}"}

        client = self._client or httpx.Client(timeout=self.config.timeout)
        try:
            response = _post_with_one_retry(client, endpoint, headers, body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Cloudflare Workers AI request failed: {exc}") from exc
        finally:
            if self._client is None:
                client.close()

        _raise_for_status(response)
        payload = response.json()
        choices = ((payload.get("result") or {}).get("choices")) or []
        if not choices:
            raise ProviderError(f"Cloudflare returned no completion: {str(payload)[:200]}")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, list):  # some models answer with content parts
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        if not content:
            raise ProviderError("Cloudflare returned an empty completion")
        return str(content)


class CloudflareVisionProvider(VisionProvider):
    """Image inspection on Workers AI: the inspector, not the illustrator."""

    name = "cloudflare"

    def __init__(self, config: CloudflareImageConfig, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client

    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "model": self.config.vision_model,
            "metered": self.metered,
        }

    def inspect_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        prompt: str,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        if not self.config.configured:
            raise ProviderUnavailable(
                "Cloudflare Workers AI credentials are missing: set CLOUDFLARE_ACCOUNT_ID "
                "and CLOUDFLARE_API_TOKEN.",
                reason="credentials",
            )
        chosen = model or self.config.vision_model
        instruction = (
            "Reply with a single JSON object and nothing else. It must satisfy this "
            f"JSON Schema:\n{json.dumps(schema, separators=(',', ':'))}"
        )
        encoded = base64.b64encode(image).decode()
        parts = [
            {"type": "text", "text": f"{instruction}\n\n{prompt}"},
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type or 'image/png'};base64,{encoded}"},
            },
        ]
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": parts})

        body = {
            "messages": messages,
            "max_tokens": JSON_TOKEN_FLOOR,
            "response_format": {"type": "json_object"},
        }
        endpoint = (
            f"{self.config.base_url.rstrip('/')}/accounts/{self.config.account_id}"
            f"/ai/run/{chosen}"
        )
        headers = {"Authorization": f"Bearer {self.config.api_token}"}

        client = self._client or httpx.Client(timeout=self.config.timeout)
        try:
            response = _post_with_one_retry(client, endpoint, headers, body)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Cloudflare Workers AI request failed: {exc}") from exc
        finally:
            if self._client is None:
                client.close()

        _raise_for_status(response)
        payload = response.json()
        choices = ((payload.get("result") or {}).get("choices")) or []
        if not choices:
            raise ProviderError(f"Cloudflare returned no inspection: {str(payload)[:200]}")
        content = (choices[0].get("message") or {}).get("content") or ""
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part)
                for part in content
            )
        return _first_json_object(str(content))


def _budget(requested: int | None) -> int:
    """Token budget for a chat call: never below the floor, never above the ceiling."""
    return min(max(requested or 0, JSON_TOKEN_FLOOR), JSON_TOKEN_CEILING)


def _messages(
    prompt: str, *, system: str | None, instruction: str | None = None
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    text = f"{instruction}\n\n{prompt}" if instruction else prompt
    messages.append({"role": "user", "content": text})
    return messages


def _post_with_one_retry(
    client: httpx.Client, endpoint: str, headers: dict[str, str], body: dict[str, Any]
) -> httpx.Response:
    """POST once, and once more if the per-minute window is full.

    Workers AI meters requests per minute as well as Neurons per day. A paced retry
    rides out the minute window; a spent daily allowance still blocks, because the
    second 429 is reported rather than waited on.
    """
    response = client.post(endpoint, headers=headers, json=body)
    if response.status_code == 429:
        time.sleep(_retry_delay(response))
        response = client.post(endpoint, headers=headers, json=body)
    return response


def _quota_message(detail: str) -> str:
    """Name which 429 this is, because the two have different answers."""
    lowered = detail.lower()
    if any(marker in lowered for marker in _DAILY_ALLOCATION_MARKERS):
        return (
            "Cloudflare Workers AI daily free allocation is spent (10,000 Neurons on the "
            "Workers Free plan). It resets at 00:00 UTC. The studio will not move to a paid "
            f"plan on its own. Detail: {detail}"
        )
    return f"Cloudflare Workers AI rate limit reached; it clears within a minute. Detail: {detail}"


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    detail = _error_detail(response)
    if response.status_code in (401, 403):
        if any(marker in detail for marker in _AGREEMENT_MARKERS):
            raise ProviderUnavailable(
                "Cloudflare requires a licence agreement for this model before it can "
                "run. Accept it in the Cloudflare dashboard (Workers AI → Models), or "
                "choose a model without a gate. The studio will not accept a licence "
                f"on your behalf. Detail: {detail}",
                reason="agreement",
            )
        raise ProviderUnavailable(
            "Cloudflare rejected the credentials. Check CLOUDFLARE_API_TOKEN has "
            "Workers AI permission and CLOUDFLARE_ACCOUNT_ID is correct.",
            reason="credentials",
        )
    if response.status_code == 429:
        raise ProviderUnavailable(_quota_message(detail), reason="quota")
    raise ProviderError(
        f"Cloudflare Workers AI returned {response.status_code}: {detail}",
        retryable=response.status_code >= 500,
    )


def build_cloudflare_chat_provider(
    config: CloudflareImageConfig, client: httpx.Client | None = None
) -> TextProvider:
    return CloudflareChatProvider(config, client=client)


def build_cloudflare_vision_provider(
    config: CloudflareImageConfig, client: httpx.Client | None = None
) -> VisionProvider:
    return CloudflareVisionProvider(config, client=client)


def build_cloudflare_providers(config: CloudflareImageConfig) -> tuple:
    """Text, vision and image all on Workers AI; TTS left to whoever is selected."""
    from .offline import build_offline_providers

    offline = build_offline_providers()
    return (
        build_cloudflare_chat_provider(config),
        build_cloudflare_vision_provider(config),
        build_cloudflare_image_provider(config),
        offline[3],
    )
