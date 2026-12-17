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
    # False for providers that cost nothing to call (local models, rule-based
    # inspectors): the daily budget guard must not spend a paid slot on them.
    metered: bool = True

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
    metered: bool = True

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
    metered: bool = True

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
    metered: bool = True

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
        """True when the episode's words, artwork or voice are simulated.

        Vision is excluded on purpose: the rule-based inspector judges real
        generated artwork, and flagging an episode as a dry run because its
        *inspector* is heuristic would tell the operator the pictures are fake when
        they are not. The inspector is reported separately as ``vision_is_rule_based``.
        """
        return any(
            provider.name.startswith("offline")
            for provider in (self.text, self.image, self.tts)
        )

    @property
    def has_rule_based_vision(self) -> bool:
        """True when inspection is heuristic rather than a vision model."""
        return self.vision.name.startswith("offline")

    def describe(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "text": self.text.name,
            "vision": self.vision.name,
            "image": self.image.name,
            "tts": self.tts.name,
            "simulated": self.is_simulated,
        }
