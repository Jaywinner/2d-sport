"""Art direction constants and prompt construction.

The same palette, composition rules and character descriptions are used by every
prompt, which is what keeps a channel's illustrations visually consistent.
See ``docs/ART_DIRECTION.md`` for the human-facing version of this document.
"""

from __future__ import annotations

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
Hard rules: no text, letters, numbers, logos, crests, watermarks, signatures,
sponsor marks or flags of real organisations. No photographic realism, no 3D
renders, no gradient meshes, no drop shadows heavier than 12% opacity.
"""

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


def build_illustration_prompt(
    scene: dict[str, Any],
    *,
    feedback: str | None = None,
    attempt: int = 1,
    reference_notes: str | None = None,
) -> str:
    """Compose the full image prompt for one storyboard scene."""
    parts = [
        ART_DIRECTION,
        "",
        f"SCENE {scene.get('scene_id', '')} — {scene.get('title', '')}",
        f"STORY BEAT (what the narration says here): {scene.get('narration', '')}",
        f"VISUAL BRIEF: {scene.get('visual_description', '')}",
        f"SCENE PROMPT: {scene.get('illustration_prompt', '')}",
        f"SETTING: {scene.get('background', 'pitch')}",
    ]
    characters = scene.get("characters") or []
    if characters:
        parts.append("CHARACTERS (keep these designs consistent across scenes):")
        parts.append(character_block(characters))
    diagram = scene.get("tactical_diagram")
    if diagram:
        labels = ", ".join(diagram.get("labels", [])) if isinstance(diagram, dict) else ""
        parts.append(
            "TACTICAL DIAGRAM: draw the tactical concept directly into the illustration "
            f"(type: {diagram.get('type') if isinstance(diagram, dict) else diagram}; "
            f"concepts to show: {labels}). Use warm-yellow arrows with a consistent weight."
        )
    parts.append(
        "Deliver a single 16:9 illustration at 1920x1080, no text of any kind, ready to be "
        "animated with slow camera moves."
    )
    parts.append(
        "If the image model can only produce a square frame, keep every important element "
        "(faces, the ball, tactical labels) inside the central horizontal band and leave the "
        "top and bottom sixth free of critical detail: the frame is centre-cropped to 16:9."
    )
    if reference_notes:
        parts.append(f"CHARACTER REFERENCE NOTES: {reference_notes}")
    if feedback and attempt > 1:
        parts.append(
            "PREVIOUS ATTEMPT WAS REJECTED. Fix these problems and do not repeat the same "
            f"composition mistakes: {feedback}"
        )
    return "\n".join(parts)


def inspection_prompt(scene: dict[str, Any], art_direction: str | None = None) -> str:
    characters = scene.get("characters") or []
    return f"""You are the visual quality inspector for an illustrated football documentary.

Evaluate the attached illustration against the scene requirement below.

SCENE: {scene.get('scene_id')} — {scene.get('title')}
INTENDED MEANING: {scene.get('visual_description')}
SCENE PROMPT THAT WAS USED: {scene.get('illustration_prompt')}
EXPECTED CHARACTERS: {', '.join(characters) if characters else 'no specific recurring character'}
TACTICAL DIAGRAM REQUIRED: {'yes' if scene.get('tactical_diagram') else 'no'}

ART DIRECTION:
{art_direction or ART_DIRECTION}

Score each criterion out of the stated maximum:
scene_accuracy /25, composition /20, character_consistency /15,
illustration_quality /15, art_direction /15, technical /10.
total must equal the sum.

Mark a critical defect (which forces rejection regardless of score) for: wrong
subject, completely incorrect scene, severe anatomical defects, major character
inconsistency, unusable dimensions, watermarks, or unwanted text that damages the
composition.

Set passed=true only when total >= 90 and critical_defects is empty.
Be specific in feedback: what is wrong and what to change in the next attempt.
"""


def video_inspection_prompt(
    scene_notes: str, *, frame_count: int | None = None, columns: int = 3
) -> str:
    grid = ""
    if frame_count:
        rows = max(1, -(-frame_count // columns))
        grid = (
            f"\nThis contact sheet holds exactly {frame_count} frame(s) in a {columns}x{rows} grid, "
            "filled left to right, top to bottom. Any cell after the last frame is unused "
            "padding and must not be reported as a blank frame.\n"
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
