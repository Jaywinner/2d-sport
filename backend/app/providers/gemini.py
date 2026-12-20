"""Gemini provider implementations.

Built against the public Gemini REST API:

* text and structured output: ``POST /v1beta/models/{model}:generateContent``
  with ``generationConfig.responseMimeType=application/json`` and
  ``generationConfig.responseSchema``
* vision: the same endpoint with inline image parts
* image generation: ``gemini-2.5-flash-image`` style models, requesting the
  ``IMAGE`` response modality
* speech: ``gemini-2.5-flash-preview-tts`` with ``responseModalities=["AUDIO"]``
  and a prebuilt voice; the response is raw PCM which is wrapped in a WAV
  container here so the rest of the media pipeline can read it.

Model identifiers are configuration, never hardcoded at call sites
(``GEMINI_TEXT_MODEL``, ``GEMINI_VISION_MODEL``, ``GEMINI_IMAGE_MODEL``,
``GEMINI_TTS_MODEL``). Google renames and retires models, so verify the names in
the current documentation before deploying.

These adapters are written from the published request and response shapes. They
are **not** verified against a live key in this repository, because no key was
available; the offline provider is what the automated tests exercise.
"""

from __future__ import annotations

import base64
import io
import json
import random
import time
import wave
from typing import Any

import httpx

from ..settings import GeminiConfig
from .base import (
    GeneratedAudio,
    GeneratedImage,
    ImageProvider,
    ProviderError,
    ProviderUnavailable,
    TextProvider,
    TTSProvider,
    VisionProvider,
)

# Gemini's responseSchema accepts an OpenAPI-subset of JSON Schema and rejects the
# whole request for anything it does not like: an unknown keyword ("Unknown name
# 'exclusiveMinimum'") or a schema it judges too expensive to constrain ("too many
# states for serving", which numeric bounds, array length limits and long enums all
# provoke). So the schema is filtered against a whitelist of structural keywords and
# only the cheapest value constraints survive.
#
# Filtering only loosens what the provider enforces; the pipeline still validates
# every reply against the full pydantic model afterwards.
_SCHEMA_KEYWORDS = {
    "type",
    "format",
    "description",
    "nullable",
    "enum",
    "items",
    "properties",
    "required",
    "propertyOrdering",
}
# A handful of short literals costs the model almost nothing; it is the combination
# of long enums, numeric bounds and array limits that trips "too many states". The
# script's nine section kinds must survive, or the model invents its own labels.
_MAX_ENUM_VALUES = 24
_MAX_ENUM_LENGTH = 40
_MAX_DESCRIPTION = 160


# Seconds to wait before retrying a call the provider did not refuse. A 503 from
# Gemini is a demand spike that often clears inside a minute, so the schedule is
# front-loaded and then patient rather than a tight loop.
_BACKOFF = (3.0, 10.0, 25.0, 45.0)


def _keep_enum(values: Any) -> bool:
    if not isinstance(values, list) or not values:
        return False
    return len(values) <= _MAX_ENUM_VALUES and all(
        isinstance(value, str) and len(value) <= _MAX_ENUM_LENGTH for value in values
    )


def sanitize_schema(value: Any) -> Any:
    """Reduce a JSON Schema to what Gemini will accept.

    ``properties`` is a map of arbitrary field names, so its keys are kept as they
    are: a field called ``oneOf`` is data, not a keyword.
    """
    if not isinstance(value, dict):
        if isinstance(value, list):
            return [sanitize_schema(item) for item in value]
        return value

    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        if key == "properties" and isinstance(item, dict):
            cleaned[key] = {name: sanitize_schema(schema) for name, schema in item.items()}
        elif key == "enum":
            if _keep_enum(item):
                cleaned[key] = item
        elif key == "description" and isinstance(item, str):
            cleaned[key] = item[:_MAX_DESCRIPTION]
        elif key in _SCHEMA_KEYWORDS:
            cleaned[key] = sanitize_schema(item)
    return cleaned


def _looks_like_credential_error(detail: str) -> bool:
    lowered = detail.lower()
    return any(
        marker in lowered
        for marker in (
            "api key not valid",
            "api_key_invalid",
            "api key expired",
            "invalid authentication",
            "unauthenticated",
        )
    )


