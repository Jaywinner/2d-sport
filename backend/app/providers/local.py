"""Local text generation with llama.cpp.

Research, script and storyboard are the three calls that a keyed free tier spends
itself on, and every vendor meters them per day. A 3B model quantised to 4 bits
runs on four CPU cores at roughly a dozen tokens a second, which is enough for this
pipeline: the long calls are minutes, not hours, and the episode never waits for a
quota window to reopen.

Trade-off, stated plainly because it matters for story quality: a 3B model writes
flatter prose and follows long JSON schemas less reliably than Gemini does. The
pipeline validates every structure it receives, so a bad reply is caught rather
than rendered, and the dashboard names the model that produced the script. Use this
when free quota is gone or the machine must work offline; prefer Gemini for a
publishable script.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any

from ..settings import LocalLLMConfig
from .base import ProviderError, ProviderUnavailable, TextProvider

logger = logging.getLogger(__name__)

_models: dict[tuple[str, int, int], Any] = {}
_lock = threading.Lock()


def _load(config: LocalLLMConfig):
    key = (str(config.model_path), config.n_ctx, config.n_threads)
    with _lock:
        model = _models.get(key)
        if model is not None:
            return model
        try:
            from llama_cpp import Llama
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise ProviderUnavailable(
                "llama-cpp-python is not installed, so local text generation is unavailable. "
                "Install it with `uv pip install llama-cpp-python`.",
                reason="missing_dependency",
            ) from exc
        if not config.model_path.exists():
            raise ProviderUnavailable(
                f"Local model not found at {config.model_path}. Download a GGUF model "
                "(for example Qwen2.5-3B-Instruct Q4_K_M) and point LOCAL_LLM_MODEL at it.",
                reason="missing_model",
            )
        logger.info("Loading local model %s", config.model_path.name)
        model = Llama(
            model_path=str(config.model_path),
            n_ctx=config.n_ctx,
            n_threads=config.n_threads,
            verbose=False,
        )
        _models[key] = model
        return model


class LocalTextProvider(TextProvider):
    name = "local-llama"
    metered = False

    def __init__(self, config: LocalLLMConfig) -> None:
        self.config = config

    def _chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool,
        max_output_tokens: int | None,
    ) -> str:
        model = _load(self.config)
        # The pipeline asks for Gemini-scale budgets (16k-24k tokens). On a CPU-bound
        # 3B model that is a twenty-minute generation, so this provider caps at what
        # it can actually deliver and lets the model's own end token finish sooner.
        limit = min(max_output_tokens or self.config.max_tokens, self.config.max_tokens)
        kwargs: dict[str, Any] = {
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": limit,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            reply = model.create_chat_completion(**kwargs)
        except Exception as exc:  # pragma: no cover - engine failure
            raise ProviderError(f"Local model failed: {exc}") from exc
        content = (reply["choices"][0]["message"].get("content") or "").strip()
        if not content:
            raise ProviderError("Local model returned an empty reply", retryable=True)
        return content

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
            "Reply with a single JSON object and nothing else. It must satisfy this JSON "
            f"Schema:\n{json.dumps(schema, separators=(',', ':'))}"
        )
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": f"{prompt}\n\n{instruction}"})

        last_error = ""
        for attempt in range(2):
            text = self._chat(messages, json_mode=True, max_output_tokens=max_output_tokens)
            try:
                return _parse(text)
            except ProviderError as exc:
                last_error = str(exc)
                logger.warning("Local model JSON unusable (%s); asking again", exc)
                if attempt == 0:
                    messages.append({"role": "assistant", "content": text[:2000]})
                    messages.append(
                        {
                            "role": "user",
                            "content": "That was not valid JSON. Reply again with only the JSON object.",
                        }
                    )
        raise ProviderError(f"Local model did not produce usable JSON: {last_error}")

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._chat(messages, json_mode=False, max_output_tokens=max_output_tokens)


def _parse(text: str) -> dict[str, Any]:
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
            raise ProviderError(f"invalid JSON: {exc}") from exc
    raise ProviderError("no JSON object in reply")


def build_local_text_provider(config: LocalLLMConfig) -> LocalTextProvider:
    return LocalTextProvider(config)
