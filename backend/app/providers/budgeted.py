"""Metering and reply cache in front of the real providers.

Two costs dominate a free-tier episode: regenerating what a previous run already
produced, and asking again after a refusal. Both are avoidable.

Every metered call passes through here. A reply that matches an earlier request
(identical prompt, schema and model) is served from ``ai_cache`` without touching
the vendor, so a re-run of a finished episode costs nothing and a retry after a
crash resumes where it stopped. Calls that do reach the vendor are counted against
the day's budget first, so the studio stops itself rather than discovering the cap
from a 429 halfway through an episode.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import sqlite3
from typing import Any

from .. import assets
from ..quota import Ledger
from ..security import iso
from .base import (
    GeneratedAudio,
    GeneratedImage,
    ImageProvider,
    ProviderBundle,
    TextProvider,
    TTSProvider,
    VisionProvider,
)


def _digest(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


class _Cache:
    """Replies by request digest. Media lives in object storage, never in SQLite."""

    def __init__(self, conn: sqlite3.Connection, episode_id: str) -> None:
        self.conn = conn
        self.episode_id = episode_id

    def get(self, key: str) -> str | None:
        row = self.conn.execute("SELECT payload FROM ai_cache WHERE key=?", (key,)).fetchone()
        return row["payload"] if row is not None else None

    def put(self, key: str, *, kind: str, provider: str, model: str, payload: str) -> None:
        self.conn.execute(
            "INSERT INTO ai_cache(key, kind, provider, model, payload, created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(key) DO NOTHING",
            (key, kind, provider, model, payload, iso()),
        )
        self.conn.commit()

    def get_media(self, key: str) -> tuple[bytes, dict[str, Any]] | None:
        payload = self.get(key)
        if payload is None:
            return None
        record = json.loads(payload)
        storage_key = record.pop("storage_key", None)
        if not storage_key or not assets.exists(storage_key):
            return None
        return assets.read_bytes(storage_key), record

    def put_media(
        self,
        key: str,
        *,
        kind: str,
        provider: str,
        model: str,
        data: bytes,
        content_type: str,
        metadata: dict[str, Any],
    ) -> None:
        # Cache objects sit under the episode, so the retention sweep that removes
        # an episode's media removes its cached replies too.
        suffix = mimetypes.guess_extension(content_type or "") or ".bin"
        storage_key = assets.save_bytes(
            self.conn,
            self.episode_id,
            "cache",
            f"{key[:24]}{suffix}",
            data,
            content_type=content_type,
        )
        self.put(
            key,
            kind=kind,
            provider=provider,
            model=model,
            payload=json.dumps({**metadata, "storage_key": storage_key}, default=str),
        )


class _Metered:
    """Shared plumbing: delegate anything unmetered, meter what costs money."""

    kind = "text"

    def __init__(self, inner: Any, ledger: Ledger, cache: _Cache) -> None:
        self._inner = inner
        self._ledger = ledger
        self._cache = cache
        self.name = getattr(inner, "name", "unknown")

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)

    @property
    def metered(self) -> bool:
        return bool(getattr(self._inner, "metered", True))

    def _model(self, explicit: str | None) -> str:
        return explicit or getattr(getattr(self._inner, "config", None), "model", "") or ""

    def _serve(self, key: str, call):
        cached = self._cache.get(key)
        if cached is not None:
            return json.loads(cached)
        if self.metered:
            self._ledger.check(self.kind)
        value = call()
        if self.metered:
            self._ledger.record(self.kind, provider=self.name, model=self._model(None))
        self._cache.put(key, kind=self.kind, provider=self.name, model=self._model(None),
                        payload=json.dumps(value, default=str))
        return value


class BudgetedText(_Metered, TextProvider):
    kind = "text"

    def generate_json(self, prompt: str, *, schema: dict[str, Any], system: str | None = None,
                      model: str | None = None, max_output_tokens: int | None = None) -> dict[str, Any]:
        key = _digest({"kind": "text.json", "provider": self.name, "model": model,
                       "system": system, "prompt": prompt, "schema": schema})
        return self._serve(key, lambda: self._inner.generate_json(
            prompt, schema=schema, system=system, model=model, max_output_tokens=max_output_tokens))

    def generate_text(self, prompt: str, *, system: str | None = None, model: str | None = None,
                      max_output_tokens: int | None = None) -> str:
        key = _digest({"kind": "text.text", "provider": self.name, "model": model,
                       "system": system, "prompt": prompt})
        return self._serve(key, lambda: self._inner.generate_text(
            prompt, system=system, model=model, max_output_tokens=max_output_tokens))


class BudgetedVision(_Metered, VisionProvider):
    kind = "vision"

    def inspect_image(self, image: bytes, *, mime_type: str, prompt: str,
                      schema: dict[str, Any], system: str | None = None,
                      model: str | None = None) -> dict[str, Any]:
        # The digest covers the pixels, so the same artwork is never inspected twice.
        key = _digest({"kind": "vision.image", "provider": self.name, "model": model,
                       "system": system, "prompt": prompt, "schema": schema,
                       "image": hashlib.sha256(image).hexdigest()})
        return self._serve(key, lambda: self._inner.inspect_image(
            image, mime_type=mime_type, prompt=prompt, schema=schema, system=system, model=model))


class BudgetedImage(_Metered, ImageProvider):
    kind = "image"

    def generate(self, prompt: str, *, aspect_ratio: str = "16:9",
                 reference_images: list[tuple[bytes, str]] | None = None,
                 negative_prompt: str | None = None, model: str | None = None,
                 scene_meta: dict[str, Any] | None = None) -> GeneratedImage:
        # Images are cached as bytes in the payload rather than re-encoded; a retry
        # of the same prompt and seed returns the identical illustration.
        key = _digest({"kind": "image", "provider": self.name, "model": model,
                       "prompt": prompt, "aspect_ratio": aspect_ratio,
                       "negative": negative_prompt, "scene": scene_meta or {},
                       "refs": [hashlib.sha256(blob).hexdigest() for blob, _ in reference_images or []]})
        cached = self._cache.get_media(key)
        if cached is not None:
            data, stored = cached
            return GeneratedImage(
                data=data,
                mime_type=stored["mime_type"],
                model=stored["model"],
                provider=stored["provider"],
                width=stored.get("width"),
                height=stored.get("height"),
                metadata=stored.get("metadata") or {},
            )
        if self.metered:
            self._ledger.check(self.kind)
        image = self._inner.generate(
            prompt, aspect_ratio=aspect_ratio, reference_images=reference_images,
            negative_prompt=negative_prompt, model=model, scene_meta=scene_meta)
        if self.metered:
            self._ledger.record(self.kind, provider=self.name, model=image.model)
        self._cache.put_media(
            key,
            kind=self.kind,
            provider=self.name,
            model=image.model,
            data=image.data,
            content_type=image.mime_type,
            metadata={
                "mime_type": image.mime_type, "model": image.model,
                "provider": image.provider, "width": image.width, "height": image.height,
                "metadata": image.metadata,
            },
        )
        return image


class BudgetedTTS(_Metered, TTSProvider):
    kind = "tts"

    def synthesize(self, text: str, *, voice: str | None = None, style: str | None = None,
                   speed: float = 1.0, model: str | None = None) -> GeneratedAudio:
        key = _digest({"kind": "tts", "provider": self.name, "model": model, "voice": voice,
                       "style": style, "speed": speed, "text": text})
        cached = self._cache.get_media(key)
        if cached is not None:
            data, stored = cached
            return GeneratedAudio(
                data=data,
                mime_type=stored["mime_type"],
                model=stored["model"],
                provider=stored["provider"],
                voice=stored["voice"],
                sample_rate=stored.get("sample_rate"),
                metadata=stored.get("metadata") or {},
            )
        if self.metered:
            self._ledger.check(self.kind)
        audio = self._inner.synthesize(text, voice=voice, style=style, speed=speed, model=model)
        if self.metered:
            self._ledger.record(self.kind, provider=self.name, model=audio.model)
        self._cache.put_media(
            key,
            kind=self.kind,
            provider=self.name,
            model=audio.model,
            data=audio.data,
            content_type=audio.mime_type,
            metadata={
                "mime_type": audio.mime_type, "model": audio.model,
                "provider": audio.provider, "voice": audio.voice,
                "sample_rate": audio.sample_rate, "metadata": audio.metadata,
            },
        )
        return audio


def budgeted_bundle(conn: sqlite3.Connection, providers: ProviderBundle, caps: dict[str, int],
                    *, episode_id: str = "") -> ProviderBundle:
    """Wrap a bundle so every metered call is cached and counted."""
    ledger = Ledger(conn, caps, episode_id=episode_id)
    cache = _Cache(conn, episode_id)
    return ProviderBundle(
        mode=providers.mode,
        text=BudgetedText(providers.text, ledger, cache),
        vision=BudgetedVision(providers.vision, ledger, cache),
        image=BudgetedImage(providers.image, ledger, cache),
        tts=BudgetedTTS(providers.tts, ledger, cache),
    )
