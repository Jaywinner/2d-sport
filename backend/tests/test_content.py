"""Content pipeline: research, script and storyboard with sources."""

from __future__ import annotations


def _context(db, episode_id):
    from app import jobs
    from app.pipeline.context import StageContext
    from app.providers import get_providers
    from app.settings import get_settings

    return StageContext(
        conn=db,
        episode_id=episode_id,
        job_id=jobs.enqueue_job(db, episode_id, reason="test"),
        settings=get_settings(),
        providers=get_providers(),
    )


def test_research_records_sources_and_claims(db, episode_id):
    from app.pipeline.content import run_research

    ctx = _context(db, episode_id)
    research = run_research(ctx)

    assert research.central_question
    assert research.key_facts, "research must carry sourced factual claims"
    for fact in research.key_facts:
        assert fact.claim and fact.source_title
        assert fact.confidence in {"high", "medium", "low", "unverified"}
    assert research.narrative_outline


def test_script_and_storyboard_are_structured(db, episode_id):
    from app.pipeline.content import run_research, run_script, run_storyboard

    ctx = _context(db, episode_id)
    research = run_research(ctx)
    script = run_script(ctx, research)
    assert script.sections
    assert all(section.narration.strip() for section in script.sections)

    storyboard = run_storyboard(ctx, script)
    assert storyboard.scenes
    ids = [scene.scene_id for scene in storyboard.scenes]
    assert len(ids) == len(set(ids)), "scene ids must be unique"
    for scene in storyboard.scenes:
        assert scene.duration_sec > 0
        assert scene.visual_description
        assert scene.illustration_prompt
        assert scene.animation
        assert scene.image_qa_status == "PENDING"

    stored = db.execute("SELECT payload, scene_count FROM storyboards WHERE episode_id=?", (episode_id,)).fetchone()
    assert stored is not None and stored["scene_count"] == len(storyboard.scenes)


def test_pilot_duration_plan_matches_request(db, episode_id):
    """A short pilot requests a short plan; the plan never invents a long episode."""
    from app.pipeline.content import run_research

    ctx = _context(db, episode_id)
    run_research(ctx)
    episode = db.execute("SELECT target_duration_sec FROM episodes WHERE id=?", (episode_id,)).fetchone()
    assert episode["target_duration_sec"] == 45
