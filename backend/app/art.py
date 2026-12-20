"""Art direction constants and prompt construction.

The same palette, composition rules and character descriptions are used by every
prompt, which is what keeps a channel's illustrations visually consistent.
See ``docs/ART_DIRECTION.md`` for the human-facing version of this document.
"""

from __future__ import annotations

import re

from typing import Any

PALETTE = {
    "deep_navy": "#1F3446",
    "warm_yellow": "#E1A94B",
    "cream": "#F6F3E9",
    "muted_teal": "#6FA9B8",
    "charcoal": "#2B2B2B",
    "white": "#FFFFFF",
}

ART_DIRECTION = """ART DIRECTION — editorial football illustration
Style: clean flat 2D vector illustration, editorial poster sensibility, simplified
geometry, restrained shadows, very subtle paper texture, no gradients beyond two
flat tones. Believable but stylised football people with consistent proportions:
adult figures roughly seven heads tall, rounded shoulders, simple facial features
(two dots and a short line), no rendered skin texture.
Palette (use only these, with tints): deep navy #1F3446, warm yellow #E1A94B,
cream #F6F3E9, muted teal #6FA9B8, charcoal #2B2B2B, white #FFFFFF.
Composition: one clear focal point, generous negative space in the upper third for
titles, subjects placed on thirds, horizon lines level, no busy corners.
Pitch and tactics: top-down or high three-quarter views, cream touchlines on a
muted green surface, players as flat silhouettes, arrows in warm yellow with
consistent weight.
Pitch green: grass is the one colour outside the six, drawn as muted sage
(#4C7A5A) and shaded to (#3E6A4E). Green appears only on a pitch, never on a
figure, a wall or a sky.
Diagram labels: a diagram carries short label chips and shirt numbers. That text
is part of the shot, set in the studio's type, and belongs to the diagram — it is
the only text allowed anywhere in the artwork.
Hard rules: no headline, slogan, caption, logo, crest, watermark, signature,
sponsor mark or flag of a real organisation. No photographic realism, no 3D
renders, no gradient meshes, no drop shadows heavier than 12% opacity.
"""

# The studio's whole visual vocabulary. A storyboard may name any of these and the
# illustrator draws exactly this; anything else is a shot that does not exist, which
# inspection rejects as a wrong shot. Keep this list and the illustrator's scene
# table in step — tests/test_art.py enforces that.
# Framing only. These sentences are appended to every brief, so anything that
# describes *content* collides with the scene: a scene about one dejected supporter
# on an empty pitch was told to draw "both teams in formation", and the illustrator
# obeyed the shot instead of the story.
SHOTS: dict[str, str] = {
    "touchline": "medium-wide framing along the touchline, the near pitch edge in frame",
    "stadium": "wide establishing framing across the stadium bowl",
    "crowd": "mid framing across the stand, the front rail in the foreground",
    "board": "flat top-down framing of the board",
    "pitch": "wide top-down framing of the pitch",
    "press": "medium framing across the table",
    "trophy": "centred close framing on the plinth",
}


def shot_brief(name: str) -> str:
    """One sentence describing the shot the illustrator will draw."""
    return SHOTS.get(str(name or "").strip().lower(), "")


# Words in a scene brief that name a shot, in priority order. "pitch" is last
# because almost every football sentence contains it.
_SHOT_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("touchline", ("touchline", "dugout", "sideline", "long coat", "arms folded")),
    ("press", ("press conference", "microphone", "press table", "press room")),
    ("crowd", ("crowd", "supporters", "a stand", "terrace", "banner", "flags")),
    ("trophy", ("trophy", "plinth", "confetti", "medal")),
    ("board", ("tactics board", "whiteboard", "magnet", "chalk")),
    ("pitch", ("from above", "both teams in formation", "top-down", "bird")),
)


def resolve_shot(scene: dict[str, Any]) -> str:
    """The shot a scene actually asks for, judged from its own words.

    A storyboard can name the shot "pitch" and then write a sentence about a
    manager on the touchline. The illustrator draws the shot and the inspector
    judges the sentence, so the two disagree and every attempt is rejected. The
    subject wins: it is the specific thing the narration is making.
    """
    named = str(scene.get("background") or "").strip().lower()
    subject = strip_brand_marks(
        f"{scene.get('illustration_prompt') or ''} {scene.get('visual_description') or ''}"
    ).lower()
    for shot, signals in _SHOT_SIGNALS:
        if any(signal in subject for signal in signals):
            return shot
    return named if named in SHOTS else "pitch"


