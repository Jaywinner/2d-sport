"""A model's slip in presentation must not discard a finished stage.

Gemini answered ``"supporting": true`` where the schema asked for a sentence, and
the whole research pass was thrown away with a pydantic type error. These tests pin
the leniency that now applies, and the checks that must still fail.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas import ImageInspection, ResearchDoc, ScriptDoc, StoryboardDoc


def _research(**overrides):
    payload = {
        "central_question": "Why does everyone want to play like Pep Guardiola?",
        "audience": "football fans",
        "thesis": "Positional play is a constraint system, not a formation.",
        "key_facts": [
            {
                "claim": "Guardiola won the treble with Manchester City in 2023.",
                "source_title": "UEFA",
                "url": "https://www.uefa.com/",
                "supporting": True,
                "confidence": "high",
            }
        ],
    }
    payload.update(overrides)
    return payload


def test_a_boolean_in_a_text_field_is_flattened_not_fatal():
    doc = ResearchDoc.model_validate(_research())
    assert doc.key_facts[0].supporting == "true"


def test_numbers_lists_and_nested_objects_become_readable_text():
    doc = ResearchDoc.model_validate(
        _research(
            key_facts=[
                {
                    "claim": "City averaged 60% possession across the season.",
                    "source_title": "Opta",
                    "supporting": ["match reports", "season averages"],
                    "confidence": "High",
                },
                {
                    "claim": "The press was described as organised chaos.",
                    "source_title": "The Athletic",
                    "supporting": {"quote": "organised chaos", "page": 12},
                    "confidence": "moderate",
                },
            ]
        )
    )
    assert doc.key_facts[0].supporting == "match reports · season averages"
    assert "organised chaos" in doc.key_facts[1].supporting
    assert doc.key_facts[0].confidence == "high"
    assert doc.key_facts[1].confidence == "medium"


def test_an_invented_confidence_label_is_downgraded_not_defaulted():
    """Unknown must not become "medium", which reads as though it was checked."""
    doc = ResearchDoc.model_validate(
        _research(
            key_facts=[
                {
                    "claim": "Everyone copied the idea eventually.",
                    "source_title": "Blog",
                    "supporting": "asserted",
                    "confidence": "very likely",
                }
            ]
        )
    )
    assert doc.key_facts[0].confidence == "unverified"


def test_a_single_string_where_a_list_was_asked_for_is_wrapped():
    doc = ResearchDoc.model_validate(_research(people="Pep Guardiola", clubs=None))
    assert doc.people == ["Pep Guardiola"]
    assert doc.clubs == []


def test_the_checks_that_protect_production_still_fail():
    with pytest.raises(ValidationError):
        ResearchDoc.model_validate(
            _research(key_facts=[{"claim": "no", "source_title": "BBC"}])
        )

    with pytest.raises(ValidationError):
        StoryboardDoc.model_validate(
            {
                "scenes": [
                    {
                        "scene_id": "S1",
                        "title": "One",
                        "narration": "A long enough narration line for the scene.",
                        "duration_sec": 5,
                        "visual_description": "pitch",
                        "illustration_prompt": "pitch",
                    },
                    {
                        "scene_id": "S1",
                        "title": "Two",
                        "narration": "Another long enough narration line here.",
                        "duration_sec": 5,
                        "visual_description": "pitch",
                        "illustration_prompt": "pitch",
                    },
                ],
                "total_duration_sec": 10,
            }
        )


def test_script_and_inspection_models_accept_the_same_slips():
    script = ScriptDoc.model_validate(
        {
            "title": "The Idea",
            "hook": "A single idea reshaped a decade.",
            "estimated_duration_sec": 30,
            "word_count": 70,
            "sections": [
                {
                    "heading": "Context",
                    "kind": "context",
                    "narration": "The idea arrived in Barcelona in 2008 and spread from there.",
                    "research_refs": "UEFA",
                }
            ],
        }
    )
    assert script.sections[0].research_refs == ["UEFA"]

    inspection = ImageInspection.model_validate(
        {
            "score": {
                "scene_accuracy": 25,
                "visual_composition": 20,
                "character_consistency": 15,
                "illustration_quality": 15,
                "art_direction_consistency": 15,
                "technical_suitability": 10,
            },
            "feedback": True,
        }
    )
    assert inspection.feedback == "true"


def test_the_research_stage_survives_a_boolean_supporting_field(db, episode_id, monkeypatch):
    """The reported failure, replayed through the real stage.

    The live run died here with "Research output failed schema validation ...
    supporting Input should be a valid string", so the fix is checked at the level
    the user saw it, not only on the model.
    """
    from app import jobs
    from app.pipeline.context import StageContext
    from app.pipeline.content import run_research
    from app.providers import get_providers
    from app.settings import get_settings

    class _Text:
        name = "stub"
        simulated = False

        def generate_json(
            self, prompt, schema=None, system=None, model=None, max_output_tokens=None
        ):
            return {
                "central_question": "Why does everyone want to play like Pep Guardiola?",
                "audience": "football fans",
                "thesis": "Positional play constrains where players may stand.",
                "key_facts": [
                    {
                        "claim": "Guardiola's Barcelona won the 2009 Champions League.",
                        "source_title": "UEFA",
                        "url": "https://www.uefa.com/",
                        "supporting": True,
                        "confidence": "high",
                    }
                ],
                "people": ["Pep Guardiola"],
                "narrative_outline": ["Hook", "Context", "Explanation"],
            }

    providers = get_providers()
    monkeypatch.setattr(providers, "text", _Text())

    ctx = StageContext(
        conn=db,
        episode_id=episode_id,
        job_id=jobs.enqueue_job(db, episode_id, reason="test"),
        settings=get_settings(),
        providers=providers,
    )
    research = run_research(ctx)

    assert research.key_facts[0].supporting == "true"
    stored = db.execute(
        "SELECT supporting, confidence FROM sources WHERE episode_id=?", (episode_id,)
    ).fetchone()
    assert stored["supporting"] == "true"
    assert stored["confidence"] == "high"


def test_a_section_kind_in_the_models_own_words_is_mapped():
    """A small model writes "turn" and "evidence"; the schema allows neither."""
    from app.schemas import ScriptSection, normalise_section_kind

    assert normalise_section_kind("turn") == "explanation"
    assert normalise_section_kind("evidence") == "example"
    assert normalise_section_kind("Counter-Argument") == "counterargument"
    assert normalise_section_kind("examples") == "example"
    assert normalise_section_kind("  Hook ") == "hook"
    # an unknown word keeps the field default rather than failing the script
    assert normalise_section_kind("payoff") == "explanation"
    assert normalise_section_kind(None) == "explanation"

    section = ScriptSection(heading="The pivot", kind="turn", narration="x" * 30)
    assert section.kind == "explanation"


def test_a_script_with_invented_kinds_still_validates():
    from app.schemas import ScriptDoc

    doc = ScriptDoc.model_validate(
        {
            "title": "A story",
            "hook": "It started with a rumour.",
            "estimated_duration_sec": 120,
            "word_count": 300,
            "sections": [
                {"heading": "Opening", "kind": "turn", "narration": "The club changed hands."},
                {"heading": "Proof", "kind": "evidence", "narration": "The accounts showed it."},
            ],
        }
    )
    assert [s.kind for s in doc.sections] == ["explanation", "example"]
