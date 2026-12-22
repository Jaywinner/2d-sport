"""Turn a scene's narration into a cut list and a set of cue cards.

A scene is as long as its narration, which can be half a minute, and the studio has
one illustration for it. Holding that illustration for thirty seconds is what makes
an episode feel like a slideshow. Two things fix that without inventing artwork:

* **Shots.** The narration is split into sentences and each one gets a shot: a wide
  frame, a push, or a close crop of the same illustration. The picture changes when
  the sentence changes, which is when the viewer expects it to.
* **Cues.** Numbers, names and tactical terms are lifted out of the narration and
  placed at the moment the narrator says them, so the graphics follow the voice
  rather than running on a timer of their own.

Everything here is derived from text and the audio duration. No provider calls, no
randomness, so the same narration always cuts the same way.
"""

from __future__ import annotations

import re
from typing import Any

# A shot shorter than this reads as a flash; longer than this and we are back to a
# held frame. Both bounds are in seconds.
MIN_SHOT_SECONDS = 3.2
MAX_SHOT_SECONDS = 9.0

# Framings the renderer knows how to build. They are all crops of one illustration,
# so the artwork never changes, only what we are looking at.
FRAMINGS = ("wide", "push", "panel_right", "detail_a", "panel_left")

_ABBREVIATIONS = ("mr", "mrs", "dr", "st", "vs", "no", "e.g", "i.e", "fc")


def split_sentences(text: str) -> list[str]:
    """Split narration into sentences without breaking on abbreviations or decimals."""
    text = " ".join((text or "").split())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    merged: list[str] = []
    for part in parts:
        # "Mr." and "St." end a word, not a sentence. A trailing number is not a
        # decimal — "in 2008." is a full stop — so decimals need no special case here.
        if merged and merged[-1].rstrip(".!?").split()[-1].lower() in _ABBREVIATIONS:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return [part.strip() for part in merged if part.strip()]


def _group_sentences(sentences: list[str], duration: float) -> list[tuple[str, float]]:
    """Give each sentence its share of the scene, then merge the ones too short to cut to."""
    if not sentences:
        return [("", duration)]
    weights = [max(1, len(sentence)) for sentence in sentences]
    total = sum(weights)
    timed = [(s, duration * w / total) for s, w in zip(sentences, weights)]

    grouped: list[tuple[str, float]] = []
    for sentence, length in timed:
        # A sentence too short to be its own shot is carried by the shot before it,
        # otherwise the scene flickers through half-second cuts.
        if grouped and length < MIN_SHOT_SECONDS:
            text, previous = grouped[-1]
            grouped[-1] = (f"{text} {sentence}".strip(), previous + length)
        else:
            grouped.append((sentence, length))

    # A short opening sentence has no shot before it to lean on, so it joins the next.
    if len(grouped) > 1 and grouped[0][1] < MIN_SHOT_SECONDS:
        first, second = grouped[0], grouped[1]
        grouped = [(f"{first[0]} {second[0]}".strip(), first[1] + second[1])] + grouped[2:]
    return grouped


def plan_shots(narration: str, duration: float, camera: str = "slow_push_in") -> list[dict[str, Any]]:
    """A cut list for one scene: when each shot starts and how it is framed."""
    grouped = _group_sentences(split_sentences(narration), duration)

    # Very long groups are split so a single sentence cannot hold the frame for the
    # whole scene either.
    shots: list[dict[str, Any]] = []
    for text, length in grouped:
        count = 1
        while length / count > MAX_SHOT_SECONDS * 1.15:
            count += 1
        for index in range(count):
            shots.append({"text": text, "length": length / count, "index": index})

    # A scene longer than a handful of seconds gets a second shot even when its
    # narration is one sentence, otherwise it sits on a single frame.
    if len(shots) == 1 and duration >= 6.0:
        shots = [
            {"text": shots[0]["text"], "length": duration / 2, "index": 0},
            {"text": shots[0]["text"], "length": duration / 2, "index": 1},
        ]

    total = sum(shot["length"] for shot in shots) or duration
    scale = duration / total
    start = 0.0
    plan: list[dict[str, Any]] = []
    for position, shot in enumerate(shots):
        # The first shot opens wide; after that the framings alternate so no two
        # neighbouring shots are the same size.
        framing = "wide" if position == 0 else FRAMINGS[1 + (position - 1) % (len(FRAMINGS) - 1)]
        length = round(shot["length"] * scale, 3)
        plan.append(
            {
                "start_sec": round(start, 3),
                "duration_sec": length,
                "framing": framing,
                "text": shot["text"],
            }
        )
        start += length
    if plan:
        plan[-1]["duration_sec"] = round(duration - plan[-1]["start_sec"], 3)
    return plan


_NUMBER = re.compile(r"\b\d[\d,.]*\s?(?:%|per cent|million|billion|thousand|goals?|points?|games?|seasons?|years?|minutes?|seconds?)?\b")
_FORMATION = re.compile(r"\b[1-5]-[1-5](-[1-5])?\b")
_NAME = re.compile(r"\b(?:[A-Z][a-z]{2,})(?:\s+[A-Z][a-z]{2,}){1,2}\b")
_TERMS = {
    "possession": "possession",
    "pressing": "pressing",
    "press": "pressing",
    "space": "space",
    "half-space": "half-space",
    "overload": "overload",
    "counter": "counter-attack",
    "build-up": "build-up",
    "transition": "transition",
    "formation": "formation",
    "width": "width",
    "inverted": "inverted full-back",
    "offside": "offside",
    "xG": "xG",
}

_STOP_NAMES = {"The", "This", "That", "But", "And", "When", "After", "Before", "It", "They", "He", "She"}


def extract_cues(narration: str, duration: float, limit: int = 3) -> list[dict[str, Any]]:
    """Graphics worth showing, timed to the word that earns them."""
    text = narration or ""
    if not text.strip():
        return []
    found: list[dict[str, Any]] = []

    def clean(value: str) -> str:
        return value.strip().strip(".,;:!?")

    def at(match: re.Match[str]) -> float:
        return round(duration * (match.start() / max(1, len(text))), 3)

    for match in _FORMATION.finditer(text):
        found.append({"kind": "formation", "text": clean(match.group(0)), "at_sec": at(match)})
    for match in _NUMBER.finditer(text):
        value = clean(match.group(0))
        if value and not _FORMATION.match(value):
            found.append({"kind": "stat", "text": value, "at_sec": at(match)})
    for match in _NAME.finditer(text):
        name = clean(match.group(0))
        if name.split()[0] not in _STOP_NAMES:
            found.append({"kind": "name", "text": name, "at_sec": at(match)})
    lowered = text.lower()
    for term, label in _TERMS.items():
        position = lowered.find(term.lower())
        if position >= 0:
            found.append(
                {
                    "kind": "term",
                    "text": label,
                    "at_sec": round(duration * (position / max(1, len(text))), 3),
                }
            )

    # Keep the earliest, most specific cues, one of each kind where possible.
    order = {"formation": 0, "stat": 1, "name": 2, "term": 3}
    found.sort(key=lambda cue: (cue["at_sec"], order.get(cue["kind"], 9)))
    seen_kinds: set[str] = set()
    picked: list[dict[str, Any]] = []
    for cue in found:
        if cue["kind"] in seen_kinds and cue["kind"] != "term":
            continue
        seen_kinds.add(cue["kind"])
        picked.append(cue)
        if len(picked) >= limit:
            break
    return picked
