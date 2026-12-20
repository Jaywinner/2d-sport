"""An inspected picture is never paid for twice.

A job that pauses on a quota resumes the stage, and the cached image provider
returns the same bytes. Re-inspecting them costs a metered call and, because the
model is not deterministic, scored the identical artwork differently — one run
passed a scene at 90.75, the next blocked the same picture at 87.5.
"""

from __future__ import annotations

import hashlib
import json

from app.pipeline.illustrations import _reuse_inspection
from app.security import iso


class _Ctx:
    def __init__(self, conn, threshold: float = 90.0) -> None:
        self.conn = conn
        self.episode_id = "ep-1"
        self.settings = type("S", (), {"image_score_threshold": threshold})()


def _episode(conn, episode_id: str = "ep-1") -> None:
    conn.execute(
        """INSERT OR IGNORE INTO episodes(id, title, topic, status, created_at, updated_at)
           VALUES(?,?,?,?,?,?)""",
        (episode_id, "A title", "A topic", "GENERATING_IMAGES", iso(), iso()),
    )
    conn.commit()


def _row(conn, *, scene_id: str, sha: str, total: float, defects=(), feedback="fine"):
    conn.execute(
        """INSERT INTO illustrations(id, episode_id, scene_id, attempt, prompt, image_sha,
               score, breakdown, feedback, critical_defects, status, created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            f"ill-{scene_id}-{total}",
            "ep-1",
            scene_id,
            1,
            "prompt",
            sha,
            total,
            json.dumps(
                {
                    "scene_accuracy": 95,
                    "composition": 90,
                    "character_consistency": 100,
                    "illustration_quality": 90,
                    "art_direction": 90,
                    "technical": 90,
                    "total": total,
                }
            ),
            feedback,
            json.dumps(list(defects)),
            "GENERATED",
            iso(),
        ),
    )
    conn.commit()


def test_the_same_pixels_reuse_their_verdict(db):
    pixels = b"\x89PNG identical"
    sha = hashlib.sha256(pixels).hexdigest()
    _episode(db)
    _row(db, scene_id="S01", sha=sha, total=93.0, feedback="pitch reads clearly")

    verdict = _reuse_inspection(_Ctx(db), scene_id="S01", image_bytes=pixels)
    assert verdict is not None
    assert verdict.score.total == 93.0
    assert verdict.passed is True
    assert verdict.feedback == "pitch reads clearly"


def test_different_pixels_are_inspected_afresh(db):
    _episode(db)
    _row(db, scene_id="S01", sha=hashlib.sha256(b"old artwork").hexdigest(), total=93.0)
    assert _reuse_inspection(_Ctx(db), scene_id="S01", image_bytes=b"new artwork") is None


def test_a_reused_rejection_still_fails_and_keeps_its_defects(db):
    pixels = b"\x89PNG wrong shot"
    sha = hashlib.sha256(pixels).hexdigest()
    _episode(db)
    _row(db, scene_id="S02", sha=sha, total=96.0, defects=["wrong shot entirely"])

    verdict = _reuse_inspection(_Ctx(db), scene_id="S02", image_bytes=pixels)
    assert verdict.score.total == 96.0
    # a critical defect outranks the score, exactly as it does on a fresh inspection
    assert verdict.passed is False
    assert verdict.critical_defects == ["wrong shot entirely"]


def test_a_reused_verdict_is_rejudged_against_the_current_threshold(db):
    pixels = b"\x89PNG borderline"
    sha = hashlib.sha256(pixels).hexdigest()
    _episode(db)
    _row(db, scene_id="S03", sha=sha, total=91.0)

    assert _reuse_inspection(_Ctx(db, threshold=90.0), scene_id="S03", image_bytes=pixels).passed
    assert not _reuse_inspection(_Ctx(db, threshold=95.0), scene_id="S03", image_bytes=pixels).passed


def test_another_episode_is_not_consulted(db):
    pixels = b"\x89PNG shared"
    sha = hashlib.sha256(pixels).hexdigest()
    _episode(db)
    _row(db, scene_id="S01", sha=sha, total=93.0)

    other = _Ctx(db)
    other.episode_id = "ep-2"
    assert _reuse_inspection(other, scene_id="S01", image_bytes=pixels) is None
