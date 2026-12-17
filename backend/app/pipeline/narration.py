"""Narration stage: Gemini TTS per scene, cached by text hash, inspected before use."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from .. import assets, media
from ..providers.base import ProviderError
from ..schemas import StoryboardDoc
from ..security import iso
from .context import StageContext


def text_hash(text: str, voice: str, style: str, speed: float) -> str:
    payload = f"{text.strip()}|{voice}|{style}|{speed}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cached_segment(ctx: StageContext, scene_id: str, digest: str) -> dict[str, Any] | None:
    row = ctx.conn.execute(
        "SELECT * FROM narration_segments WHERE episode_id=? AND scene_id=? AND text_hash=? "
        "AND status='GENERATED' ORDER BY created_at DESC LIMIT 1",
        (ctx.episode_id, scene_id, digest),
    ).fetchone()
    if row is None or not row["storage_key"]:
        return None
    try:
        if not assets.exists(row["storage_key"]):
            return None
    except Exception:
        return None
    return dict(row)


def _batches(scenes: list[Any], limit: int) -> list[list[Any]]:
    """Group consecutive scenes into one TTS take, under a character budget.

    Gemini TTS allows ten requests a day on the free tier, so one request per scene
    runs out before a nine-scene episode finishes. Scenes are batched and the take is
    cut back apart at the pauses the reader leaves between paragraphs.
    """
    batches: list[list[Any]] = []
    current: list[Any] = []
    size = 0
    for scene in scenes:
        text_len = len(scene.narration)
        if current and size + text_len > limit:
            batches.append(current)
            current, size = [], 0
        current.append(scene)
        size += text_len
    if current:
        batches.append(current)
    return batches


def _cut_points(
    scenes: list[Any], silences: list[tuple[float, float]], total: float
) -> list[tuple[float, float]]:
    """Turn pauses into one ``(start, duration)`` window per scene.

    The strongest pauses are taken first and kept in chronological order. A take can
    hold fewer pauses than scenes — short lines run together — so whatever span is
    left after the last boundary is shared out by text length. That keeps audio and
    picture roughly together instead of drifting by whole scenes.
    """
    ranked = sorted(silences, key=lambda span: span[1] - span[0], reverse=True)
    boundaries = [0.0]
    for start, end in sorted(ranked[: len(scenes) - 1], key=lambda span: span[0]):
        boundary = round((start + end) / 2, 3)
        if boundaries[-1] + 0.2 < boundary < total - 0.2:
            boundaries.append(boundary)

    windows = [
        (
            boundaries[index],
            (boundaries[index + 1] if index + 1 < len(boundaries) else total) - boundaries[index],
        )
        for index in range(len(boundaries))
    ]
    tail = scenes[len(boundaries) - 1 :]
    if len(tail) > 1:
        windows = windows[: len(boundaries) - 1]
        span = total - boundaries[-1]
        weights = [max(1, len(scene.narration)) for scene in tail]
        offset = boundaries[-1]
        for weight in weights:
            share = span * weight / sum(weights)
            windows.append((offset, share))
            offset += share
    return windows[: len(scenes)]


def run_narration(ctx: StageContext, storyboard: StoryboardDoc) -> dict[str, Any]:
    settings = ctx.settings
    voice = settings.gemini.tts_voice
    style = settings.narration_style
    speed = settings.narration_speed
    scenes = storyboard.scenes
    ctx.enter("GENERATING_NARRATION", f"{len(scenes)} narration segments")

    manifest: list[dict[str, Any]] = []
    generated = 0
    cached = 0
    pending = [
        scene
        for scene in scenes
        if cached_segment(ctx, scene.scene_id, text_hash(scene.narration, voice, style, speed))
        is None
    ]
    for scene in scenes:
        digest = text_hash(scene.narration, voice, style, speed)
        existing = cached_segment(ctx, scene.scene_id, digest)
        if existing:
            cached += 1
            manifest.append(
                {
                    "scene_id": scene.scene_id,
                    "key": existing["storage_key"],
                    "duration_sec": existing["duration_sec"],
                    "cached": True,
                }
            )
            ctx.log(f"Narration cache hit for {scene.scene_id}", data={"scene_id": scene.scene_id})

    # Batching exists to conserve a metered TTS quota: one take is cut back into
    # per-scene clips, and a cut that lands in the wrong pause clips a word. A local
    # voice has no quota to conserve, so each scene gets its own clean take.
    if ctx.providers.tts.metered:
        batches = _batches(pending, settings.narration_batch_chars)
    else:
        batches = [[scene] for scene in pending]
    for index, batch in enumerate(batches):
        ctx.heartbeat()
        ctx.set_progress(
            0.1 + 0.8 * index / max(1, len(batches)),
            f"Narrating scenes {batch[0].scene_id}–{batch[-1].scene_id}",
        )
        segments = _generate_batch(ctx, batch, voice=voice, style=style, speed=speed)
        generated += len(segments)
        manifest.extend(segments)

    order = {scene.scene_id: position for position, scene in enumerate(scenes)}
    manifest.sort(key=lambda item: order.get(item["scene_id"], 0))

    manifest_key = assets.save_bytes(
        ctx.conn,
        ctx.episode_id,
        "manifest",
        "narration_manifest.json",
        json.dumps(manifest, indent=2).encode("utf-8"),
        content_type="application/json",
    )
    total = round(sum(item["duration_sec"] or 0 for item in manifest), 2)
    ctx.set_progress(1.0, f"{generated} generated · {cached} cached · {total:.0f}s audio")
    ctx.log(
        "Narration complete",
        data={
            "generated": generated,
            "cached": cached,
            "total_sec": total,
            "takes": len(batches),
            "manifest": manifest_key,
        },
    )
    return {
        "manifest": manifest,
        "generated": generated,
        "cached": cached,
        "total_sec": total,
        "takes": len(batches),
    }


def _generate_batch(
    ctx: StageContext,
    batch: list[Any],
    *,
    voice: str,
    style: str,
    speed: float,
) -> list[dict[str, Any]]:
    """Synthesise one take for several scenes, then cut it into per-scene clips."""
    text = "\n\n".join(scene.narration.strip() for scene in batch)
    expected = float(sum(scene.duration_sec for scene in batch))
    last_error: str | None = None
    for attempt in (1, 2):
        ctx.heartbeat()
        audio = ctx.providers.tts.synthesize(text, voice=voice, style=style, speed=speed)
        with tempfile.TemporaryDirectory(prefix="fss-tts-") as tmp:
            suffix = ".wav" if "wav" in audio.mime_type else ".bin"
            raw_path = str(Path(tmp) / f"take{suffix}")
            Path(raw_path).write_bytes(audio.data)
            take_path = str(Path(tmp) / "take.mp3")
            media.transcode_audio(raw_path, take_path)
            qa = media.audio_quality_checks(take_path, expected_seconds=expected)
            if not qa["ok"]:
                last_error = "; ".join(qa["issues"])
                ctx.log(
                    f"Narration QA failed for take {batch[0].scene_id} (attempt {attempt})",
                    level="warn",
                    data={"scenes": [s.scene_id for s in batch], "issues": qa["issues"]},
                )
                continue
            total = float((qa.get("stats") or {}).get("duration") or 0) or media.duration_seconds(
                take_path
            )
            windows = _cut_points(batch, media.detect_silences(take_path), total)
            segments: list[dict[str, Any]] = []
            for scene, (start, duration) in zip(batch, windows):
                clip_path = str(Path(tmp) / f"{scene.scene_id}.mp3")
                media.trim_audio(take_path, clip_path, start=start, duration=duration)
                if not ctx.providers.tts.metered:
                    # A local take per scene: drop its own lead-in and tail so the
                    # only pause between scenes is the one the timeline adds.
                    tight_path = str(Path(tmp) / f"{scene.scene_id}.tight.mp3")
                    media.trim_silence_edges(clip_path, tight_path)
                    clip_path = tight_path
                clip_qa = media.audio_quality_checks(clip_path, expected_seconds=duration)
                duration_actual = float((clip_qa.get("stats") or {}).get("duration") or duration)
                key, size = assets.save_file(
                    ctx.conn,
                    ctx.episode_id,
                    "narration",
                    f"{scene.scene_id}.mp3",
                    clip_path,
                    content_type="audio/mpeg",
                )
                digest = text_hash(scene.narration, voice, style, speed)
                segment_id = hashlib.sha256(
                    f"{ctx.episode_id}:{scene.scene_id}:{digest}".encode()
                ).hexdigest()[:32]
                ctx.conn.execute(
                    """INSERT INTO narration_segments(id, episode_id, scene_id, text_hash, text,
                        storage_key, duration_sec, size_bytes, voice, model, provider, status, qa, created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET storage_key=excluded.storage_key,
                        duration_sec=excluded.duration_sec, size_bytes=excluded.size_bytes,
                        status=excluded.status, qa=excluded.qa""",
                    (
                        segment_id,
                        ctx.episode_id,
                        scene.scene_id,
                        digest,
                        scene.narration,
                        key,
                        duration_actual,
                        size,
                        audio.voice,
                        audio.model,
                        audio.provider,
                        "GENERATED",
                        json.dumps(clip_qa),
                        iso(),
                    ),
                )
                segments.append(
                    {
                        "scene_id": scene.scene_id,
                        "key": key,
                        "duration_sec": duration_actual,
                        "cached": False,
                    }
                )
            ctx.log(
                "Narration generated",
                data={
                    "scenes": [scene.scene_id for scene in batch],
                    "provider": audio.provider,
                    "take_sec": round(total, 2),
                    "segments": len(segments),
                },
            )
            return segments
    raise ProviderError(
        f"Narration take for {batch[0].scene_id} failed audio QA twice: {last_error}",
        retryable=True,
    )


def narration_map(ctx: StageContext) -> dict[str, dict[str, Any]]:
    rows = ctx.conn.execute(
        "SELECT scene_id, storage_key, duration_sec, status FROM narration_segments "
        "WHERE episode_id=? AND status='GENERATED'",
        (ctx.episode_id,),
    ).fetchall()
    return {row["scene_id"]: dict(row) for row in rows}
