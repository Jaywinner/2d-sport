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
SHOTS: dict[str, str] = {
    "touchline": "a manager in a long coat watching from the touchline, stand and floodlit pitch behind him",
    "stadium": "a floodlit stadium bowl and a wide pitch seen from the touchline",
    "crowd": "a packed stand, a draped banner over the front rail and flags",
    "board": "a tactics board with magnets, movement arrows and label chips",
    "pitch": "the whole pitch from above with both teams in formation",
    "press": "a manager at a press-conference table with two microphones",
    "trophy": "a trophy on a plinth with confetti falling",
}


def shot_brief(name: str) -> str:
    """One sentence describing the shot the illustrator will draw."""
    return SHOTS.get(str(name or "").strip().lower(), "")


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
_MARK_WORDS = r"(?:logo|crest|badge|emblem|wordmark|watermark|headline|slogan|banner text)"
_MARK_PHRASE = re.compile(
    rf"\b(?:the\s+)?(?:[\w'&.-]+\s+){{0,3}}{_MARK_WORDS}s?\b", re.I
)
_MARK_CONTEXT = (
    (re.compile(r"\b(screen|tablet|phone|monitor|display|board|television|tv)\b", re.I), "a blank screen"),
    (re.compile(r"\b(shirt|kit|jersey|strip)\b", re.I), "a plain shirt"),
    (re.compile(r"\b(newspaper|paper|programme|program|magazine)\b", re.I), "a plain page"),
)


def strip_brand_marks(text: str) -> str:
    """Rewrite requests for logos, crests and lettering into plain objects.

    The mark is named after whatever carries it — a screen, a shirt, a page — so
    the sentence still reads as English once the brand is gone.
    """
    cleaned = text or ""
    if not _MARK_PHRASE.search(cleaned):
        return " ".join(cleaned.split())
    replacement = "a plain surface"
    for pattern, phrase in _MARK_CONTEXT:
        if pattern.search(cleaned):
            replacement = phrase
            break
    cleaned = _MARK_PHRASE.sub(replacement, cleaned)
    if replacement == "a plain shirt":
        # "a plain shirt on a blue shirt" is not a sentence.
        cleaned = re.sub(r"\s+on\s+(?:a|the)\s+[\w-]+\s+shirt", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:a|an|the)\s+(?:a|an)\b", lambda m: m.group(0).split()[0], cleaned, flags=re.I)
    cleaned = re.sub(r"\s+([.,;])", r"\1", cleaned)
    cleaned = re.sub(r"\.\s*\.", ".", cleaned)
    return " ".join(cleaned.split())


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def build_illustration_prompt(
    scene: dict[str, Any],
    *,
    feedback: str | None = None,
    attempt: int = 1,
    reference_notes: str | None = None,
) -> str:
    """Compose the image prompt for one scene, subject first.

    Diffusion models weight the start of a prompt and ignore document structure, so
    the earlier version — which opened with two paragraphs of art direction — drew a
    generic football pitch for every scene, including a trophy room. The subject now
    leads, style follows in one sentence, and the scene brief is clipped rather than
    pasted whole.
    """
    subject = _clip(
        strip_brand_marks(scene.get("illustration_prompt") or scene.get("visual_description")), 420
    )
    setting = _clip(scene.get("background"), 60)
    brief = shot_brief(scene.get("background"))
    parts = [f"{brief[0].upper() + brief[1:]}."] if brief else []
    parts.append(f"{subject}.")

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
        labels = diagram.get("labels", []) if isinstance(diagram, dict) else []
        kind = diagram.get("type") if isinstance(diagram, dict) else diagram
        shown = ", ".join(_clip(label, 30) for label in labels[:4])
        parts.append(
            f"Top-down tactical diagram of {kind}"
            + (f" ({shown})" if shown else "")
            + ", warm-yellow movement arrows, navy overlay grid."
        )

    parts.append(STYLE_CLAUSE)
    parts.append(
        "Composition: wide cinematic frame, key subjects in the central horizontal band."
    )
    if diagram:
        parts.append(
            "Short label chips and shirt numbers on the diagram are intended and belong "
            "to the shot; no other text."
        )
    if reference_notes:
        parts.append(f"Keep character designs consistent: {_clip(reference_notes, 160)}")
    if feedback and attempt > 1:
        parts.append(f"Previous attempt rejected: {_clip(feedback, 220)}")
    return " ".join(parts)


def inspection_prompt(scene: dict[str, Any], art_direction: str | None = None) -> str:
    characters = scene.get("characters") or []
    return f"""You are the visual quality inspector for an illustrated football documentary.

Evaluate the attached illustration against the scene requirement below.

SHOT: {scene.get('background') or 'not named'}
SCENE: {scene.get('scene_id')} — {scene.get('title')}
INTENDED MEANING: {scene.get('visual_description')}
SCENE PROMPT THAT WAS USED: {scene.get('illustration_prompt')}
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