class GeminiClient:
    def __init__(self, config: GeminiConfig) -> None:
        self.config = config
        # Thinking controls are not uniform across the Gemini 3 family: one model
        # accepts MINIMAL, the next answers 400 for it. Remember the refusal instead
        # of paying a failed request per stage.
        self._no_thinking: set[str] = set()

    def endpoint(self, model: str, method: str = "generateContent") -> str:
        version = (
            self.config.api_version
            if self.config.api_version.startswith("v")
            else f"v{self.config.api_version}"
        )
        return f"{self.config.base_url.rstrip('/')}/{version}/models/{model}:{method}"

    def _headers(self) -> dict[str, str]:
        if not self.config.api_key:
            raise ProviderUnavailable(
                "GEMINI_API_KEY is not set. Configure it in the deployment environment.",
                reason="missing_credentials",
            )
        return {
            "x-goog-api-key": self.config.api_key,
            "Content-Type": "application/json",
        }

    def generate_content(
        self, model: str, body: dict[str, Any], *, read_timeout: float | None = None
    ) -> dict[str, Any]:
        """POST once, retrying transport failures that are worth retrying.

        Long generations (a full research brief, a 16k-token storyboard) can exceed
        a single read timeout on a busy free-tier key, and a timeout says nothing
        about whether the request was valid, so it is retried rather than failed.
        """
        response = None
        for attempt in range(self.config.transport_attempts):
            # A hung connect should fail in seconds, not sit on the read budget.
            timeout = httpx.Timeout(
                connect=min(15.0, float(self.config.request_timeout)),
                read=float(read_timeout or self.config.request_timeout),
                write=60.0,
                pool=15.0,
            )
            try:
                with httpx.Client(timeout=timeout) as client:
                    response = client.post(
                        self.endpoint(model),
                        headers=self._headers(),
                        json=self._request_body(model, body),
                    )
                # "This model is currently experiencing high demand" is a spike, not a
                # bad request, and it can last minutes: wait it out here rather than
                # requeueing the whole job, which would replay every earlier stage.
                if response.status_code >= 500 and attempt + 1 < self.config.transport_attempts:
                    time.sleep(_BACKOFF[attempt % len(_BACKOFF)] + random.uniform(0, 2))
                    continue
                break
            except (httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                if attempt + 1 >= self.config.transport_attempts:
                    raise ProviderError(f"Gemini request failed: {exc}") from exc
                time.sleep(_BACKOFF[attempt % len(_BACKOFF)])
            except httpx.HTTPError as exc:
                raise ProviderError(f"Gemini request failed: {exc}") from exc
        assert response is not None

        if response.status_code == 200:
            try:
                payload = response.json()
            except json.JSONDecodeError as exc:
                raise ProviderError("Gemini returned a non-JSON response") from exc
            self._raise_for_block(payload)
            return payload

        detail = _error_message(response)
        if response.status_code == 400 and "thinking level" in detail.lower():
            self._no_thinking.add(model)
            with httpx.Client(
                timeout=httpx.Timeout(
                    connect=min(15.0, float(self.config.request_timeout)),
                    read=float(read_timeout or self.config.request_timeout),
                    write=60.0,
                    pool=15.0,
                )
            ) as client:
                response = client.post(
                    self.endpoint(model),
                    headers=self._headers(),
                    json=self._request_body(model, body),
                )
            if response.status_code == 200:
                payload = response.json()
                self._raise_for_block(payload)
                return payload
            detail = _error_message(response)
        if response.status_code in {401, 403} or (
            response.status_code == 400 and _looks_like_credential_error(detail)
        ):
            # Google answers a bad key with 400 and "API key not valid", not 401.
            # Retrying cannot help and the operator has to act, so this is reported
            # as unavailable rather than as a retryable failure.
            raise ProviderUnavailable(
                "Gemini rejected the API key: "
                f"{detail} — open Storage & system → AI providers & credentials "
                "to paste a valid key.",
                reason="auth",
            )
        if response.status_code == 404:
            raise ProviderUnavailable(
                f"Gemini model not available ({model}): {detail}", reason="model"
            )
        if response.status_code == 429:
            raise ProviderUnavailable(f"Gemini free-tier quota exhausted: {detail}", reason="quota")
        if response.status_code == 400 and "quota" in detail.lower():
            raise ProviderUnavailable(f"Gemini quota problem: {detail}", reason="quota")
        if response.status_code >= 500:
            raise ProviderError(f"Gemini server error {response.status_code}: {detail}")
        raise ProviderError(
            f"Gemini request rejected ({response.status_code}): {detail}", retryable=False
        )

    def _request_body(self, model: str, body: dict[str, Any]) -> dict[str, Any]:
        if model not in self._no_thinking:
            return body
        generation = dict(body.get("generationConfig") or {})
        generation.pop("thinkingConfig", None)
        return {**body, "generationConfig": generation}

    @staticmethod
    def _raise_for_block(payload: dict[str, Any]) -> None:
        feedback = payload.get("promptFeedback") or {}
        if isinstance(feedback, dict) and feedback.get("blockReason"):
            raise ProviderError(
                f"Gemini blocked the prompt: {feedback.get('blockReason')}", retryable=False
            )
        candidates = payload.get("candidates") or []
        if not candidates:
            raise ProviderError("Gemini returned no candidates", retryable=True)
        reason = candidates[0].get("finishReason")
        if reason in {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}:
            raise ProviderError(f"Gemini refused the content ({reason})", retryable=False)


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except Exception:
        return response.text[:500]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error)
    return str(body)[:500]


