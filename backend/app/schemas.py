"""Validated production schemas.

The storyboard is the production source of truth, so it is a typed schema rather
than prose. Provider JSON is parsed into these models before it is stored; a
provider that returns a malformed storyboard fails the stage instead of producing
a broken video.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class SourceClaim(BaseModel):
    claim: str = Field(min_length=5)
    source_title: str = Field(min_length=2)
    url: str | None = None
    publisher: str | None = None
    published_at: str | None = None
    supporting: str | None = None
    confidence: Literal["high", "medium", "low", "unverified"] = "medium"


class ResearchDoc(BaseModel):
    central_question: str
    audience: str
    thesis: str
    key_facts: list[SourceClaim] = Field(default_factory=list)
    people: list[str] = Field(default_factory=list)
    clubs: list[str] = Field(default_factory=list)
    matches: list[str] = Field(default_factory=list)
    statistics: list[str] = Field(default_factory=list)
    competing_views: list[str] = Field(default_factory=list)
    timeline: list[str] = Field(default_factory=list)
    narrative_outline: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    dry_run: bool = False
    notice: str | None = None


class ScriptSection(BaseModel):
    heading: str
    kind: Literal[
        "hook", "context", "question", "background", "explanation", "example",
        "counterargument", "consequences", "conclusion",
    ] = "explanation"
    narration: str = Field(min_length=20)
    research_refs: list[str] = Field(default_factory=list)


class ScriptDoc(BaseModel):
    title: str
    hook: str
    sections: list[ScriptSection] = Field(min_length=1)
    estimated_duration_sec: float
    word_count: int
    dry_run: bool = False
    notice: str | None = None


class TacticalDiagram(BaseModel):
    type: str
    labels: list[str] = Field(default_factory=list)


_LABEL_KEYS = {"title", "heading", "headline", "text", "label", "caption", "subtext", "subtitle", "value"}


def flatten_text(value: Any) -> Any:
    """Coerce a model's richer-than-asked structure into the string we asked for.

    Models routinely answer "on_screen_text" with ``{"heading": ..., "subtext": ...}``
    even when the schema says string, and that is a reasonable thing to write. It is
    not worth failing a storyboard over: the fields are production notes, so the
    structure is flattened into readable text and the scene keeps going.
    """
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return " · ".join(part for part in (flatten_text(item) for item in value) if part)
    if isinstance(value, dict):
        labelled = [flatten_text(item) for key, item in value.items() if str(key).lower() in _LABEL_KEYS]
        if labelled and len(labelled) == len(value):
            return " · ".join(part for part in labelled if part)
        return " · ".join(
            f"{key}: {flatten_text(item)}" for key, item in value.items() if flatten_text(item)
        )
    return str(value)


class StoryboardScene(BaseModel):
    scene_id: str
    title: str
    narration: str = Field(min_length=10)
    duration_sec: float = Field(gt=1, le=90)
    visual_description: str
    illustration_prompt: str
    characters: list[str] = Field(default_factory=list)
    background: str = "pitch"
    animation: str = "slow_push_in"
    camera: str = "slow_push_in"
    on_screen_text: str | None = None
    tactical_diagram: TacticalDiagram | None = None
    audio: str | None = None
    research_refs: list[str] = Field(default_factory=list)
    image_qa_status: str = "PENDING"

    @field_validator(
        "title",
        "narration",
        "visual_description",
        "illustration_prompt",
        "background",
        "animation",
        "camera",
        "on_screen_text",
        "audio",
        mode="before",
    )
    @classmethod
    def _text_fields(cls, value: Any) -> Any:
        return flatten_text(value)

    @field_validator("characters", "research_refs", mode="before")
    @classmethod
    def _text_lists(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return list(value.values())
        return value

    @field_validator("scene_id")
    @classmethod
    def _scene_id_shape(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("scene_id is required")
        return cleaned


class StoryboardDoc(BaseModel):
    scenes: list[StoryboardScene] = Field(min_length=1, max_length=40)
    total_duration_sec: float
    dry_run: bool = False
    notice: str | None = None

    @field_validator("scenes")
    @classmethod
    def _unique_scene_ids(cls, scenes: list[StoryboardScene]) -> list[StoryboardScene]:
        ids = [scene.scene_id for scene in scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("scene_id values must be unique")
        return scenes


class ImageScore(BaseModel):
    """Every criterion is a percentage, so a model cannot mix up the scales.

    The earlier rubric asked for 25/20/15/15/15/10 points per criterion. Models
    routinely answered on their own scale, and gave zero to criteria that did not
    apply to the scene — a trophy room has no characters to keep consistent — which
    scored good artwork at 22/100. Percentages plus explicit weights remove both
    failure modes, and the weights are applied here rather than trusted from the reply.
    """

    scene_accuracy: float = Field(0, description="0-100 percent, weight 25")
    composition: float = Field(0, description="0-100 percent, weight 20")
    character_consistency: float = Field(0, description="0-100 percent, weight 15")
    illustration_quality: float = Field(0, description="0-100 percent, weight 15")
    art_direction: float = Field(0, description="0-100 percent, weight 15")
    technical: float = Field(0, description="0-100 percent, weight 10")
    total: float = 0


class ImageInspection(BaseModel):
    score: ImageScore
    critical_defects: list[str] = Field(default_factory=list)
    # Not every stray mark is fatal. A jersey number or a scribble on a chart is a
    # deduction; a watermark or a headline over the subject's face is not.
    text_artifacts: str = ""
    text_artifact_severity: Literal["none", "minor", "major"] = "none"
    passed: bool = False
    feedback: str = ""
    summary: str = ""
    inspector: str | None = None
    observed: dict[str, Any] = Field(default_factory=dict)
    simulated: bool = False


class VideoCheck(BaseModel):
    name: str
    status: Literal["pass", "warn", "fail"]
    detail: str


class VideoInspection(BaseModel):
    verdict: Literal["PASS", "PASS_WITH_WARNINGS", "FAIL"]
    score: float = 0
    checks: list[VideoCheck] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    summary: str = ""
    inspector: str | None = None


# --- JSON Schemas handed to the model ----------------------------------------

def json_schema(model: type[BaseModel], title: str) -> dict[str, Any]:
    schema = model.model_json_schema()
    schema["title"] = title
    schema.pop("$defs", None)
    _inline_defs(schema, model.model_json_schema().get("$defs", {}))
    return schema


def _inline_defs(node: Any, defs: dict[str, Any]) -> None:
    """Gemini structured output prefers self-contained schemas."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.split("/")[-1]
            resolved = defs.get(name, {})
            node.pop("$ref", None)
            node.update(resolved)
        for value in list(node.values()):
            _inline_defs(value, defs)
    elif isinstance(node, list):
        for item in node:
            _inline_defs(item, defs)


RESEARCH_SCHEMA = json_schema(ResearchDoc, "Research")
SCRIPT_SCHEMA = json_schema(ScriptDoc, "Script")
STORYBOARD_SCHEMA = json_schema(StoryboardDoc, "Storyboard")
IMAGE_INSPECTION_SCHEMA = json_schema(ImageInspection, "ImageInspection")


def _require_every_criterion(schema: dict[str, Any]) -> dict[str, Any]:
    """A criterion with a default is optional in the JSON schema, so a model may
    answer only the one it feels sure about. The other five then default to zero and
    a good illustration scores 95 * 0.25 = 23.75. Every criterion is required.
    """
    score = (schema.get("properties") or {}).get("score") or {}
    criteria = [name for name in (score.get("properties") or {}) if name != "total"]
    score["required"] = criteria
    return schema


_require_every_criterion(IMAGE_INSPECTION_SCHEMA)
VIDEO_INSPECTION_SCHEMA = json_schema(VideoInspection, "VideoInspection")
