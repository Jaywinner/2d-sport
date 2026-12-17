

def test_illustration_prompt_leads_with_the_subject():
    """Diffusion models weight the opening words; the style block must not lead.

    Every scene came back as a generic football pitch because the prompt opened with
    two paragraphs of art direction, so a trophy room was drawn as a pitch.
    """
    from app.art import build_illustration_prompt

    scene = {
        "scene_id": "S02",
        "title": "The Trophy Room",
        "background": "trophy room",
        "visual_description": "Three stylised trophies against deep navy",
        "illustration_prompt": "three stylised football trophies on plinths",
    }
    prompt = build_illustration_prompt(scene)
    assert prompt.startswith("three stylised football trophies")
    assert "no text" in prompt.lower()
    assert len(prompt) < 2048


def test_minor_text_marks_deduct_but_do_not_block():
    """Flux writes a shirt number or a scribble on a chart; that is not a reason to
    discard otherwise correct artwork. A major text artifact still blocks."""
    from app.pipeline.illustrations import _normalise_inspection

    base = {
        "score": {"scene_accuracy": 24, "composition": 18, "character_consistency": 14,
                  "illustration_quality": 13, "art_direction": 13, "technical": 9},
        "critical_defects": [],
        "passed": True,
        "feedback": "good",
    }
    minor = _normalise_inspection({**base, "text_artifact_severity": "minor",
                                   "text_artifacts": "number 13 on the shirt"}, 90)
    assert minor.score.total == 91
    assert minor.passed is True

    major = _normalise_inspection({**base, "text_artifact_severity": "major",
                                   "text_artifacts": "headline across the frame"}, 90)
    assert major.passed is False
    assert any("Major text artifact" in defect for defect in major.critical_defects)