def _parts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = payload.get("candidates") or []
    if not candidates:
        return []
    content = candidates[0].get("content") or {}
    parts = content.get("parts")
    return [part for part in parts if isinstance(part, dict)] if isinstance(parts, list) else []


def extract_text(payload: dict[str, Any]) -> str:
    return "".join(part.get("text", "") for part in _parts(payload) if part.get("text")).strip()


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
    return cleaned.strip()


def _thinking_config(config: GeminiConfig, model: str) -> dict[str, Any]:
    """Ask for minimal reasoning on the models that reason before answering.

    Gemini 3 and later spend output tokens on thinking by default, which silently
    eats a small ``maxOutputTokens`` and returns empty text. Older 2.5 models use
    ``thinkingBudget``; newer ones use ``thinkingLevel``. Sending the wrong key is
    a 400, so the two are chosen by model family and can be overridden.
    """
    level = (config.thinking_level or "").strip().lower()
    family = model.split("/")[-1]
    if family.startswith(("gemini-3", "gemini-4")):
        return {"thinkingLevel": level} if level and level != "default" else {}
    if family.startswith("gemini-2.5"):
        return {"thinkingBudget": config.thinking_budget}
    return {}


def _parse_json(payload: dict[str, Any]) -> dict[str, Any]:
    text = extract_text(payload)
    candidates = payload.get("candidates") or []
    finish = candidates[0].get("finishReason") if candidates else None
    if finish == "MAX_TOKENS":
        # A truncated JSON object is unusable even when it starts with "{", so this
        # is reported as a budget problem: the caller retries with more room.
        raise ProviderError(
            "Gemini exhausted its output budget before finishing "
            "(thinking tokens count towards maxOutputTokens); raise the budget "
            "or lower GEMINI_THINKING_LEVEL",
            retryable=True,
        )
    if not text:
        raise ProviderError("Gemini returned an empty reply", retryable=True)
    return _parse_json_text(text)


