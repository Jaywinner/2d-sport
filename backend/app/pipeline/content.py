"""Research, script and storyboard stages.

Each stage: build prompt -> call provider -> validate against a typed schema ->
persist. Nothing downstream ever reads loosely formatted prose.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from ..art import ART_DIRECTION
from ..providers.base import ProviderError
from ..schemas import (
    RESEARCH_SCHEMA,
    SCRIPT_SCHEMA,
    STORYBOARD_SCHEMA,
    ResearchDoc,
    ScriptDoc,
    StoryboardDoc,
)
from ..security import iso
from .context import StageContext

RESEARCH_SYSTEM = """You are a football researcher and story editor for an illustrated
documentary channel. You are rigorous: you separate documented fact from tactical
analysis and opinion, you never invent statistics, quotes, match details or
transfer information, and when sources disagree you say so instead of picking the
convenient version. You write for fans who watch football but do not study tactics
professionally. Prefer official club and competition sources, governing bodies,
credible sports journalism, statistical databases and primary interviews."""

SCRIPT_SYSTEM = """You are a football documentary scriptwriter. You write narration that
sounds spoken, not read: short sentences, concrete images, no filler, no generic
commentary ("the beautiful game", "at the end of the day"), no repetition. Every
claim must already exist in the research brief you are given. You do not invent
facts. The narration is for an illustrated explainer, so you describe ideas that
can be drawn."""

STORYBOARD_SYSTEM = """You are a storyboard director for an illustrated football
documentary. You convert a script into scenes that can be illustrated as flat
vector artwork and animated with camera moves, tactical diagrams and text.
Each scene covers one idea. Narration in a scene must be a contiguous slice of the
script, and the visual must communicate the same idea as that narration."""


def _research_prompt(episode: dict[str, Any], target_scenes: int) -> str:
    return f"""Research brief for a football documentary episode.

TOPIC: {episode['topic']}
ANGLE / DESCRIPTION: {episode.get('description') or 'not specified'}
AUDIENCE: {episode.get('audience') or 'general football fans'}
TONE: {episode.get('tone') or 'informative, warm, curious'}
TARGET LENGTH: about {round(episode['target_duration_sec'] / 60)} minutes
EXTRA INSTRUCTIONS: {episode.get('extra_instructions') or 'none'}

Produce:
1. The central question the episode answers.
2. The thesis in two sentences.
3. 6-14 key factual claims, each with the source title, publisher, URL when you are
   confident it exists, publication date when known, and a confidence level.
   If you are not certain a claim is documented, mark confidence "low" and say why.
4. People, clubs, matches and statistics that matter (only those you can support).
5. Competing explanations or interpretations.
6. A timeline of the events that matter.
7. A narrative outline of {target_scenes} beats that will become scenes.
8. Open questions you could not resolve from reliable sources.

Do not pad. If a widely repeated claim is not well documented, list it under open
questions rather than presenting it as fact."""


def _script_prompt(episode: dict[str, Any], research: ResearchDoc, target_scenes: int) -> str:
    seconds = int(episode["target_duration_sec"])
    # ~2.4 spoken words per second is a realistic documentary pace.
    words = max(60, int(seconds * 2.4))
    length = f"{seconds} seconds" if seconds < 150 else f"{seconds / 60:.0f} minutes"
    return f"""Write the narration script for this episode.

TOPIC: {episode['topic']}
TARGET: {length} of narration, roughly {words} words.
AUDIENCE: {research.audience}
TONE: {episode.get('tone') or 'informative, warm, curious'}

RESEARCH BRIEF (JSON):
{research.model_dump_json(indent=2)}

Structure the script as sections in this order: opening hook, context, main
question, background, main explanation, supporting examples, counterargument or
alternative interpretation, consequences, conclusion. Aim for {target_scenes}
sections so each can become one illustrated scene.

Rules: only use facts present in the research brief; no invented quotes or
statistics; explain tactical terms the first time you use them; write for the ear."""


def _storyboard_prompt(
    episode: dict[str, Any], script: ScriptDoc, target_scenes: int
) -> str:
    return f"""Turn this narration script into an illustrated storyboard.

