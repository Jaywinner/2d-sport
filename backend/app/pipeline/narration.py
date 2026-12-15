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
    for index, scene in enumerate(scenes):
        ctx.heartbeat()
        ctx.set_progress(index / max(1, len(scenes)), f"Scene {scene.scene_id}")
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
            continue

        segment = _generate_segment(
            ctx,
            scene_id=scene.scene_id,
            text=scene.narration,
            digest=digest,
            voice=voice,
            style=style,
            speed=speed,
            expected_seconds=float(scene.duration_sec),
        )
        generated += 1
        manifest.append(
            {
                "scene_id": scene.scene_id,
                "key": segment["storage_key"],
                "duration_sec": segment["duration_sec"],
                "cached": False,
            }
        )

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
        data={"generated": generated, "cached": cached, "total_sec": total, "manifest": manifest_key},
    )
    return {"manifest": manifest, "generated": generated, "cached": cached, "total_sec": total}


def _generate_segment(
    ctx: StageContext,
    *,
    scene_id: str,
    text: str,
    digest: str,
    voice: str,
    style: str,
    speed: float,
    expected_seconds: float,
) -> dict[str, Any]:
    last_error: str | None = None
    for attempt in (1, 2):
        ctx.heartbeat()
        audio = ctx.providers.tts.synthesize(text, voice=voice, style=style, speed=speed)
        with tempfile.TemporaryDirectory(prefix="fss-tts-") as tmp:
            suffix = ".wav" if "wav" in audio.mime_type else ".bin"
            raw_path = str(Path(tmp) / f"{scene_id}{suffix}")
            Path(raw_path).write_bytes(audio.data)
            mp3_path = str(Path(tmp) / f"{scene_id}.mp3")
            media.transcode_audio(raw_path, mp3_path)
            qa = media.audio_quality_checks(mp3_path, expected_seconds=expected_seconds)
            stats = qa.get("stats") or {}
            duration = float(stats.get("duration") or 0)
            if not qa["ok"]:
                last_error = "; ".join(qa["issues"])
                ctx.log(
                    f"Narration QA failed for {scene_id} (attempt {attempt})",
                    level="warn",
                    data={"scene_id": scene_id, "issues": qa["issues"], "checks": qa["checks"]},
                )
                continue
            key, size = assets.save_file(
                ctx.conn,
                ctx.episode_id,
                "narration",
                f"{scene_id}.mp3",
                mp3_path,
                content_type="audio/mpeg",
            )
            segment_id = hashlib.sha256(f"{ctx.episode_id}:{scene_id}:{digest}".encode()).hexdigest()[:32]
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
                    scene_id,
                    digest,
                    text,
                    key,
                    duration,
                    size,
                    audio.voice,
                    audio.model,
                    audio.provider,
                    "GENERATED",
                    json.dumps(qa),
                    iso(),
                ),
            )
            ctx.log(
                f"Narration generated for {scene_id}",
                data={"scene_id": scene_id, "duration_sec": duration, "provider": audio.provider},
            )
            return {"storage_key": key, "duration_sec": duration}
    raise ProviderError(
        f"Narration for {scene_id} failed audio QA twice: {last_error}", retryable=True
    )


def narration_map(ctx: StageContext) -> dict[str, dict[str, Any]]:
    rows = ctx.conn.execute(
        "SELECT scene_id, storage_key, duration_sec, status FROM narration_segments "
        "WHERE episode_id=? AND status='GENERATED'",
        (ctx.episode_id,),
    ).fetchall()
    return {row["scene_id"]: dict(row) for row in rows}