def _parse_json_text(text: str) -> dict[str, Any]:
    cleaned = _strip_code_fence(text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            preview = cleaned[:160].replace("\n", " ")
            raise ProviderError(
                f"Gemini did not return JSON for a structured request: {preview!r}",
                retryable=False,
            )
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Gemini returned invalid JSON: {exc}", retryable=False) from exc
    if not isinstance(parsed, dict):
        raise ProviderError("Gemini returned JSON that is not an object", retryable=False)
    return parsed


def _pcm_to_wav(pcm: bytes, *, rate: int, channels: int = 1, sample_width: int = 2) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(sample_width)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def _pcm_rate(mime_type: str) -> int:
    for token in mime_type.split(";"):
        token = token.strip()
        if token.startswith("rate="):
            try:
                return int(token.split("=", 1)[1])
            except ValueError:
                break
    return 24000


class GeminiTextProvider(TextProvider):
    name = "gemini"

    def __init__(self, client: GeminiClient) -> None:
        self.client = client

    def _body(
        self,
        prompt: str,
        *,
        system: str | None,
        schema: dict[str, Any] | None,
        max_output_tokens: int | None,
        model: str,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        generation: dict[str, Any] = {}
        if schema:
            generation["responseMimeType"] = "application/json"
            generation["responseSchema"] = sanitize_schema(schema)
        if max_output_tokens:
            generation["maxOutputTokens"] = max_output_tokens
        thinking = _thinking_config(self.client.config, model)
        if thinking:
            generation["thinkingConfig"] = thinking
        if generation:
            body["generationConfig"] = generation
        return body

    def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        chosen = model or self.client.config.text_model
        body = self._body(
            prompt,
            system=system,
            schema=schema,
            max_output_tokens=max_output_tokens,
            model=chosen,
        )
        return self._generate(chosen, body, parser=_parse_json)

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        chosen = model or self.client.config.text_model
        body = self._body(
            prompt,
            system=system,
            schema=None,
            max_output_tokens=max_output_tokens,
            model=chosen,
        )
        return self._generate(chosen, body, parser=extract_text)


    def _generate(self, model: str, body: dict[str, Any], *, parser):
        """Send, and give a truncated reply more room instead of failing.

        Gemini 3 spends output tokens on reasoning before it answers. A budget that
        looked generous for the answer alone can therefore produce an empty
        candidate, which is a budget problem rather than a bad prompt, so the
        request is repeated with a larger budget before the pipeline sees an error.
        """
        generation = body.setdefault("generationConfig", {})
        budget = int(generation.get("maxOutputTokens") or 0)
        # Each attempt is a full provider call, so this is deliberately short: a
        # second empty reply with a 4x budget is already generous.
        for step in range(2):
            payload = self.client.generate_content(model, body)
            try:
                result = parser(payload)
                # Plain text has no schema to fail on, so an empty answer is caught
                # here rather than being returned as a blank script.
                if isinstance(result, str) and not result.strip():
                    raise ProviderError("Gemini returned an empty reply", retryable=True)
                return result
            except ProviderError as exc:
                truncated = "output budget" in str(exc) or "empty reply" in str(exc)
                if not truncated or step == 1:
                    raise
                # Capped: asking for more than the model allows is a 400, and 32k is
                # enough for the largest schema the pipeline sends.
                budget = min(budget * 4 if budget else 8192, 32768)
                generation["maxOutputTokens"] = budget
                generation["thinkingConfig"] = {"thinkingLevel": "minimal"}


class GeminiVisionProvider(VisionProvider):
    name = "gemini"

    def __init__(self, client: GeminiClient) -> None:
        self.client = client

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
        body: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "inlineData": {
                                "mimeType": mime_type,
                                "data": base64.b64encode(image).decode("ascii"),
                            }
                        },
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": sanitize_schema(schema),
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        payload = self.client.generate_content(model or self.client.config.vision_model, body)
        return _parse_json(payload)


class GeminiImageProvider(ImageProvider):
    name = "gemini"

    def __init__(self, client: GeminiClient) -> None:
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
        instruction = f"{prompt}\n\nFrame the illustration as a {aspect_ratio} composition."
        if negative_prompt:
            instruction += f"\nDo not include: {negative_prompt}."
        parts: list[dict[str, Any]] = [{"text": instruction}]
        for data, mime in reference_images or []:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime,
                        "data": base64.b64encode(data).decode("ascii"),
                    }
                }
            )
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        chosen_model = model or self.client.config.image_model
        payload = self.client.generate_content(chosen_model, body)
        for part in _parts(payload):
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                return GeneratedImage(
                    data=base64.b64decode(inline["data"]),
                    mime_type=mime,
                    model=chosen_model,
                    provider=self.name,
                    metadata={"aspect_ratio": aspect_ratio},
                )
        raise ProviderError("Gemini returned no image content for the request", retryable=True)


class GeminiTTSProvider(TTSProvider):
    name = "gemini"

    def __init__(self, client: GeminiClient) -> None:
        self.client = client

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        style: str | None = None,
        speed: float = 1.0,
        model: str | None = None,
    ) -> GeneratedAudio:
        # Gemini TTS takes delivery direction as natural language in the prompt,
        # so style and pace hints are expressed as a director's note.
        direction = style or "Read as a warm, clear football documentary narrator."
        if abs(speed - 1.0) > 0.05:
            direction += f" Speak at roughly {speed:.2f}x a normal pace."
        chosen_voice = voice or self.client.config.tts_voice
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": f"{direction}\n\nScript:\n{text}"}],
                }
            ],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": chosen_voice}}
                },
            },
        }
        chosen_model = model or self.client.config.tts_model
        payload = self.client.generate_content(
            chosen_model, body, read_timeout=min(180.0, float(self.client.config.request_timeout))
        )
        for part in _parts(payload):
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "audio/L16"
                raw = base64.b64decode(inline["data"])
                if "wav" in mime.lower():
                    return GeneratedAudio(
                        data=raw,
                        mime_type="audio/wav",
                        model=chosen_model,
                        provider=self.name,
                        voice=chosen_voice,
                    )
                rate = _pcm_rate(mime)
                return GeneratedAudio(
                    data=_pcm_to_wav(raw, rate=rate),
                    mime_type="audio/wav",
                    model=chosen_model,
                    provider=self.name,
                    voice=chosen_voice,
                    sample_rate=rate,
                    metadata={"source_mime_type": mime},
                )
        raise ProviderError("Gemini TTS returned no audio content", retryable=True)


def build_gemini_providers(
    config: GeminiConfig,
) -> tuple[GeminiTextProvider, GeminiVisionProvider, GeminiImageProvider, GeminiTTSProvider]:
    client = GeminiClient(config)
    return (
        GeminiTextProvider(client),
        GeminiVisionProvider(client),
        GeminiImageProvider(client),
        GeminiTTSProvider(client),
    )
