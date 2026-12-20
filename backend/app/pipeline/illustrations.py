"""Illustration generation with mandatory inspection, scoring and regeneration.

Rules enforced here (not in the UI):
* no illustration enters a video without an inspection record;
* a critical defect rejects the image even when the score is above the threshold;
* at most ``MAX_IMAGE_ATTEMPTS`` attempts per scene, each rejection recorded with
  its reason, and the next prompt includes that feedback;
* after the last failed attempt the scene is BLOCKED and a human must act;
* manual approval of a critically defective image requires an explicit override.
"""

from __future__ import annotations

import hashlib
import logging

import io
import json
import uuid
from typing import Any

from PIL import Image

from .. import assets
from ..art import build_illustration_prompt, inspection_prompt
from ..providers.base import ProviderError
from ..schemas import IMAGE_INSPECTION_SCHEMA, ImageInspection, StoryboardDoc
from ..security import iso
from .content import update_scene_qa_status
from .context import StageContext


class SceneBlocked(RuntimeError):
    def __init__(self, scene_id: str, message: str) -> None:
        super().__init__(message)
        self.scene_id = scene_id


def approved_illustration(
    ctx: StageContext, scene_id: str, prompt: str | None = None
) -> dict[str, Any] | None:
    """An approved illustration for this scene, drawn from the brief it still matches.

    Reuse used to key on the scene alone, so a repaired brief still served the artwork
    made from the broken one. Pass the prompt and only an image drawn from that prompt
    counts; a prompt that has since changed is redrawn.
    """
    rows = ctx.conn.execute(
        "SELECT * FROM illustrations WHERE episode_id=? AND scene_id=? "
        "AND status IN ('APPROVED','MANUAL_APPROVED') ORDER BY created_at DESC",
        (ctx.episode_id, scene_id),
    ).fetchall()
    for row in rows:
        if prompt is None or (row["prompt"] or "").strip() == prompt.strip():
            return dict(row)
    return None


def scene_attempts(ctx: StageContext, scene_id: str, brief: str | None = None) -> int:
    """Attempts spent on this scene's current brief.

    Counted per brief, not per scene: a repaired brief used to inherit the three
    failed attempts of the broken one and could never be drawn.
    """
    sql = (
        "SELECT COUNT(*) AS n FROM illustrations WHERE episode_id=? AND scene_id=? "
        "AND correction_round=?"
    )
    params: list[Any] = [ctx.episode_id, scene_id, ctx.correction_round]
    if brief:
        # Retry prompts carry the inspection feedback after the brief, so the brief
        # is a prefix of every attempt made against it.
        sql += " AND prompt LIKE ?"
        params.append(f"{brief.strip()}%")
    row = ctx.conn.execute(sql, params).fetchone()
    return int(row["n"] or 0)


def last_rejection_feedback(ctx: StageContext, scene_id: str) -> str | None:
    row = ctx.conn.execute(
        "SELECT feedback FROM illustrations WHERE episode_id=? AND scene_id=? "
        "ORDER BY attempt DESC LIMIT 1",
        (ctx.episode_id, scene_id),
    ).fetchone()
    return row["feedback"] if row and row["feedback"] else None


logger = logging.getLogger(__name__)

_CRITERIA = (
    "scene_accuracy",
    "composition",
    "character_consistency",
    "illustration_quality",
    "art_direction",
    "technical",
)