def sanitise_scene(scene: dict[str, Any]) -> dict[str, Any]:
    """Rewrite one storyboard scene so its brief is drawable and internally consistent.

    Applied once when the storyboard is created, so the illustrator, the inspector
    and the dashboard all read the same clean requirement instead of each repairing
    a different copy.
    """
    prompt = strip_brand_marks(scene.get("illustration_prompt") or "")
    visual = strip_brand_marks(scene.get("visual_description") or "")
    shot = resolve_shot({**scene, "illustration_prompt": prompt, "visual_description": visual})
    fallback = shot_brief(shot)
    return {
        **scene,
        "illustration_prompt": prompt or visual or fallback,
        "visual_description": visual or prompt or fallback,
        "background": shot,
    }


def _drop_other_shots(subject: str, shot: str) -> str:
    """Drop sentences in a brief that describe a different shot than the chosen one."""
    if not subject:
        return ""
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", subject):
        text = sentence.lower()
        other = any(
            name != shot and any(signal in text for signal in signals)
            for name, signals in _SHOT_SIGNALS
        )
        if not other:
            kept.append(sentence.strip())
    return " ".join(kept).strip()


NEGATIVE_PROMPT = (
    "photograph, photorealistic, 3D render, text, letters, watermark, signature, logo, "
    "club crest, sponsor logo, extra limbs, extra fingers, deformed hands, distorted face, "
    "duplicate heads, cluttered composition, neon colours, heavy drop shadows, collage"
)

CHARACTER_ARCHETYPES: list[dict[str, str]] = [
    {
        "name": "Manager",
        "role": "Touchline coach",
        "description": (
            "Man in his early fifties, short dark hair receding at the temples, light stubble, "
            "trim build, charcoal overcoat over a navy crew-neck, dark trousers, occasionally a "
            "yellow lanyard. Reads as intense and analytical, never cartoonish."
        ),
    },
    {
        "name": "Midfielder",
        "role": "Deep-lying playmaker",
        "description": (
            "Athletic player in his mid twenties, short black hair, tall and lean, wearing a "
            "plain warm-yellow shirt with navy shorts, no club crest, no sponsor, no number."
        ),
    },
    {
        "name": "Analyst",
        "role": "Studio analyst",
        "description": (
            "Woman in her thirties, shoulder-length dark curly hair, muted-teal blazer over a "
            "cream shirt, holding a tablet, calm and precise posture."
        ),
    },
    {
        "name": "Supporter",
        "role": "Crowd representative",
        "description": (
            "Person of any age in a cream and navy scarf, seen from behind or in profile in "
            "crowd compositions, simplified silhouette, no club colours of real teams."
        ),
    },
]

CHARACTER_INDEX = {item["name"].lower(): item for item in CHARACTER_ARCHETYPES}


def character_block(names: list[str]) -> str:
    lines: list[str] = []
    for name in names:
        archetype = CHARACTER_INDEX.get(name.strip().lower())
        if archetype:
            lines.append(f"- {archetype['name']} ({archetype['role']}): {archetype['description']}")
        else:
            lines.append(f"- {name}: keep the same proportions and palette as other figures.")
    return "\n".join(lines)


# The ink plate: linework on paper with one accent, in the manner of an engraved
# editorial print. Deliberately described in terms of drawing, not filtering: a
# colour grade over flat shapes produces grey blobs, not hatching.
INK_STYLE_CLAUSE = (
    "Pen-and-ink editorial illustration: confident black linework, cross-hatching for "
    "shadow, stippling for distance, white paper left uncovered for highlights. Printed "
    "in two colours only, black ink on warm paper #ECE8DD with a single accent of red "
    "#AC2420 used sparingly on one element. No gradients, no photographic shading, no "
    "3D render. Figures are drawn, not filled: faces are suggested with a few lines. "
    "Plain solid-colour shirts with no numbers or crests. No text, no lettering, no "
    "numbers, no logos, no watermarks, no photographs."
)

STYLE_CLAUSE = (
    "Flat vector editorial illustration, bold simple shapes, thin clean outlines, "
    "restrained shadows, subtle paper texture. Palette: deep navy #1F3446, warm "
    "yellow #E1A94B, cream #F6F3E9, muted teal #6FA9B8, charcoal #2B2B2B, white. "
    "Plain solid-colour shirts with no numbers or crests. Football pitches are "
    "muted teal #6FA9B8, never grass green. No text, no lettering, no numbers, no "
    "logos, no watermarks, no photographs."
)


