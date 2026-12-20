"""The cut list and cue cards are derived from narration text, so they are testable."""

from app.pipeline.shots import (
    MAX_SHOT_SECONDS,
    MIN_SHOT_SECONDS,
    extract_cues,
    plan_shots,
    split_sentences,
)

NARRATION = (
    "Chelsea finished sixth in the Premier League. A new owner arrived. "
    "The club had spent a billion pounds on players. "
    "It had also changed managers four times in two seasons."
)


def test_sentences_split_without_breaking_on_abbreviations_or_decimals():
    text = "He joined in 2008. Mr Pochettino took over at 3.5 years into the project. It ended badly."
    assert split_sentences(text) == [
        "He joined in 2008.",
        "Mr Pochettino took over at 3.5 years into the project.",
        "It ended badly.",
    ]


def test_a_scene_is_cut_where_the_sentences_end():
    shots = plan_shots(NARRATION, 30.0)
    assert len(shots) > 1, "a thirty second scene must not be one held frame"
    assert shots[0]["start_sec"] == 0.0
    for shot in shots:
        assert MIN_SHOT_SECONDS <= shot["duration_sec"] <= MAX_SHOT_SECONDS * 1.15
    assert abs(sum(shot["duration_sec"] for shot in shots) - 30.0) < 0.01


def test_no_two_neighbouring_shots_use_the_same_framing():
    shots = plan_shots(NARRATION, 30.0)
    framings = [shot["framing"] for shot in shots]
    assert framings[0] == "wide"
    assert all(a != b for a, b in zip(framings, framings[1:]))


def test_a_short_scene_stays_a_single_shot():
    shots = plan_shots("A single short line.", 4.0)
    assert len(shots) == 1


def test_a_short_opening_sentence_does_not_get_its_own_flash_cut():
    shots = plan_shots("Sixth. The rest of the story is much longer than that.", 20.0)
    assert shots[0]["duration_sec"] >= MIN_SHOT_SECONDS


def test_cues_land_on_the_word_that_earns_them():
    narration = "They won it in 2012 with a 4-3-3, and the pressing never stopped."
    cues = {cue["kind"]: cue for cue in extract_cues(narration, 20.0)}
    assert cues["formation"]["text"] == "4-3-3"
    assert cues["stat"]["text"] == "2012"
    assert cues["term"]["text"] == "pressing"
    # "2012" is spoken about a quarter of the way in; the card must not appear at 0s.
    assert 3.0 < cues["stat"]["at_sec"] < 14.0


def test_cue_text_carries_no_trailing_punctuation():
    for cue in extract_cues(NARRATION, 30.0):
        assert cue["text"] == cue["text"].strip(".,;:!? ")
