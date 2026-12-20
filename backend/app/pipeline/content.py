"""Research, script and storyboard stages.

Each stage: build prompt -> call provider -> validate against a typed schema ->
persist. Nothing downstream ever reads loosely formatted prose.
"""

from __future__ import annotations

import re

import json
from typing import Any

from pydantic import ValidationError

from ..art import ART_DIRECTION, SHOTS, sanitise_scene
from ..providers.base import ProviderError
from ..schemas import (
    RESEARCH_SCHEMA,
    SCRIPT_SCHEMA,
    STORYBOARD_SCHEMA,
    ResearchDoc,
    ScriptDoc,
    ScriptSection,
    StoryboardDoc,
    StoryboardScene,
    TacticalDiagram,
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
    beats = (
        "hook, then the turn that answers it, then the evidence, then the payoff"
        if seconds <= 150
        else "opening hook, context, main question, background, main explanation, "
             "supporting examples, counterargument, consequences, conclusion"
    )
    return f"""Write the narration script for this episode.

TOPIC: {episode['topic']}
TARGET: {length} of narration, roughly {words} words.
AUDIENCE: {research.audience}
TONE: {episode.get('tone') or 'informative, warm, curious'}

RESEARCH BRIEF (JSON):
{research.model_dump_json(indent=2)}

Structure the script as {target_scenes} sections, in this order: {beats}.

This is one continuous piece of storytelling, not a list of facts. Each section
must pick up the idea the previous one ended on and carry it forward — use
connectives ("but", "so", "that is why", "the catch") so the narration flows as a
single voice telling a story. Every section is at least {max(12, words // max(1, target_scenes))} words
of connected prose; never a single short sentence standing alone.

Rules: only use facts present in the research brief; no invented quotes or
statistics; explain tactical terms the first time you use them; write for the ear;
no bullet points, no headings inside the narration, no stage directions."""


SHOT_LIBRARY = """
SHOT LIBRARY
The studio's illustrator draws from a fixed library of shots, so every scene must be
one of them. Set `background` to exactly one of these words and describe that shot:

""" + "\n".join(f"- {name}: {brief}" for name, brief in SHOTS.items()) + """

Describe what the shot actually shows. Never ask for a face close-up, a facial
expression, a player in mid-air, a specific branded shirt, or an object the library
does not draw; a scene that cannot be drawn from this library is rejected by
inspection and the episode stops. When the narration makes a point the library
cannot show, put the words on the diagram instead: use `board` and write the key
term into on_screen_text. Never name a club crest, sponsor, company logo or brand
mark in an illustration prompt: the illustrator draws the object, and the studio
cannot license a mark.
"""


def _storyboard_prompt(
    episode: dict[str, Any], script: ScriptDoc, target_scenes: int, *, shot_library: bool = False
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
{ART_DIRECTION}{SHOT_LIBRARY if shot_library else ''}"""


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


SECTION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["narration", "research_refs"],
    "properties": {
        "narration": {"type": "string"},
        "research_refs": {"type": "array", "items": {"type": "string"}},
    },
}

# The beat plan is owned by the pipeline, not the model. A small local model asked
# for "nine sections of connected prose" answers with nine facts; asked for one
# beat at a time, with the previous line in front of it, it writes something that
# sounds like a person carrying an argument forward.
BEATS: list[tuple[str, str]] = [
    ("hook", "Open on one concrete image or moment. No preamble, no 'in this video'."),
    ("question", "Name the question the episode answers, in plain words."),
    ("background", "Give the minimum context needed to understand the question."),
    ("explanation", "Explain the core idea. Use one tactical term at most, and explain it."),
    ("example", "Ground it in one specific match, team or player from the brief."),
    ("counterargument", "Give the strongest reason the explanation might be wrong or overstated."),
    ("consequences", "Say what follows from that tension, for teams and for how we watch."),
    ("conclusion", "Land the argument in a single memorable line."),
]


def _beat_plan(count: int) -> list[tuple[str, str]]:
    """Pick ``count`` beats, always keeping the opening, the middle and the close."""
    if count >= len(BEATS):
        return BEATS
    keep = {"hook", "question", "explanation", "example", "conclusion"}
    chosen = [beat for beat in BEATS if beat[0] in keep][:count]
    for beat in BEATS:
        if len(chosen) >= count:
            break
        if beat not in chosen:
            chosen.append(beat)
    order = [beat[0] for beat in BEATS]
    return sorted(chosen, key=lambda beat: order.index(beat[0]))


_BEAT_TITLES = {
    "hook": "Where it starts",
    "question": "The question",
    "background": "The backdrop",
    "explanation": "The idea",
    "example": "In practice",
    "counterargument": "The catch",
    "consequences": "What follows",
    "conclusion": "The verdict",
}


def _echoes(candidate: str, previous: str) -> bool:
    """True when a beat mostly repeats the one before it.

    Words shared because both lines are about the same subject are expected, so the
    comparison ignores the episode's own vocabulary and only flags a beat that
    brings nothing new.
    """
    if not previous:
        return False
    a = set(re.findall(r"[a-z']{3,}", candidate.lower()))
    b = set(re.findall(r"[a-z']{3,}", previous.lower()))
    if not a or not b:
        return False
    return len(a & b) / min(len(a), len(b)) > 0.78


def _section_prompt(
    episode: dict[str, Any],
    research: ResearchDoc,
    beat: tuple[str, str],
    so_far: str,
    fact: str,
) -> str:
    name, instruction = beat
    gist = " ".join(so_far.split()[-18:]) if so_far else ""
    carried = (
        f"WHAT HAS BEEN SAID SO FAR (a gist only — do not reuse its wording):\n...{gist}"
        if gist
        else "This is the opening line."
    )
    return f"""You write one beat of a spoken football documentary.

EPISODE: {episode['topic']}
AUDIENCE: {research.audience}
TONE: {episode.get('tone') or 'informative, warm, curious'}
THIS BEAT: {name} — {instruction}

{carried}

THE FACT THIS BEAT MUST BE ABOUT (do not use any other fact):
- {fact or 'the idea in the episode title, explained plainly'}

Write 2 or 3 sentences, 35 to 60 words, spoken by a narrator. Rules:
- Say one thing, about the fact above. Do not summarise the whole episode.
- Do not begin with "But", "So", "That is why" or "This is why".
- Do not repeat the episode title or the wording above.
- No bullet points, headings, stage directions, quotes or invented numbers.
Return JSON: {{"narration": "...", "research_refs": ["the fact you used"]}}"""


def _sectioned_script(ctx: StageContext, research: ResearchDoc) -> ScriptDoc:
    """Write the script beat by beat, each line continuing from the last."""
    episode = ctx.episode()
    plan = _beat_plan(_target_scene_count(episode))
    facts = [fact.claim for fact in research.key_facts][:12]
    sections: list[ScriptSection] = []
    previous = ""
    for index, beat in enumerate(plan):
        ctx.heartbeat()
        ctx.set_progress(
            (index + 0.5) / len(plan), f"Writing beat {index + 1} of {len(plan)} ({beat[0]})"
        )
        fact = facts[index % len(facts)] if facts else ""
        text = ""
        best = ""
        for attempt in range(3):
            payload = ctx.providers.text.generate_json(
                _section_prompt(episode, research, beat, previous, fact),
                schema=SECTION_SCHEMA,
                system=SCRIPT_SYSTEM,
                max_output_tokens=1024,
            )
            candidate = str(payload.get("narration") or "").strip()
            if not candidate:
                continue
            if len(candidate.split()) > len(best.split()):
                best = candidate
            if len(candidate.split()) >= 28 and not _echoes(candidate, previous):
                text = candidate
                break
            # A headline instead of prose, or the same sentence with a new first
            # word: move to the next fact and ask again.
            fact = facts[(index + attempt + 1) % len(facts)] if facts else fact
        if not text:
            # Never drop a beat: a shorter or slightly repetitive line still beats
            # a hole in the story, and the storyboard needs one section per scene.
            text = best
        if not text:
            continue
        # The model likes to open with an ellipsis or a stray comma, which a
        # narrator then reads as a pause.
        text = re.sub(r"^[\s.…,;:\-–—]+", "", text).strip()
        if text:
            text = text[0].upper() + text[1:]
        if not text:
            continue
        sections.append(
            ScriptSection(
                heading=_BEAT_TITLES.get(beat[0], beat[0].replace("_", " ").title()),
                kind="explanation" if beat[0] not in _SCRIPT_KINDS else beat[0],
                narration=text,
                research_refs=[str(ref)[:200] for ref in (payload.get("research_refs") or [])][:4],
            )
        )
        previous = text
    if not sections:
        raise ProviderError("Sectioned script produced no narration", retryable=True)
    title = episode.get("title") or episode["topic"]
    return ScriptDoc(
        title=title,
        hook=sections[0].narration,
        sections=sections,
        estimated_duration_sec=0,
        word_count=0,
    )


_SCRIPT_KINDS = {
    "hook", "context", "question", "background", "explanation", "example",
    "counterargument", "consequences", "conclusion",
}


def run_script(ctx: StageContext, research: ResearchDoc) -> ScriptDoc:
    episode = ctx.episode()
    target_scenes = _target_scene_count(episode)
    ctx.enter("SCRIPTING", f"Drafting ~{round(episode['target_duration_sec'] / 60)} minutes of narration")
    if ctx.providers.text.name == "local-llama":
        # A 3B model cannot hold a whole script in one JSON reply: asked for every
        # section at once it returns one short fact per section. Beat by beat, with
        # the previous line in the prompt, it writes continuous narration.
        script = _sectioned_script(ctx, research)
    else:
        payload = ctx.providers.text.generate_json(
            _script_prompt(episode, research, target_scenes),
            schema=SCRIPT_SCHEMA,
            system=SCRIPT_SYSTEM,
            max_output_tokens=16384,
        )
        try:
            script = ScriptDoc.model_validate(payload)
        except ValidationError as exc:
            raise ProviderError(
                f"Script output failed schema validation: {exc}", retryable=True
            ) from exc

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


_VISUAL_CUES = {
    "hook": ("touchline", "slow_push_in", "a manager alone on the touchline, stadium behind him"),
    "question": ("crowd", "pan_right", "a wall of supporters in the stands"),
    "background": ("stadium", "pan_left", "a floodlit stadium seen from the touchline"),
    "explanation": ("board", "label_reveal", "a tactics board with magnets and arrows"),
    "example": ("pitch", "tactical_arrows", "players spread across the pitch in five lanes"),
    "counterargument": ("press", "slow_zoom_out", "a manager at a press desk under the lights"),
    "consequences": ("pitch", "formation_build", "a formation shifting as the ball moves"),
    "conclusion": ("trophy", "slow_push_in", "a trophy on a plinth with confetti in the air"),
}


_STOP_LABELS = {"The", "But", "So", "That", "It", "This", "And", "A", "In", "When", "If", "Why"}


def _proper_nouns(text: str) -> list[str]:
    """Capitalised names in a line: used for character references and on-screen labels."""
    found: list[str] = []
    for match in re.finditer(r"\b([A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})*)\b", text):
        words = [w for w in match.group(1).split() if w not in _STOP_LABELS]
        phrase = " ".join(words)
        if phrase and phrase not in found:
            found.append(phrase)
    return found


def _storyboard_from_sections(ctx: StageContext, script: ScriptDoc) -> StoryboardDoc:
    """Build the storyboard from the script's own beats, without asking a model.

    A small model asked to slice a script into scenes repeats a line and drops
    another, which shows up as the same narration twice and a scene with none of
    the argument in it. The script already knows its beats, so the scenes are
    assembled from it: one section per scene, narration verbatim, and a visual cue
    chosen from the beat type.
    """
    episode = ctx.episode()
    scenes: list[StoryboardScene] = []
    for index, section in enumerate(script.sections):
        kind = section.kind if section.kind in _VISUAL_CUES else "explanation"
        background, animation, visual = _VISUAL_CUES[kind]
        words = len(section.narration.split())
        scenes.append(
            StoryboardScene(
                scene_id=f"S{index + 1:02d}",
                title=section.heading,
                narration=section.narration,
                duration_sec=round(max(4.0, words / 2.4), 1),
                visual_description=visual,
                illustration_prompt=(
                    f"Flat vector editorial illustration: {visual}. Palette navy #1F3446, "
                    "warm yellow #E1A94B, cream #F6F3E9, muted teal #6FA9B8."
                ),
                characters=(
                    _proper_nouns(f"{episode['topic']} {section.narration}")[:2]
                    if kind in {"hook", "counterargument", "example"}
                    else []
                ),
                background=background,
                animation=animation,
                camera=animation,
                on_screen_text=(
                    _proper_nouns(section.narration)[0][:28]
                    if _proper_nouns(section.narration)
                    else None
                ),
                tactical_diagram=(
                    TacticalDiagram(type="positional shape", labels=["False nine", "Pivot"])
                    if kind == "explanation"
                    else None
                ),
                audio="narration only",
                research_refs=section.research_refs,
            )
        )
    return StoryboardDoc(
        title=script.title,
        scenes=scenes,
        total_duration_sec=round(sum(scene.duration_sec for scene in scenes), 1),
    )


def run_storyboard(ctx: StageContext, script: ScriptDoc) -> StoryboardDoc:
    episode = ctx.episode()
    target_scenes = _target_scene_count(episode)
    ctx.enter("STORYBOARDING", f"Breaking the script into ~{target_scenes} scenes")
    if ctx.providers.text.name == "local-llama":
        storyboard = _storyboard_from_sections(ctx, script)
    else:
        payload = ctx.providers.text.generate_json(
            _storyboard_prompt(
                episode,
                script,
                target_scenes,
                shot_library=getattr(ctx.providers.image, "name", "") == "vector-studio",
            ),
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

    cleaned = [sanitise_scene(scene.model_dump()) for scene in storyboard.scenes]
    repaired = sum(
        1
        for before, after in zip(storyboard.scenes, cleaned)
        if before.illustration_prompt != after["illustration_prompt"]
        or before.background != after["background"]
    )
    storyboard = storyboard.model_copy(
        update={"scenes": [StoryboardScene.model_validate(scene) for scene in cleaned]}
    )
    if repaired:
        # The text model writes crests, slogans and text into briefs however firmly
        # the prompt forbids it; the repair is recorded rather than hidden.
        ctx.log(
            f"Repaired {repaired} scene brief(s): removed brand marks or aligned the shot",
            data={"repaired": repaired},
        )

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
    # ~22 s per scene for a full episode, but a short test still needs enough beats
    # to tell a story rather than state three facts.
    return max(5, min(32, int(round(duration / 22))))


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