# A storyboard that says "a tablet showing the Clearlake Capital logo" hands the
# image model a brand mark and a word to misspell, and the studio can license
# neither. The mark is rewritten to the plain object that carries it.
# Marks the studio cannot license, and lettering an image model can only misspell.
# A diffusion model draws the thing it is told about, so naming a crest produces a
# crest with a mangled name under it. The clause that asks for one is dropped whole:
# splicing a substitute noun into the middle of a sentence produces broken English,
# which the model then illustrates literally.
_MARK_CLAUSE = re.compile(
    r"\b(?:logo|crest|badge|emblem|wordmark|watermark|insignia)s?\b", re.I
)
_QUOTED_TEXT = re.compile(r"[\"\u2018\u2019\u201c\u201d][^\"\u2018\u2019\u201c\u201d]{2,40}[\"\u2018\u2019\u201c\u201d]")
_TEXT_DEMAND = re.compile(
    r"\b(?:the\s+)?(?:words?|lettering|letter|titles?|text|headline|slogan|caption)\b", re.I
)
_CLAUSE_BREAK = re.compile(r"(?<=[.;:!?])\s+|,\s*|\s+\u2014\s+")
# "Use deep navy for the badge" survives the mark filter when the badge is gone but
# the sentence is not; the palette is carried by the style clause anyway.
_PALETTE_DIRECTIVE = re.compile(
    r"\b(?:use|using|with|and)\b[^,.;]*\bfor\b"
    r"|\b(?:deep navy|warm yellow|muted teal|cream|charcoal|white|black)\b[^,.;]*\bfor\b",
    re.I,
)
_SOFT_OPENERS = {"use", "using", "with", "and", "the", "a", "an", "in", "on", "showing"}


def strip_brand_marks(text: str) -> str:
    """Remove clauses that ask for a brand mark, a slogan or literal lettering.

    The studio cannot license a crest and cannot make a diffusion model spell, so
    anything that names one is dropped rather than rewritten. Clauses are removed
    whole so the sentences that remain still read as English.
    """
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    if not (
        _MARK_CLAUSE.search(cleaned)
        or _QUOTED_TEXT.search(cleaned)
        or _TEXT_DEMAND.search(cleaned)
    ):
        return cleaned

    clauses = [clause for clause in _CLAUSE_BREAK.split(cleaned) if clause and clause.strip()]
    kept: list[str] = []
    dropped_head = False
    for position, clause in enumerate(clauses):
        if _MARK_CLAUSE.search(clause) or _QUOTED_TEXT.search(clause) or _TEXT_DEMAND.search(clause):
            dropped_head = dropped_head or not kept
        if not clause or not clause.strip():
            continue
        if _MARK_CLAUSE.search(clause) or _QUOTED_TEXT.search(clause) or _TEXT_DEMAND.search(clause):
            continue
        if _PALETTE_DIRECTIVE.search(clause):
            continue
        kept.append(clause.strip())

    # A leading "With ..." is a modifier of the noun that was just dropped, and so
    # is a one-word remnant like "Shadowed."; both describe a thing that is gone.
    while kept and re.match(r"^(?:with|and|showing)\b", kept[0], re.I):
        kept.pop(0)
    if dropped_head:
        while kept and len(kept[0].split()) <= 2:
            kept.pop(0)

    if not kept:
        return ""
    for index in range(1, len(kept)):
        head = kept[index].split(maxsplit=1)[0].lower().strip(",.")
        if head in _SOFT_OPENERS:
            kept[index] = kept[index][0].lower() + kept[index][1:]
    joined = ", ".join(kept).rstrip(",;:")
    return joined[0].upper() + joined[1:] if joined else ""


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def style_clause(style: str | None) -> str:
    return INK_STYLE_CLAUSE if (style or "").strip().lower() == "ink" else STYLE_CLAUSE


