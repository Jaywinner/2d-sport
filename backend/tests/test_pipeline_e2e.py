"""End-to-end production run: research → illustrations → narration → render → QA.

This is the slow test (a real Remotion render plus ffmpeg). Run it with:

    RUN_E2E=1 python -m pytest tests/test_pipeline_e2e.py -q

It needs node, npx, ffmpeg and ffprobe on PATH, and the remotion/ project
installed. The offline providers keep it deterministic and free.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("RUN_E2E"),
    reason="set RUN_E2E=1 to run the full render pipeline test",
)


def test_full_episode_produces_a_qad_video(db, episode_id):
    from app import jobs
    from app.pipeline.orchestrator import run_episode_pipeline

    job_id = jobs.enqueue_job(db, episode_id, reason="e2e")
    jobs.claim_next_job(db)

    result = run_episode_pipeline(db, episode_id, job_id)
    assert result["status"] in {"AWAITING_APPROVAL", "BLOCKED"}

    episode = db.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
    assert episode["status"] == "AWAITING_APPROVAL", episode["error"]
    assert episode["qa_verdict"] in {"PASS", "PASS_WITH_WARNINGS"}
    assert episode["qa_passed_at"] and episode["expires_at"]
    assert episode["video_key"] and episode["video_size"] > 100_000

    from app import assets

    video_path = assets.materialise(episode["video_key"], "/tmp")
    probe = subprocess.run(
        [
            shutil.which("ffprobe") or "ffprobe",
            "-v", "error",
            "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate",
            "-show_entries", "format=duration",
            "-of", "json",
            video_path,
        ],
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0
    import json

    info = json.loads(probe.stdout)
    streams = {stream["codec_type"]: stream for stream in info["streams"]}
    assert "video" in streams and "audio" in streams
    assert streams["video"]["width"] == 1920
    assert streams["video"]["height"] == 1080
    assert streams["video"]["r_frame_rate"] == "30/1"

    illustrations = db.execute(
        "SELECT scene_id, attempt, status FROM illustrations WHERE episode_id=? ORDER BY scene_id, attempt",
        (episode_id,),
    ).fetchall()
    assert illustrations
    by_scene: dict[str, list[str]] = {}
    for row in illustrations:
        by_scene.setdefault(row["scene_id"], []).append(row["status"])
    for scene_id, statuses in by_scene.items():
        assert any(status in {"APPROVED", "MANUAL_APPROVED"} for status in statuses), scene_id
        assert "BLOCKED" not in statuses, scene_id
    # The offline provider deliberately fails its first attempt, so at least one
    # scene must show a rejected attempt followed by an approval.
    assert any("REJECTED" in statuses for statuses in by_scene.values())

    segments = db.execute("SELECT * FROM narration_segments WHERE episode_id=?", (episode_id,)).fetchall()
    assert segments
    report = db.execute("SELECT * FROM qa_reports WHERE episode_id=?", (episode_id,)).fetchall()
    assert report