EPISODE: {script.title}
TOTAL DURATION: {round(episode['target_duration_sec'] / 60)} minutes
TARGET SCENE COUNT: {target_scenes} (one idea per scene, 8-30 seconds each)

SCRIPT (JSON):
{script.model_dump_json(indent=2)}

For every scene provide: scene_id (S01, S02, ...), title, the exact narration slice,
duration_sec, a visual_description an illustrator could draw, an illustration_prompt,
characters (recurring cast only: Manager, Midfielder, Analyst, Supporter), background,
animation (one of slow_push_in, slow_zoom_out, pan_left, pan_right, tactical_arrows,
label_reveal, stat_counter, formation_build, timeline_wipe), camera (same vocabulary),
on_screen_text (a plain short string such as "Juego de Posición", never an object),
tactical_diagram (with type and labels, or null), audio (a plain string of notes, never
an object), and research_refs (claims from the brief this scene relies on).

Rules: do not repeat the same static composition back to back; use tactical diagrams
whenever formations or movement are explained; keep narration slices contiguous and
summing to the whole script; no scene may contradict its narration.

ART DIRECTION for illustration prompts:
{ART_DIRECTION}"""


def run_research(ctx: StageContext) -> ResearchDoc:
    episode = ctx.episode()
    target_scenes = _target_scene_count(episode)
    ctx.enter("RESEARCHING", "Gathering and structuring the research brief")
    prompt = _research_prompt(episode, target_scenes)
    try:
        # The brief is the largest single object the pipeline asks for, and an
        # implicit budget truncated it mid-JSON on the live model.
        payload = ctx.providers.text.generate_json(
            prompt,
            schema=RESEARCH_SCHEMA,
            system=RESEARCH_SYSTEM,
            max_output_tokens=24576,
        )
    except ProviderError:
        raise
    try:
        research = ResearchDoc.model_validate(payload)
    except ValidationError as exc:
        raise ProviderError(f"Research output failed schema validation: {exc}", retryable=True) from exc

    ctx.conn.execute(
        "DELETE FROM sources WHERE episode_id=?", (ctx.episode_id,)
    )
    for fact in research.key_facts:
        ctx.conn.execute(
            """INSERT INTO sources(episode_id, claim, source_title, url, publisher,
                published_at, supporting, confidence, created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                ctx.episode_id,
                fact.claim,
                fact.source_title,
                fact.url,
                fact.publisher,
                fact.published_at,
                fact.supporting,
                fact.confidence,
                iso(),
            ),
        )
    ctx.conn.execute(
        "INSERT INTO research(episode_id, payload, created_at) VALUES(?,?,?) "
        "ON CONFLICT(episode_id) DO UPDATE SET payload=excluded.payload, created_at=excluded.created_at",
        (ctx.episode_id, research.model_dump_json(), iso()),
    )
    ctx.update_episode(
        title=script_title_or_default(episode, research), provider_mode=ctx.providers.mode
    )
    ctx.set_progress(1.0, f"{len(research.key_facts)} sourced claims")
    ctx.log(
        "Research complete",
        data={
            "claims": len(research.key_facts),
            "sources": sorted({fact.source_title for fact in research.key_facts})[:8],
        },
    )
    return research


def run_script(ctx: StageContext, research: ResearchDoc) -> ScriptDoc:
    episode = ctx.episode()
    target_scenes = _target_scene_count(episode)
    ctx.enter("SCRIPTING", f"Drafting ~{round(episode['target_duration_sec'] / 60)} minutes of narration")
    payload = ctx.providers.text.generate_json(
        _script_prompt(episode, research, target_scenes),
        schema=SCRIPT_SCHEMA,
        system=SCRIPT_SYSTEM,
        max_output_tokens=16384,
    )
    try:
        script = ScriptDoc.model_validate(payload)
    except ValidationError as exc:
        raise ProviderError(f"Script output failed schema validation: {exc}", retryable=True) from exc

    words = sum(len(section.narration.split()) for section in script.sections)
    if words == 0:
        raise ProviderError("Script contains no narration", retryable=True)
    duration = round(words / 2.6, 1)
    ctx.conn.execute(
        "INSERT INTO scripts(episode_id, payload, word_count, estimated_duration_sec, created_at) "
        "VALUES(?,?,?,?,?) ON CONFLICT(episode_id) DO UPDATE SET payload=excluded.payload, "
        "word_count=excluded.word_count, estimated_duration_sec=excluded.estimated_duration_sec",
        (ctx.episode_id, script.model_dump_json(), words, duration, iso()),
    )
    ctx.update_episode(title=script.title or episode["title"])
    ctx.set_progress(1.0, f"{words} words · ~{duration / 60:.1f} min")
    ctx.log("Script complete", data={"words": words, "estimated_sec": duration})
    return script