def build_illustration_prompt(
    scene: dict[str, Any],
    *,
    feedback: str | None = None,
    attempt: int = 1,
    reference_notes: str | None = None,
    style: str | None = None,
) -> str:
    """Compose the image prompt for one scene, subject first.

    Diffusion models weight the start of a prompt and ignore document structure, so
    the earlier version — which opened with two paragraphs of art direction — drew a
    generic football pitch for every scene, including a trophy room. The subject now
    leads, style follows in one sentence, and the scene brief is clipped rather than
    pasted whole.
    """
    shot = resolve_shot(scene)
    subject = _clip(
        _drop_other_shots(
            strip_brand_marks(
                scene.get("illustration_prompt") or scene.get("visual_description")
            ),
            shot,
        ),
        420,
    )
    setting = _clip(scene.get("background"), 60)
    brief = shot_brief(shot)
    # The subject leads: a diffusion model weights the opening words and treats the
    # rest as modifiers. The shot sentence follows as the composition cue.
    parts: list[str] = []
    if subject:
        parts.append(f"{subject}.")
    if brief:
        parts.append(f"{brief[0].upper() + brief[1:]}.")

    beat = _clip(strip_brand_marks(scene.get("visual_description")), 160)
    if beat and beat.lower() not in subject.lower():
        parts.append(f"Shows: {beat}.")

    characters = scene.get("characters") or []
    if characters:
        parts.append(
            "Figures: " + ", ".join(_clip(name, 40) for name in characters) + "."
        )
    if setting:
        parts.append(f"Setting: {setting}.")

    diagram = scene.get("tactical_diagram")
    if diagram:
        # The labels are named here only to be excluded: a diffusion model asked for
        # "label chips" draws its own, and its spelling is unreliable ("MichAAGH" for
        # "Mudryk"). The renderer sets the real labels in the studio's type over the
        # top, so the artwork must arrive clean.
        kind = diagram.get("type") if isinstance(diagram, dict) else diagram
        parts.append(
            f"Top-down tactical diagram of {kind}, warm-yellow movement arrows, "
            "navy overlay grid, empty label spaces and blank marker discs."
        )

    parts.append(style_clause(style))
    parts.append(
        "Composition: wide cinematic frame, key subjects in the central horizontal band."
    )
    if diagram:
        parts.append(
            "Leave every label space blank: the names, numbers and captions are set "
            "over the artwork later, so no lettering of any kind is drawn."
        )
    if reference_notes:
        parts.append(f"Keep character designs consistent: {_clip(reference_notes, 160)}")
    if feedback and attempt > 1:
        parts.append(f"Previous attempt rejected: {_clip(feedback, 220)}")
    return " ".join(parts)