def _rescale_criteria(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept a rubric scored out of ten or as a fraction, not only out of a hundred.

    Instruct models drift on the scale even when the schema says 0-100: the same
    prompt asked for six criteria returned them as 8/10 on one model. Reading 8 as
    8/100 would block a good illustration, so an all-low rubric is scaled up and
    the fact is logged rather than hidden.
    """
    scored = (raw or {}).get("score")
    if not isinstance(scored, dict):
        return raw
    values = [scored.get(name) for name in _CRITERIA]
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
        return raw
    highest = max(values)
    if highest <= 0:
        return raw
    if highest <= 1:
        factor = 100.0
    elif highest <= 10:
        factor = 10.0
    else:
        return raw
    logger.info("Inspection scored out of %g; scaled to 100", 1 / factor * 100)
    return {
        **raw,
        "score": {**scored, **{name: value * factor for name, value in zip(_CRITERIA, values)}},
    }


def _normalise_inspection(raw: dict[str, Any], threshold: float) -> ImageInspection:
    # A reply that answers only some criteria would score a good illustration at
    # 95 * 0.25 = 23.75 and block the scene, so an incomplete rubric is treated as a
    # failed inspection and re-asked rather than believed.
    scored = (raw or {}).get("score") or {}
    missing = [name for name in _CRITERIA if name not in scored]
    if missing:
        raise ProviderError(
            "Inspection reply omitted criteria: " + ", ".join(missing), retryable=True
        )
    raw = _rescale_criteria(raw)
    inspection = ImageInspection.model_validate(raw)
    score = inspection.score
    computed = round(
        (
            score.scene_accuracy * 25
            + score.composition * 20
            + score.character_consistency * 15
            + score.illustration_quality * 15
            + score.art_direction * 15
            + score.technical * 10
        )
        / 100,
        2,
    )
    # Trust our own arithmetic over the model's: a model must not be able to pass
    # an image by mislabelling its own subscores.
    inspection.score.total = computed
    if inspection.text_artifact_severity == "major":
        inspection.critical_defects.append(
            "Major text artifact: " + (inspection.text_artifacts or "text over the composition")
        )
    inspection.passed = bool(inspection.passed) and computed >= threshold and not inspection.critical_defects
    return inspection


def inspect_and_record(
    ctx: StageContext,
    *,
    illustration_id: str,
    scene: dict[str, Any],
    image_bytes: bytes,
    mime_type: str,
) -> ImageInspection:
    reused = _reuse_inspection(ctx, scene_id=scene["scene_id"], image_bytes=image_bytes)
    if reused is not None:
        ctx.log(
            "Identical artwork already inspected; reusing the verdict",
            level="info",
            data={"scene_id": scene["scene_id"], "score": reused.score.total},
        )
        _store_inspection(ctx, illustration_id, reused)
        return reused

    attempts = 0
    while True:
        attempts += 1
        try:
            raw = ctx.providers.vision.inspect_image(
                image_bytes,
                mime_type=mime_type,
                prompt=inspection_prompt(scene),
                schema=IMAGE_INSPECTION_SCHEMA,
            )
            break
        except ProviderError:
            if attempts >= 3:
                raise
            ctx.log("Vision inspection failed, retrying", level="warn", data={"attempt": attempts})
    inspection = _normalise_inspection(raw, ctx.settings.image_score_threshold)
    _store_inspection(ctx, illustration_id, inspection)
    return inspection


def _store_inspection(ctx: StageContext, illustration_id: str, inspection: ImageInspection) -> None:
    ctx.conn.execute(
        "UPDATE illustrations SET score=?, breakdown=?, feedback=?, critical_defects=? WHERE id=?",
        (
            inspection.score.total,
            json.dumps(inspection.score.model_dump()),
            rejection_directive(inspection),
            json.dumps(inspection.critical_defects),
            illustration_id,
        ),
    )


def _reuse_inspection(
    ctx: StageContext, *, scene_id: str, image_bytes: bytes
) -> ImageInspection | None:
    """The verdict already given for these exact pixels, if there is one.

    A job that pauses and resumes regenerates the stage, and the cached image
    provider hands back the same bytes. Inspecting them again costs a metered call
    and, because a model is not deterministic, can score the identical picture
    differently — which is how the same scene passed on one run and blocked on the
    next. The stored verdict is reused instead, matched on the pixel digest rather
    than on the prompt, because the prompt grows a rejection note between attempts.
    """
    row = ctx.conn.execute(
        """SELECT breakdown, feedback, critical_defects, score FROM illustrations
           WHERE episode_id=? AND scene_id=? AND image_sha=? AND score IS NOT NULL
           ORDER BY created_at DESC LIMIT 1""",
        (ctx.episode_id, scene_id, hashlib.sha256(image_bytes).hexdigest()),
    ).fetchone()
    if row is None or not row["breakdown"]:
        return None
    try:
        inspection = ImageInspection(
            score=json.loads(row["breakdown"]),
            feedback=row["feedback"] or "",
            critical_defects=json.loads(row["critical_defects"] or "[]"),
            passed=False,
        )
    except Exception:  # pragma: no cover - a malformed legacy row
        return None
    inspection.score.total = float(row["score"])
    inspection.passed = (
        inspection.score.total >= ctx.settings.image_score_threshold
        and not inspection.critical_defects
    )
    return inspection


def rejection_directive(inspection: Any) -> str:
    """The instruction the next attempt must follow.

    A rejected image with no words attached used to store an empty string, and the
    next attempt was then built from the identical prompt: the same picture, drawn
    again, rejected again. When the inspector gives no prose the weakest criteria
    are turned into the directive instead, so every retry is a real retry.
    """
    prose = (inspection.feedback or inspection.summary or "").strip()
    if prose:
        return prose
    score = inspection.score
    criteria = {
        "scene accuracy": score.scene_accuracy,
        "composition": score.composition,
        "character consistency": score.character_consistency,
        "illustration quality": score.illustration_quality,
        "art direction": score.art_direction,
        "technical suitability": score.technical,
    }
    weakest = sorted(criteria.items(), key=lambda item: item[1])[:2]
    missing = ", ".join(f"{name} ({value:g}/100)" for name, value in weakest)
    return (
        f"Redraw with more care on {missing}. Keep the same subject and palette, but "
        "strengthen the weak areas and simplify anything that reads as clutter."
    )


def _extension(mime_type: str) -> str:
    """Keep the stored filename honest: Workers AI returns JPEG, Gemini returns PNG."""
    return {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/png": ".png",
    }.get((mime_type or "").lower(), ".png")


def generate_scene_illustration(ctx: StageContext, scene: dict[str, Any]) -> dict[str, Any]:
    scene_id = scene["scene_id"]
    style = ctx.settings.art_style
    first_prompt = build_illustration_prompt(scene, feedback=None, attempt=1, style=style)
    existing = approved_illustration(ctx, scene_id, first_prompt)
    if existing:
        return existing

    threshold = ctx.settings.image_score_threshold
    max_attempts = ctx.settings.max_image_attempts
    attempts_done = scene_attempts(ctx, scene_id, first_prompt)
    feedback = last_rejection_feedback(ctx, scene_id)

    while attempts_done < max_attempts:
        attempt = attempts_done + 1
        prompt = build_illustration_prompt(
            scene, feedback=feedback, attempt=attempt, reference_notes=None, style=style
        )
        ctx.log(
            f"Generating illustration for {scene_id} (attempt {attempt}/{max_attempts})",
            data={"scene_id": scene_id, "attempt": attempt},
        )
        image = ctx.providers.image.generate(
            prompt,
            aspect_ratio="16:9",
            negative_prompt=None,
            scene_meta={
                "scene_id": scene_id,
                "attempt": attempt,
                # The reply cache keys on this, so without the round a retry after a
                # fix returns the very image that was rejected.
                "round": ctx.correction_round,
                "visual": scene.get("visual_description", ""),
                "motif": scene.get("background"),
                # The studio illustrator composes from the scene itself rather than
                # from prose: subject, setting, characters and diagram all live here.
                "scene": scene,
            },
        )
        illustration_id = uuid.uuid4().hex
        filename = f"{scene_id}_attempt{attempt}{_extension(image.mime_type)}"
        key = assets.save_bytes(
            ctx.conn,
            ctx.episode_id,
            "illustration",
            filename,
            image.data,
            content_type=image.mime_type,
        )
        width = height = None
        try:
            with Image.open(io.BytesIO(image.data)) as pil:
                width, height = pil.size
        except Exception:  # pragma: no cover - provider returned non-image bytes
            pass

        ctx.conn.execute(
            """INSERT INTO illustrations(id, episode_id, scene_id, attempt, correction_round,
                prompt, characters, storage_key, width, height, mime_type, size_bytes, status,
                provider, model, image_sha, created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                illustration_id,
                ctx.episode_id,
                scene_id,
                attempt,
                ctx.correction_round,
                prompt,
                json.dumps(scene.get("characters") or []),
                key,
                width,
                height,
                image.mime_type,
                len(image.data),
                "GENERATED",
                image.provider,
                image.model,
                hashlib.sha256(image.data).hexdigest(),
                iso(),
            ),
        )

        inspection = inspect_and_record(
            ctx,
            illustration_id=illustration_id,
            scene=scene,
            image_bytes=image.data,
            mime_type=image.mime_type,
        )

        if inspection.passed:
            ctx.conn.execute(
                "UPDATE illustrations SET status='APPROVED' WHERE id=?", (illustration_id,)
            )
            update_scene_qa_status(ctx, scene_id, "APPROVED")
            ctx.log(
                f"Illustration approved for {scene_id}",
                data={
                    "scene_id": scene_id,
                    "score": inspection.score.total,
                    "attempt": attempt,
                    "critical_defects": inspection.critical_defects,
                },
            )
            return dict(
                ctx.conn.execute(
                    "SELECT * FROM illustrations WHERE id=?", (illustration_id,)
                ).fetchone()
            )

        ctx.conn.execute(
            "UPDATE illustrations SET status='REJECTED' WHERE id=?", (illustration_id,)
        )
        feedback = rejection_directive(inspection)
        ctx.log(
            f"Illustration rejected for {scene_id}",
            level="warn",
            data={
                "scene_id": scene_id,
                "score": inspection.score.total,
                "critical_defects": inspection.critical_defects,
                "feedback": feedback,
            },
        )
        attempts_done = attempt

    ctx.conn.execute(
        "UPDATE illustrations SET status='BLOCKED' WHERE episode_id=? AND scene_id=? "
        "AND status='REJECTED'",
        (ctx.episode_id, scene_id),
    )
    update_scene_qa_status(ctx, scene_id, "BLOCKED")
    raise SceneBlocked(
        scene_id,
        f"Scene {scene_id} failed illustration inspection after {max_attempts} attempts. "
        "Human review required: approve an existing attempt or request regeneration.",
    )


