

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
        "score": {"scene_accuracy": 96, "composition": 90, "character_consistency": 93,
                  "illustration_quality": 87, "art_direction": 87, "technical": 90},
        "critical_defects": [],
        "passed": True,
        "feedback": "good",
    }
    minor = _normalise_inspection({**base, "text_artifact_severity": "minor",
                                   "text_artifacts": "number 13 on the shirt"}, 90)
    assert minor.score.total == 91.05
    assert minor.passed is True

    major = _normalise_inspection({**base, "text_artifact_severity": "major",
                                   "text_artifacts": "headline across the frame"}, 90)
    assert major.passed is False
    assert any("Major text artifact" in defect for defect in major.critical_defects)


def test_weights_are_applied_by_the_studio_not_the_model():
    """A criterion that does not apply scores 100, and the studio weighs the rest.

    Scene accuracy carries 25 percent, so a perfect scene with mediocre polish still
    clears the bar, while a model that reports its own total cannot talk its way in.
    """
    from app.pipeline.illustrations import _normalise_inspection

    inspection = _normalise_inspection(
        {
            "score": {
                "scene_accuracy": 100,
                "composition": 90,
                "character_consistency": 100,
                "illustration_quality": 90,
                "art_direction": 90,
                "technical": 100,
                "total": 12,
            },
            "critical_defects": [],
            "passed": True,
        },
        90,
    )
    assert inspection.score.total == 95.0
    assert inspection.passed is True


def test_scene_kind_never_turns_a_narrative_scene_into_a_diagram():
    from app.vector_studio import scene_kind

    narrative = {
        "title": "Press",
        "visual_description": (
            "A goalkeeper controls a backpass inside the penalty box while an "
            "opponent presses him; the shape of the team is stretched."
        ),
        "background": "penalty box",
    }
    assert scene_kind(narrative) in {"touchline", "stadium", "press", "crowd", "trophy"}


def test_scene_kind_draws_a_diagram_when_the_storyboard_asks_for_one():
    from app.vector_studio import scene_kind

    assert scene_kind({
        "visual_description": "A goalkeeper under pressure",
        "tactical_diagram": {"labels": ["third man"], "arrows": []},
    }) in {"board", "pitch"}
    assert scene_kind({
        "visual_description": "A whiteboard diagram of the build-up with arrows",
    }) == "board"


def test_a_storyboard_written_for_the_shot_library_names_its_shot():
    """The illustrator has seven shots; a storyboard that names one gets that one."""
    from app.vector_studio import scene_kind

    assert scene_kind({"background": "crowd", "visual_description": "a manager watches"}) == "crowd"
    assert scene_kind({"background": "board", "visual_description": "the build-up"}) == "board"


def test_the_prompt_does_not_forbid_what_the_illustrator_draws():
    """The studio's own prompt used to ban the label chips the studio draws.

    Inspection enforced that ban, so every diagram scene was rejected for a text
    artifact it was asked to contain. Chips and shirt numbers belong to a diagram,
    and grass is muted sage green rather than a palette violation.

    That still holds for the vector engine, which sets real type. A diffusion model
    cannot spell — it wrote "MichAAGH" for "Mudryk" — so the AI prompt asks for
    blank label spaces and the renderer sets the words over the top.
    """
    from app.art import ART_DIRECTION, build_illustration_prompt, inspection_prompt

    assert "Diagram labels" in ART_DIRECTION
    assert "muted sage" in ART_DIRECTION
    assert "no text, letters, numbers" not in ART_DIRECTION

    diagram_scene = {
        "scene_id": "S02",
        "title": "Shape",
        "background": "board",
        "visual_description": "a whiteboard of the build-up shape",
        "illustration_prompt": "a tactics board with magnets",
        "tactical_diagram": {"type": "positional shape", "labels": ["False nine"]},
    }
    prompt = build_illustration_prompt(diagram_scene)
    assert "blank" in prompt.lower()
    assert "False nine" not in prompt

    inspection = inspection_prompt(diagram_scene)
    assert "SHOT: board" in inspection
    assert "house style" in inspection
    assert "muted sage green" in inspection


def test_an_incomplete_rubric_is_re_asked_not_scored():
    """A reply with one criterion out of six used to score 95 * 0.25 = 23.75.

    The other five criteria had pydantic defaults of zero, so a model that answered
    only scene_accuracy blocked a perfectly good illustration. The rubric is now
    required in the JSON schema and an incomplete reply raises instead of scoring.
    """
    import pytest

    from app.pipeline.illustrations import _normalise_inspection
    from app.providers.base import ProviderError
    from app.schemas import IMAGE_INSPECTION_SCHEMA

    required = IMAGE_INSPECTION_SCHEMA["properties"]["score"]["required"]
    assert "scene_accuracy" in required and "technical" in required
    assert "total" not in required

    with pytest.raises(ProviderError):
        _normalise_inspection({"score": {"scene_accuracy": 95}, "passed": True}, 90)


def test_the_illustrator_and_the_writers_share_one_shot_list():
    """The offline writer invented shots the illustrator cannot draw.

    It asked for a dugout, a tunnel and a city skyline; the illustrator drew a board
    or a pitch, and inspection rejected every one of those scenes as a wrong shot.
    There is now one shot list, and both the writer and the illustrator read it.
    """
    from app.art import SHOTS
    from app.vector_studio import _SCENES

    assert set(_SCENES) == set(SHOTS)


def test_a_chip_label_never_cuts_a_word_in_half():
    from app.vector_studio import _fit

    assert _fit("WHERE THE IDEA CAME FROM") == "WHERE THE IDEA CAME"
    assert "FR" not in _fit("WHERE THE IDEA CAME FROM")
