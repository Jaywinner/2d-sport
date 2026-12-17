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
import logging
import time
from typing import Any

import httpx

from ..settings import CloudflareImageConfig
from .base import GeneratedImage, ImageProvider, ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)

PROMPT_LIMIT = 2048

# Workers AI validates each model against its own JSON schema and rejects unknown
# properties outright ("Additional or unevaluated properties '/seed' ... not
# allowed"). The schemas are not uniform and they change, so this table is a
# starting point rather than the truth: `_negotiate_params` drops whatever the
# model complains about and remembers the answer for the rest of the process.
_SIZED_MODELS = ("stable-diffusion", "sdxl", "dreamshaper", "lightning")
_MULTIPART_MODELS = ("flux-2",)

# Parameters a model family is documented to accept, beyond `prompt`.
_FAMILY_PARAMS: dict[str, set[str]] = {
    "flux-1": {"steps"},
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
                raise ProviderUnavailable(
                    "Cloudflare Workers AI rate limit or daily Neuron allowance reached.",
                    reason="quota",
                )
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
        width, height = _size_for(aspect_ratio)
        sent: set[str] = set()

        for _ in range(3):
            fields: dict[str, Any] = {}
            if "steps" in allowed:
                fields["steps"] = self.config.steps
            if "num_steps" in allowed:
                fields["num_steps"] = self.config.steps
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


def _size_for(aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio == "9:16":
        return 576, 1024
    if aspect_ratio == "1:1":
        return 1024, 1024
    return 1024, 576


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