def run_illustrations(ctx: StageContext, storyboard: StoryboardDoc) -> dict[str, Any]:
    scenes = [scene.model_dump() for scene in storyboard.scenes]
    for index, scene in enumerate(scenes):
        scene["index"] = index
    ctx.enter("GENERATING_IMAGES", f"{len(scenes)} scenes to illustrate")
    results: list[dict[str, Any]] = []
    blocked: list[str] = []

    for index, scene in enumerate(scenes):
        ctx.heartbeat()
        ctx.set_progress(index / max(1, len(scenes)), f"Scene {scene['scene_id']} of {len(scenes)}")
        try:
            illustration = generate_scene_illustration(ctx, scene)
            results.append(illustration)
        except SceneBlocked as exc:
            blocked.append(exc.scene_id)
            ctx.log(str(exc), level="error", data={"scene_id": exc.scene_id})

    approved = len(results)
    ctx.log(
        "Illustration pass finished",
        level="warn" if blocked else "info",
        data={"approved": approved, "blocked": blocked, "total": len(scenes)},
    )
    if blocked:
        raise SceneBlocked(
            blocked[0],
            f"{len(blocked)} scene(s) blocked pending human review: {', '.join(blocked)}",
        )
    ctx.set_progress(1.0, f"{approved}/{len(scenes)} illustrations approved")
    return {"approved": approved, "total": len(scenes)}


