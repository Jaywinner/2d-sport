"""Image QA: scoring, critical defects, regeneration and blocked scenes."""

from __future__ import annotations

import json

import pytest


def _scene(scene_id: str = "S01") -> dict:
    return {
        "scene_id": scene_id,
        "title": "Establishing the question",
        "narration": "Why does everyone want to play like Pep Guardiola?",
        "duration_sec": 8.0,
        "visual_description": "A manager on the touchline studying a tactical board.",
        "illustration_prompt": "Editorial flat illustration of a coach on the touchline.",
        "characters": ["The Manager"],
        "background": "stadium",
        "animation": "slow_push",
        "camera": "push_in",
        "on_screen_text": None,
        "tactical_diagram": None,
        "audio_notes": None,
        "research_refs": [],
        "image_qa_status": "PENDING",
    }


def _context(db, episode_id, job_id="job-test"):
    from app.pipeline.context import StageContext
    from app.providers import get_providers
    from app.settings import get_settings

    settings = get_settings()
    return StageContext(
        conn=db,
        episode_id=episode_id,
        job_id=job_id,
        settings=settings,
        providers=get_providers(),
    )


def _job(db, episode_id):
    from app import jobs

    return jobs.enqueue_job(db, episode_id, reason="test")


def test_offline_provider_rejects_then_regenerates(db, episode_id):
    from app.pipeline.illustrations import generate_scene_illustration

    ctx = _context(db, episode_id)
    ctx.job_id = _job(db, episode_id)
    result = generate_scene_illustration(ctx, _scene())

    rows = db.execute(
        "SELECT attempt, status, score, critical_defects, feedback FROM illustrations "
        "WHERE episode_id=? ORDER BY attempt",
        (episode_id,),
    ).fetchall()
    assert len(rows) == 2, "the first attempt must be rejected and regenerated"
    assert rows[0]["status"] == "REJECTED"
    assert "watermark" in (rows[0]["critical_defects"] or "")
    assert rows[0]["feedback"]
    assert rows[1]["status"] == "APPROVED"
    assert rows[1]["score"] >= ctx.settings.image_score_threshold
    assert result["status"] == "APPROVED"
    assert result["attempt"] == 2

    # The regenerated prompt must include the rejection feedback, not repeat the
    # prompt that already failed.
    prompts = [row[0] for row in db.execute(
        "SELECT prompt FROM illustrations WHERE episode_id=? ORDER BY attempt", (episode_id,)
    ).fetchall()]
    assert prompts[0] != prompts[1]


def test_scene_is_blocked_after_max_attempts(db, episode_id, monkeypatch):
    from app.pipeline.illustrations import SceneBlocked, generate_scene_illustration
    from app.providers.base import ProviderBundle

    ctx = _context(db, episode_id)
    db.execute(
        "INSERT INTO storyboards(episode_id, payload, scene_count, created_at) VALUES(?,?,?,?)",
        (episode_id, json.dumps({"scenes": [_scene()]}), 1, "2026-01-01T00:00:00+00:00"),
    )
    ctx.job_id = _job(db, episode_id)

    class AlwaysBadVision:
        name = "always-bad"

        def inspect_image(self, image, *, mime_type, prompt, schema, system=None, model=None):
            return {
                "score": {
                    "scene_accuracy": 5,
                    "visual_composition": 5,
                    "character_consistency": 5,
                    "illustration_quality": 5,
                    "art_direction_consistency": 5,
                    "technical_suitability": 5,
                },
                "critical_defects": ["wrong_subject"],
                "feedback": "The scene does not show the requested subject.",
                "summary": "Unusable.",
            }

    ctx.providers = ProviderBundle(
        mode=ctx.providers.mode,
        text=ctx.providers.text,
        vision=AlwaysBadVision(),
        image=ctx.providers.image,
        tts=ctx.providers.tts,
    )

    with pytest.raises(SceneBlocked):
        generate_scene_illustration(ctx, _scene())

    rows = db.execute(
        "SELECT status FROM illustrations WHERE episode_id=? ORDER BY attempt", (episode_id,)
    ).fetchall()
    assert len(rows) == ctx.settings.max_image_attempts
    assert all(row["status"] == "BLOCKED" for row in rows)

    # The storyboard scene is flagged so the dashboard can point a human at it.
    payload = db.execute(
        "SELECT payload FROM storyboards WHERE episode_id=?", (episode_id,)
    ).fetchone()
    assert payload is not None
    scene = json.loads(payload["payload"])["scenes"][0]
    assert scene["image_qa_status"] == "BLOCKED"


