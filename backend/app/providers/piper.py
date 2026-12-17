"""Local neural narration with Piper.

Gemini TTS gives the best delivery but its free tier allows ten requests a day,
which one episode can use up in a single retry. Piper runs a small VITS model on
the CPU instead: no key, no quota, no network, and a narration voice that sounds
like a person rather than a synthesiser. It is slower to start (the model is
loaded once per worker) and slightly less expressive than Gemini, but it cannot
run out.

The voice model is a file, not a dependency: point ``PIPER_VOICE_MODEL`` at a
``.onnx`` model (the matching ``.onnx.json`` must sit beside it) or let the
default under ``var/voices`` be used. When the model is missing the factory
leaves narration on the offline espeak provider and says so in the dashboard
rather than pretending.
"""

from __future__ import annotations

import io
import logging
import threading
import wave
from pathlib import Path

from ..settings import PiperConfig
from .base import GeneratedAudio, ProviderError, ProviderUnavailable, TTSProvider

logger = logging.getLogger(__name__)

_voice_cache: dict[str, object] = {}
_voice_lock = threading.Lock()


def _load_voice(model_path: Path):
    key = str(model_path)
    with _voice_lock:
        cached = _voice_cache.get(key)
        if cached is not None:
            return cached
        try:
            from piper import PiperVoice
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise ProviderUnavailable(
                "piper-tts is not installed, so local neural narration is unavailable. "
                "Install it with `uv pip install piper-tts` or set TTS_PROVIDER=gemini.",
                reason="missing_dependency",
            ) from exc
        if not model_path.exists():
            raise ProviderUnavailable(
                f"Piper voice model not found at {model_path}. Download a voice from "
                "rhasspy/piper-voices on Hugging Face and point PIPER_VOICE_MODEL at it.",
                reason="missing_model",
            )
        logger.info("Loading Piper voice %s", model_path.name)
        voice = PiperVoice.load(str(model_path))
        _voice_cache[key] = voice
        return voice


class PiperTTSProvider(TTSProvider):
    name = "piper"
    metered = False

    def __init__(self, config: PiperConfig) -> None:
        self.config = config

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        style: str | None = None,
        speed: float = 1.0,
        model: str | None = None,
    ) -> GeneratedAudio:
        if not text.strip():
            raise ProviderError("Cannot narrate empty text", retryable=False)
        voice_model = _load_voice(self.config.model_path)
        # length_scale is Piper's speed control: above 1 is slower. Documentaries
        # read a little under conversational pace, so the default is nudged down.
        length_scale = 1.0 / max(0.5, min(2.0, speed))
        try:
            from piper.config import SynthesisConfig

            syn_config = SynthesisConfig(length_scale=length_scale, sentence_silence=0.06)
        except ImportError:  # older piper builds
            syn_config = None
        buffer = io.BytesIO()
        try:
            with wave.open(buffer, "wb") as wav_file:
                if syn_config is not None:
                    voice_model.synthesize_wav(text, wav_file, syn_config=syn_config)
                else:
                    voice_model.synthesize_wav(text, wav_file)
        except Exception as exc:  # pragma: no cover - engine failure
            raise ProviderError(f"Piper synthesis failed: {exc}") from exc

        data = buffer.getvalue()
        if len(data) < 1000:
            raise ProviderError("Piper produced an unusably small audio file", retryable=True)
        return GeneratedAudio(
            data=data,
            mime_type="audio/wav",
            model=model or self.config.voice,
            provider=self.name,
            voice=voice or self.config.voice,
            sample_rate=self.config.sample_rate,
            metadata={"speed": speed, "length_scale": length_scale, "style": style},
        )


def build_piper_tts(config: PiperConfig) -> PiperTTSProvider:
    return PiperTTSProvider(config)