def image_qa_summary(ctx: StageContext) -> dict[str, Any]:
    rows = ctx.conn.execute(
        "SELECT scene_id, attempt, status, score, critical_defects, feedback, storage_key "
        "FROM illustrations WHERE episode_id=? ORDER BY scene_id, attempt",
        (ctx.episode_id,),
    ).fetchall()
    by_scene: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_scene.setdefault(row["scene_id"], []).append(dict(row))
    return {
        "scenes": by_scene,
        "approved": sum(
            1 for items in by_scene.values() if any(i["status"] in {"APPROVED", "MANUAL_APPROVED"} for i in items)
        ),
        "regenerated": sum(1 for items in by_scene.values() if len(items) > 1),
        "blocked": [scene for scene, items in by_scene.items() if all(i["status"] == "BLOCKED" for i in items)],
    }


def manual_review(
    ctx_conn,
    *,
    episode_id: str,
    illustration_id: str,
    action: str,
    reviewer: str,
    note: str | None,
    allow_override: bool,
    settings,
) -> dict[str, Any]:
    row = ctx_conn.execute(
        "SELECT * FROM illustrations WHERE id=? AND episode_id=?", (illustration_id, episode_id)
    ).fetchone()
    if row is None:
        raise LookupError("Illustration not found")
    defects = json.loads(row["critical_defects"] or "[]")
    if action == "approve":
        if defects and not allow_override:
            raise PermissionError(
                "This illustration has critical defects "
                f"({', '.join(defects)}). Manual approval requires an explicit override."
            )
        if defects and not (note or "").strip():
            raise PermissionError("An override of critical defects requires a written justification.")
        ctx_conn.execute(
            "UPDATE illustrations SET status='MANUAL_APPROVED', reviewed_by=?, review_note=?, "
            "override=? WHERE id=?",
            (reviewer, note, 1 if defects else 0, illustration_id),
        )
        return {"status": "MANUAL_APPROVED", "override": bool(defects)}
    if action == "reject":
        ctx_conn.execute(
            "UPDATE illustrations SET status='REJECTED', reviewed_by=?, review_note=? WHERE id=?",
            (reviewer, note, illustration_id),
        )
        return {"status": "REJECTED"}
    if action == "regenerate":
        ctx_conn.execute(
            "UPDATE illustrations SET status='REJECTED', reviewed_by=?, review_note=? WHERE id=?",
            (reviewer, note, illustration_id),
        )
        return {"status": "REJECTED", "regenerate": True}
    raise ValueError(f"Unknown action {action}")
