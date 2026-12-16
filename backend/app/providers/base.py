"""Provider interfaces.

Four capabilities are needed: text/JSON reasoning, image generation, vision
inspection and text-to-speech. Each is a small interface so a provider can be
replaced (Gemini today, another vendor later) without touching the pipeline.

Providers raise ``ProviderUnavailable`` for quota/auth/model problems. The worker
treats that as a blocking condition: it pauses the job and reports the problem
instead of silently falling back to a paid service.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any


class ProviderError(RuntimeError):
    """Transient provider failure (retryable)."""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class ProviderUnavailable(ProviderError):
    """Quota exhausted, missing credentials or missing model: not retryable."""

    def __init__(self, message: str, *, reason: str = "unavailable") -> None:
        super().__init__(message, retryable=False)
        self.reason = reason


@dataclass
class GeneratedImage:
    data: bytes
    mime_type: str
    model: str
    provider: str
    width: int | None = None
    height: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class GeneratedAudio:
    data: bytes
    mime_type: str
    model: str
    provider: str
    voice: str
    sample_rate: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class TextProvider(abc.ABC):
    name: str = "abstract-text"

    @abc.abstractmethod
    def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Return a JSON object conforming to ``schema`` (JSON Schema)."""

    @abc.abstractmethod
    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str: ...


class VisionProvider(abc.ABC):
    name: str = "abstract-vision"

    @abc.abstractmethod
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
        """Score/describe an image and return a JSON object conforming to ``schema``."""


class ImageProvider(abc.ABC):
    name: str = "abstract-image"

    @abc.abstractmethod
    def generate(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
        reference_images: list[tuple[bytes, str]] | None = None,
        negative_prompt: str | None = None,
        model: str | None = None,
        scene_meta: dict[str, Any] | None = None,
    ) -> GeneratedImage: ...


class TTSProvider(abc.ABC):
    name: str = "abstract-tts"

    @abc.abstractmethod
    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        style: str | None = None,
        speed: float = 1.0,
        model: str | None = None,
    ) -> GeneratedAudio: ...


@dataclass
class ProviderBundle:
    mode: str
    text: TextProvider
    vision: VisionProvider
    image: ImageProvider
    tts: TTSProvider

    @property
    def is_simulated(self) -> bool:
        """True when any capability is served by an offline provider.

        Capabilities can be mixed (Gemini narration with Cloudflare images, or a
        single offline capability), so the flag follows the providers themselves
        rather than the mode string.
        """
        return any(
            provider.name.startswith("offline")
            for provider in (self.text, self.vision, self.image, self.tts)
        )

    def describe(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "text": self.text.name,
            "vision": self.vision.name,
            "image": self.image.name,
            "tts": self.tts.name,
            "simulated": self.is_simulated,
        }