def inspection_prompt(scene: dict[str, Any], art_direction: str | None = None) -> str:
    characters = scene.get("characters") or []
    shot = resolve_shot(scene)
    requirement = strip_brand_marks(
        scene.get("illustration_prompt") or scene.get("visual_description") or ""
    )
    return f"""You are the visual quality inspector for an illustrated football documentary.

Evaluate the attached illustration against the scene requirement below.

SHOT: {shot}
SCENE: {scene.get('scene_id')} — {scene.get('title')}
INTENDED MEANING: {requirement or shot_brief(shot)}
EXPECTED CHARACTERS: {', '.join(characters) if characters else 'no specific recurring character'}
TACTICAL DIAGRAM REQUIRED: {'yes' if scene.get('tactical_diagram') else 'no'}

THE STUDIO'S SHOT LIBRARY
This studio draws a fixed set of shots: touchline (a manager in a long coat
watching from the touchline), stadium (a floodlit bowl and wide pitch), crowd (a
packed stand, a banner and flags), board (a tactical whiteboard with magnets,
arrows and label chips), pitch (the whole pitch from above with both teams in
formation), press (a manager at a press table with microphones), trophy (a cup on
a plinth with confetti). The SHOT named above is the requirement: judge scene
accuracy against that shot, and against whether the frame carries the idea the
narration is making.

The illustrator draws the artwork only. Titles, captions, stat numbers, label
ribbons, crests, sponsor names and any other lettering are added afterwards by the
renderer, and a club crest or brand mark is never drawn at all because the studio
cannot license it. Never mark a scene down for missing words, a missing crest or a
missing badge, and never ask for one to be added.

WHAT THIS HOUSE STYLE IS ALLOWED TO DO
- People are drawn from behind or at a distance, in flat vector, without a
  rendered face. An anonymous back-of-head figure standing in for a named public
  figure is the house style, not a wrong subject and not a critical defect.
- Grass is muted sage green (#4C7A5A); that is the pitch tone and not a palette
  violation. Green on anything that is not a pitch is a violation.
- A diagram carries short label chips and shirt numbers. On a diagram that text
  is intended and is not a text artifact. A headline, slogan or caption is.
- A shot shows a moment, not a likeness: "the manager watches" does not have to
  show the specific gesture the script mentions.

ART DIRECTION:
{art_direction or ART_DIRECTION}

Score every criterion as a percentage from 0 to 100. The studio applies these
weights itself: scene_accuracy 25, composition 20, character_consistency 15,
illustration_quality 15, art_direction 15, technical 10.

Score a criterion at 100 when it does not apply to the scene: a trophy room has no
characters to keep consistent, so character_consistency is 100, not 0. Do not
average across criteria you cannot judge; judge the artwork that is there.

Mark a critical defect (which forces rejection regardless of score) for: the wrong
shot entirely (a board where a crowd was named), severe anatomical defects, major
character inconsistency, unusable dimensions, watermarks, brand marks, or text that
damages the composition — a headline or slogan over the subject, legible words that
contradict the scene, a large text block covering important detail.

A club crest, sponsor wordmark, company logo or broadcast ident is a critical defect
however small it is drawn: the studio cannot license it, and the model renders the
name beside it as broken letters. Record it in critical_defects as
"brand mark: <what you see>". Never treat a crest as an incidental smudge.

Incidental marks are not critical defects: a small shirt number, faint gibberish on a
chart or a screen in the background. Report them in
text_artifacts and set text_artifact_severity to "minor" so the artwork is deducted
for, not thrown away; use "major" only when the marks are large, legible and part of
the composition, and "none" when the frame is clean. Reward what the scene asked
for: a top-down tactical diagram is meant to be a diagram, not a photograph.

WHAT THIS ARTWORK IS NOT RESPONSIBLE FOR
The animation layer draws the typography on top of this still: the on-screen
heading, captions, stat counters, score lines, timelines, ribbons and goal tallies.
The illustration is one layer, not the finished frame. So:
- A missing stat counter, caption, headline, timeline or number is not a
  scene-accuracy deduction. Judge whether the picture carries the idea.
- Numerals or letters the illustrator invented are a text artifact, scored under
  technical and art_direction and reported in text_artifacts. Never compare them
  with the script's figures and never deduct scene_accuracy because they differ.
- A diagram's shirt numbers and label chips are the house convention for marking
  players and zones, not claims about the statistics in the narration.
Judge the drawing: who is in it, what they are doing, where they are, and whether
the frame communicates the intended meaning.

Set passed=true only when total >= 90, critical_defects is empty, and
text_artifact_severity is not "major".
Be specific in feedback: what is wrong and what to change in the next attempt.
"""


def video_inspection_prompt(
    scene_notes: str,
    *,
    frame_count: int | None = None,
    columns: int = 3,
    sheet_index: int = 1,
    sheet_total: int = 1,
    scene_total: int | None = None,
) -> str:
    grid = ""
    if frame_count:
        rows = max(1, -(-frame_count // columns))
        grid = (
            f"\nThis contact sheet holds exactly {frame_count} frame(s) in a {columns}x{rows} grid, "
            "filled left to right, top to bottom. Any cell after the last frame is unused "
            "padding and must not be reported as a blank frame.\n"
        )
    if sheet_total > 1:
        grid += (
            f"\nThis is contact sheet {sheet_index} of {sheet_total}. Judge only the scenes listed "
            "below; scenes on the other sheets are inspected there. Never report a scene from "
            "another sheet as missing.\n"
        )
    if scene_total and frame_count and frame_count < scene_total and sheet_total == 1:
        grid += (
            f"\nThe episode has {scene_total} scenes and this sheet samples {frame_count} of them. "
            "A scene that is not sampled here is not missing.\n"
        )
    return f"""You are the final video quality inspector for an illustrated football documentary.

You are shown representative frames extracted from the rendered episode, in order.
{grid}
What the episode should show, scene by scene:
{scene_notes}

Check: is the intended subject visible in each frame, are illustrations correctly
placed and not clipped, is on-screen text readable and inside safe margins, is
visual continuity maintained, does the sequence match the described scenes, are
there black or broken frames, and is the composition broadcast-safe?

Return verdict FAIL if a critical problem is visible (wrong or missing content,
unreadable or clipped text, broken frame, severe artefact). Use
PASS_WITH_WARNINGS for cosmetic issues that do not block publication.
"""
