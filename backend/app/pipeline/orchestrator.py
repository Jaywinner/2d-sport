"""Pipeline orchestration.

Stages are resumable: an existing research brief, script, storyboard, approved
illustration set, narration set or rendered video is reused instead of being
regenerated. That makes retries cheap and makes a human "approve and resume"
action continue where the pipeline stopped.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .. import assets
from ..providers import get_providers
from ..providers.base import ProviderError, ProviderUnavailable
from ..security import iso
from ..settings import get_settings
from .content import load_research, load_script, load_storyboard, run_research, run_script, run_storyboard
from .context import StageContext
from .illustrations import approved_illustration, run_illustrations, SceneBlocked
from ..art import build_illustration_prompt
from .narration import narration_map, run_narration
from .render import PLAN_VERSION, build_render_plan, render_episode
from .video_qa import apply_qa_outcome, run_video_qa


class BlockedError(RuntimeError):
    """The pipeline cannot continue without a human or a configuration change."""

    def __init__(self, message: str, *, reason: str = "blocked") -> None:
        super().__init__(message)
        self.reason = reason


def run_episode_pipeline(conn: sqlite3.Connection, episode_id: str, job_id: str) -> dict[str, Any]:
    settings = get_settings()
    providers = get_providers()
    ctx = StageContext(
        conn=conn,
        episode_id=episode_id,
        job_id=job_id,
        settings=settings,
        providers=providers,
    )
    episode = ctx.episode()
    ctx.correction_round = _resume_round(conn, episode_id)
    _apply_manual_retry(conn, episode_id, job_id)

    ok, reason = assets.has_capacity(conn, required_bytes=80 * 1024 * 1024)
    if not ok:
        raise BlockedError(reason, reason="storage_quota")

    # 1. Research -------------------------------------------------------------
    research = load_research(ctx)
    if research is None:
        research = run_research(ctx)
    else:
        ctx.log("Reusing existing research brief")

    # 2. Script ---------------------------------------------------------------
    script = load_script(ctx)
    if script is None:
        script = run_script(ctx, research)
    else:
        ctx.log("Reusing existing script")

    # 3. Storyboard -----------------------------------------------------------
    storyboard = load_storyboard(ctx)
    if storyboard is None:
        storyboard = run_storyboard(ctx, script)
    else:
        ctx.log("Reusing existing storyboard")

    # 4. Illustrations --------------------------------------------------------
    missing = [
        s
        for s in storyboard.scenes
        if not approved_illustration(
            ctx,
            s.scene_id,
            build_illustration_prompt(
                s.model_dump(), attempt=1, style=get_settings().art_style
            ),
        )
    ]
    if missing:
        try:
            run_illustrations(ctx, storyboard)
        except SceneBlocked as exc:
            ctx.update_episode(status="BLOCKED", error=str(exc), stage_detail=str(exc))
            ctx.log(str(exc), level="error")
            raise BlockedError(str(exc), reason="image_review_required") from exc
    else:
        ctx.log("All scenes already have approved illustrations")

    # 5. Narration ------------------------------------------------------------
    narration = narration_map(ctx)
    if len(narration) < len(storyboard.scenes):
        run_narration(ctx, storyboard)
    else:
        ctx.log("Reusing existing narration segments")

    # 6. Render + 7. Video QA with a bounded correction loop ------------------
    corrections = int(ctx.episode().get("correction_attempts") or 0)
    while True:
        episode = ctx.episode()
        if not episode.get("video_key"):
            render_episode(ctx, storyboard)
        else:
            ctx.log("Reusing rendered video")

        plan = _load_plan(ctx) or build_render_plan(ctx, storyboard)
        report = run_video_qa(ctx, storyboard, plan)
        if report["verdict"] in {"PASS", "PASS_WITH_WARNINGS"}:
            apply_qa_outcome(ctx, report)
            return {"status": "AWAITING_APPROVAL", "qa": report}

        flagged = _flagged_scenes(report, storyboard)
        if corrections >= settings.max_video_corrections:
            apply_qa_outcome(ctx, report)
            raise BlockedError(
                f"Video QA failed after {corrections} correction attempt(s): {report['summary']}",
                reason="video_qa_failed",
            )
        if not flagged:
            apply_qa_outcome(ctx, report)
            raise BlockedError(
                "Video QA failed but no specific scene could be identified for correction. "
                f"{report['summary']}",
                reason="video_qa_failed",
            )
        corrections += 1
        conn.execute(
            "UPDATE episodes SET correction_attempts=? WHERE id=?", (corrections, episode_id)
        )
        ctx.log(
            "Video QA failed; regenerating flagged scenes and re-rendering",
            level="warn",
            data={"correction": corrections, "scenes": flagged, "issues": report["issues"][:5]},
        )
        ctx.correction_round += 1
        _invalidate_scenes(ctx, flagged)
        try:
            run_illustrations(ctx, storyboard)
        except SceneBlocked as exc:
            raise BlockedError(str(exc), reason="image_review_required") from exc
        ctx.update_episode(video_key=None, qa_verdict=None, qa_score=None)


def _apply_manual_retry(conn: sqlite3.Connection, episode_id: str, job_id: str) -> None:
    """A human-requested retry starts a fresh attempt.

    The previous render was produced by whatever the operator has just fixed, and
    the correction budget was spent on it, so reusing either would reproduce the
    same failure and call it a retry.
    """
    row = conn.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
    payload = (row["payload"] if row else "") or ""
    if "manual retry" not in payload:
        return
    conn.execute(
        "UPDATE episodes SET correction_attempts=0, video_key=NULL, qa_verdict=NULL WHERE id=?",
        (episode_id,),
    )
    conn.execute(
        "INSERT INTO job_events(episode_id, level, message, created_at) VALUES(?,?,?,?)",
        (episode_id, "info", "Manual retry: previous render and correction budget reset", iso()),
    )


def _resume_round(conn: sqlite3.Connection, episode_id: str) -> int:
    """Which image-attempt round this run starts in.

    Attempts are counted per round, so a retry that reuses the previous round
    arrives with its three attempts already spent and blocks again within a second
    — even after the provider that caused the failures has been fixed. Starting a
    new round after a rejection gives the retry a real budget.
    """
    row = conn.execute(
        "SELECT COALESCE(MAX(correction_round), 0) AS round, "
        "SUM(CASE WHEN status IN ('REJECTED','BLOCKED') THEN 1 ELSE 0 END) AS failed "
        "FROM illustrations WHERE episode_id=?",
        (episode_id,),
    ).fetchone()
    if not row:
        return 0
    current = int(row["round"] or 0)
    return current + 1 if int(row["failed"] or 0) > 0 else current


def _load_plan(ctx: StageContext) -> dict[str, Any] | None:
    row = ctx.conn.execute(
        "SELECT key FROM storage_objects WHERE episode_id=? AND kind='manifest' "
        "AND key LIKE '%render_plan.json' ORDER BY created_at DESC LIMIT 1",
        (ctx.episode_id,),
    ).fetchone()
    if not row:
        return None
    try:
        return json.loads(assets.read_bytes(row["key"]))
    except Exception:
        return None


def _flagged_scenes(report: dict[str, Any], storyboard) -> list[str]:
    haystack = " ".join(report.get("issues", []) + [report.get("summary", "")])
    flagged = [scene.scene_id for scene in storyboard.scenes if scene.scene_id in haystack]
    if not flagged and report.get("verdict") == "FAIL":
        # Visual inspection failed without naming a scene: correct everything once.
        flagged = [scene.scene_id for scene in storyboard.scenes]
    return flagged


def _invalidate_scenes(ctx: StageContext, scene_ids: list[str]) -> None:
    for scene_id in scene_ids:
        ctx.conn.execute(
            "UPDATE illustrations SET status='SUPERSEDED', review_note='invalidated by video QA' "
            "WHERE episode_id=? AND scene_id=? AND status IN ('APPROVED','MANUAL_APPROVED')",
            (ctx.episode_id, scene_id),
        )


__all__ = ["run_episode_pipeline", "BlockedError", "ProviderError", "ProviderUnavailable", "iso"]