def run_storyboard(ctx: StageContext, script: ScriptDoc) -> StoryboardDoc:
    episode = ctx.episode()
    target_scenes = _target_scene_count(episode)
    ctx.enter("STORYBOARDING", f"Breaking the script into ~{target_scenes} scenes")
    payload = ctx.providers.text.generate_json(
        _storyboard_prompt(episode, script, target_scenes),
        schema=STORYBOARD_SCHEMA,
        system=STORYBOARD_SYSTEM,
        max_output_tokens=16384,
    )
    try:
        storyboard = StoryboardDoc.model_validate(payload)
    except ValidationError as exc:
        raise ProviderError(
            f"Storyboard output failed schema validation: {exc}", retryable=True
        ) from exc

    total = sum(scene.duration_sec for scene in storyboard.scenes)
    storyboard = storyboard.model_copy(update={"total_duration_sec": round(total, 1)})
    ctx.conn.execute(
        "INSERT INTO storyboards(episode_id, payload, scene_count, created_at) VALUES(?,?,?,?) "
        "ON CONFLICT(episode_id) DO UPDATE SET payload=excluded.payload, scene_count=excluded.scene_count",
        (ctx.episode_id, storyboard.model_dump_json(), len(storyboard.scenes), iso()),
    )
    ctx.set_progress(1.0, f"{len(storyboard.scenes)} scenes · {total / 60:.1f} min")
    ctx.log(
        "Storyboard complete",
        data={"scenes": len(storyboard.scenes), "total_sec": round(total, 1)},
    )
    return storyboard


def _target_scene_count(episode: dict[str, Any]) -> int:
    duration = float(episode.get("target_duration_sec") or 600)
    return max(3, min(32, int(round(duration / 22))))


def script_title_or_default(episode: dict[str, Any], research: ResearchDoc) -> str:
    title = episode.get("title") or ""
    if title and title != episode.get("topic"):
        return title
    return research.central_question.rstrip("?")[:120] or episode["topic"][:120]


def load_research(ctx: StageContext) -> ResearchDoc | None:
    row = ctx.conn.execute(
        "SELECT payload FROM research WHERE episode_id=?", (ctx.episode_id,)
    ).fetchone()
    return ResearchDoc.model_validate_json(row["payload"]) if row else None


def load_script(ctx: StageContext) -> ScriptDoc | None:
    row = ctx.conn.execute(
        "SELECT payload FROM scripts WHERE episode_id=?", (ctx.episode_id,)
    ).fetchone()
    return ScriptDoc.model_validate_json(row["payload"]) if row else None


def load_storyboard(ctx: StageContext) -> StoryboardDoc | None:
    row = ctx.conn.execute(
        "SELECT payload FROM storyboards WHERE episode_id=?", (ctx.episode_id,)
    ).fetchone()
    return StoryboardDoc.model_validate_json(row["payload"]) if row else None


def update_scene_qa_status(ctx: StageContext, scene_id: str, status: str) -> None:
    row = ctx.conn.execute(
        "SELECT payload FROM storyboards WHERE episode_id=?", (ctx.episode_id,)
    ).fetchone()
    if not row:
        return
    payload = json.loads(row["payload"])
    for scene in payload.get("scenes", []):
        if scene.get("scene_id") == scene_id:
            scene["image_qa_status"] = status
    ctx.conn.execute(
        "UPDATE storyboards SET payload=? WHERE episode_id=?",
        (json.dumps(payload), ctx.episode_id),
    )