def test_manual_approval_of_critical_defect_needs_override_and_note(db, episode_id):
    from app.pipeline.illustrations import manual_review
    from app.settings import get_settings

    db.execute(
        """INSERT INTO illustrations(id, episode_id, scene_id, attempt, prompt, characters,
           storage_key, mime_type, size_bytes, status, provider, model, created_at,
           score, critical_defects, feedback)
           VALUES('ill1', ?, 'S01', 1, 'prompt', '[]', 'k.png', 'image/png', 10, 'REJECTED',
                  'offline', 'offline', '2026-01-01T00:00:00+00:00', 52, ?, 'watermark')""",
        (episode_id, json.dumps(["watermark"])),
    )
    settings = get_settings()

    with pytest.raises(PermissionError):
        manual_review(
            db,
            episode_id=episode_id,
            illustration_id="ill1",
            action="approve",
            reviewer="studio@localhost",
            note=None,
            allow_override=False,
            settings=settings,
        )

    # Override without a written justification is refused.
    with pytest.raises(PermissionError):
        manual_review(
            db,
            episode_id=episode_id,
            illustration_id="ill1",
            action="approve",
            reviewer="studio@localhost",
            note="   ",
            allow_override=True,
            settings=settings,
        )

    result = manual_review(
        db,
        episode_id=episode_id,
        illustration_id="ill1",
        action="approve",
        reviewer="studio@localhost",
        note="Stylised crowd banner, acceptable for this cut.",
        allow_override=True,
        settings=settings,
    )
    assert result["status"] == "MANUAL_APPROVED"
    assert result["override"] is True
    row = db.execute("SELECT override, review_note, reviewed_by FROM illustrations WHERE id='ill1'").fetchone()
    assert row["override"] == 1
    assert "acceptable" in row["review_note"]
    assert row["reviewed_by"] == "studio@localhost"


def test_image_qa_summary_counts_regenerations(db, episode_id):
    from app.pipeline.illustrations import image_qa_summary

    ctx = _context(db, episode_id)
    ctx.job_id = _job(db, episode_id)
    from app.pipeline.illustrations import generate_scene_illustration

    generate_scene_illustration(ctx, _scene("S01"))
    summary = image_qa_summary(ctx)
    assert summary["approved"] == 1
    assert summary["regenerated"] == 1
    assert summary["blocked"] == []


def test_video_qa_correction_round_gets_a_fresh_image_budget(db, episode_id):
    """Video QA may send a scene back for correction after its images were approved.

    The correction round must be able to regenerate the illustration instead of
    finding the attempt budget already spent and blocking the scene.
    """
    from app.pipeline.illustrations import generate_scene_illustration

    ctx = _context(db, episode_id)
    ctx.job_id = _job(db, episode_id)

    first = generate_scene_illustration(ctx, _scene())
    assert first["status"] == "APPROVED"
    db.execute(
        "UPDATE illustrations SET status='SUPERSEDED', review_note='invalidated by video QA' "
        "WHERE episode_id=? AND scene_id=?",
        (episode_id, "S01"),
    )

    ctx.correction_round += 1
    second = generate_scene_illustration(ctx, _scene())

    assert second["status"] == "APPROVED"
    assert second["correction_round"] == 1
    rounds = db.execute(
        "SELECT correction_round, status FROM illustrations WHERE episode_id=? "
        "ORDER BY correction_round, attempt",
        (episode_id,),
    ).fetchall()
    assert {row["correction_round"] for row in rounds} == {0, 1}
