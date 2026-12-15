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
    scene_accuracy: float = 0
    composition: float = 0
    character_consistency: float = 0
    illustration_quality: float = 0
    art_direction: float = 0
    technical: float = 0
    total: float = 0


class ImageInspection(BaseModel):
    score: ImageScore
    critical_defects: list[str] = Field(default_factory=list)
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
VIDEO_INSPECTION_SCHEMA = json_schema(VideoInspection, "VideoInspection")
