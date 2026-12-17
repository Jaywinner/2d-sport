"""Offline providers: a real, deterministic pipeline that calls no external service.

Purpose: exercise and test the whole production pipeline (prompt building, image
inspection, scoring, regeneration, narration, animation, rendering, video QA)
without API keys, without network access and without spending quota.

Honesty rules enforced here:

* every asset is tagged ``provider=offline`` and ``simulated=True``;
* the research/script/storyboard output is explicitly marked as a dry-run fixture
  and contains no invented facts presented as researched facts;
* the inspector evaluates real pixel statistics plus the renderer's own manifest
  and says so in its feedback.

This provider is never used implicitly. It is selected with ``PROVIDER_MODE=offline``
and the dashboard shows a DRY RUN banner for every episode produced with it.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from .base import (
    GeneratedAudio,
    GeneratedImage,
    ImageProvider,
    ProviderUnavailable,
    TextProvider,
    TTSProvider,
    VisionProvider,
)
from ..offline_art import ArtSpec, motif_from_text, render

DRY_RUN_BANNER = "OFFLINE DRY RUN — no external AI service was called"


def _seed(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


_FILLER_BEATS: tuple[tuple[str, str, str], ...] = (
    (
        "Where the idea came from",
        "background",
        "The dry run keeps the shape of a real episode: a question, the context behind it, "
        "the explanation itself, an example, and the counterargument that keeps it honest. "
        "Only the research is simulated.",
    ),
    (
        "How the explanation is built",
        "explanation",
        "Each claim in a real episode carries a source. Here the studio records the structure "
        "it would use, so the review screen shows exactly where a sourced fact would sit.",
    ),
    (
        "A worked example",
        "example",
        "A worked example would put one player, one pass and one movement on screen, then "
        "animate the run so the sentence and the picture say the same thing.",
    ),
    (
        "The counterargument",
        "counterargument",
        "Good football writing admits what it cannot prove. The dry run leaves that slot open "
        "so the live research pass can fill it with a competing explanation.",
    ),
    (
        "What it changes",
        "consequences",
        "If the argument holds, it changes how you watch the next match: where the space is, "
        "who creates it, and why the same idea fails at a smaller club.",
    ),
)


def _requested_words(prompt: str) -> int:
    match = re.search(r"roughly\s+(\d+)\s+words", prompt)
    return int(match.group(1)) if match else 150


def _script_from_prompt(prompt: str) -> dict[str, Any] | None:
    """Pull the script JSON out of a storyboard prompt."""
    marker = "SCRIPT (JSON):"
    start = prompt.find(marker)
    if start == -1:
        return None
    body = prompt[start + len(marker):]
    end = body.find("\n\nFor every scene")
    if end != -1:
        body = body[:end]
    try:
        parsed = json.loads(body.strip())
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


class OfflineTextProvider(TextProvider):
    name = "offline-template"
    metered = False

    def generate_text(
        self,
        prompt: str,
        *,
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> str:
        return f"{DRY_RUN_BANNER}\n\n{prompt[:400]}"

    def generate_json(
        self,
        prompt: str,
        *,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        title = (schema.get("title") or "").lower()
        if "research" in title:
            return self._research(prompt)
        if "script" in title:
            return self._script(prompt)
        if "storyboard" in title:
            return self._storyboard(prompt)
        return {}

    # -- fixtures -------------------------------------------------------------
    @staticmethod
    def _topic(prompt: str) -> str:
        match = re.search(r"TOPIC:\s*(.+)", prompt)
        if match:
            return match.group(1).strip().splitlines()[0][:200]
        return "an untitled football story"

    def _research(self, prompt: str) -> dict[str, Any]:
        topic = self._topic(prompt)
        return {
            "central_question": f"Why does {topic} matter?",
            "audience": "Football fans who watch regularly but do not study tactics deeply.",
            "thesis": (
                "Dry-run fixture: no research was performed. The pipeline is being tested "
                "end to end without external AI services."
            ),
            "key_facts": [
                {
                    "claim": f"Dry-run fixture for the topic: {topic}.",
                    "source_title": "Offline pipeline fixture",
                    "url": None,
                    "publisher": "Football Story Studio (offline provider)",
                    "published_at": None,
                    "supporting": "Placeholder claim used to exercise structured validation.",
                    "confidence": "unverified",
                }
            ],
            "people": ["Fixture Person A"],
            "clubs": ["Fixture Club"],
            "matches": [],
            "statistics": [],
            "competing_views": [
                "Dry-run fixture: competing interpretations are not researched in offline mode."
            ],
            "timeline": [],
            "narrative_outline": [
                "State that this is a production dry run.",
                "Show one illustrated pitch scene.",
                "Close with the approval step.",
            ],
            "open_questions": ["Run with PROVIDER_MODE=gemini to perform real research."],
            "dry_run": True,
            "notice": DRY_RUN_BANNER,
        }

    def _script(self, prompt: str) -> dict[str, Any]:
        topic = self._topic(prompt)
        sections = [
            {
                "heading": "Opening",
                "kind": "hook",
                "narration": (
                    f"Pilot production test: {topic}. This is a dry run of the studio pipeline, "
                    "not a finished film."
                ),
                "research_refs": [],
            },
            {
                "heading": "What the pipeline does",
                "kind": "explanation",
                "narration": (
                    "Every scene is illustrated, inspected, scored, and regenerated when it fails "
                    "the quality bar. Nothing enters the video without passing that gate."
                ),
                "research_refs": [],
            },
            {
                "heading": "Close",
                "kind": "conclusion",
                "narration": (
                    "Narration, animation, rendering and inspection all ran on this machine. "
                    "Approve the test, then switch on live research for the full episode."
                ),
                "research_refs": [],
            },
        ]
        # Match the requested length so a dry run rehearses real pacing: the
        # prompt states the word budget, and we add explanatory beats until the
        # script is roughly that long.
        requested = _requested_words(prompt)
        pool = list(_FILLER_BEATS)
        while (
            sum(len(section["narration"].split()) for section in sections) < requested
            and len(sections) < 14
            and pool
        ):
            heading, kind, narration = pool.pop(0)
            sections.insert(-1, {"heading": heading, "kind": kind, "narration": narration, "research_refs": []})

        words = sum(len(section["narration"].split()) for section in sections)
        return {
            "title": f"{topic} (dry run)",
            "hook": sections[0]["narration"],
            "sections": sections,
            "estimated_duration_sec": round(words / 2.6, 1),
            "word_count": words,
            "dry_run": True,
            "notice": DRY_RUN_BANNER,
        }

    def _storyboard(self, prompt: str) -> dict[str, Any]:
        script = _script_from_prompt(prompt)
        if script and script.get("sections"):
            return self._storyboard_from_script(script)
        scenes = [
            {
                "scene_id": "S01",
                "title": "Establishing the question",
                "narration": (
                    "Pilot production test. This is a dry run of the studio pipeline, "
                    "not a finished film."
                ),
                "duration_sec": 11,
                "visual_description": (
                    "Wide editorial view of a floodlit stadium at dusk, simplified stands, "
                    "one team warming up on the pitch."
                ),
                "illustration_prompt": "Wide flat-vector stadium at dusk with a simplified pitch and crowd.",
                "characters": [],
                "background": "stadium",
                "animation": "slow_push_in",
                "camera": "slow_push_in",
                "on_screen_text": "PRODUCTION TEST",
                "tactical_diagram": None,
                "audio": "Narration only; low room tone bed.",
                "research_refs": [],
                "image_qa_status": "PENDING",
            },
            {
                "scene_id": "S02",
                "title": "The pitch as a stage",
                "narration": (
                    "Every scene is illustrated, inspected, scored, and regenerated when it fails "
                    "the quality bar."
                ),
                "duration_sec": 12,
                "visual_description": (
                    "Illustrated pitch seen from above, both teams in shape, one team holding a "
                    "compact block and the other circulating the ball."
                ),
                "illustration_prompt": "Top-down illustrated football pitch with both teams in formation.",
                "characters": [],
                "background": "pitch",
                "animation": "tactical_arrows",
                "camera": "static",
                "on_screen_text": "POSITIONAL PLAY",
                "tactical_diagram": {
                    "type": "passing_lanes",
                    "labels": ["space", "support", "switch"],
                },
                "audio": "Narration; subtle percussion accent on the diagram.",
                "research_refs": [],
                "image_qa_status": "PENDING",
            },
            {
                "scene_id": "S03",
                "title": "Approval gate",
                "narration": (
                    "Nothing enters the video without passing inspection. Approve the test, then "
                    "switch on live research for the full episode."
                ),
                "duration_sec": 12,
                "visual_description": (
                    "Coach and analyst beside a tactics board in the dugout, reviewing a diagram "
                    "before it is approved."
                ),
                "illustration_prompt": "Illustrated dugout with a coach reviewing a tactics board.",
                "characters": ["Manager"],
                "background": "dugout",
                "animation": "label_reveal",
                "camera": "slow_zoom_out",
                "on_screen_text": "APPROVAL REQUIRED",
                "tactical_diagram": None,
                "audio": "Narration; music resolves on the final line.",
                "research_refs": [],
                "image_qa_status": "PENDING",
            },
        ]
        return {
            "scenes": scenes,
            "total_duration_sec": sum(scene["duration_sec"] for scene in scenes),
            "dry_run": True,
            "notice": DRY_RUN_BANNER,
        }


    def _storyboard_from_script(self, script: dict[str, Any]) -> dict[str, Any]:
        """One scene per script section, so narration and visuals stay in step."""
        backgrounds = ["stadium", "pitch", "dugout", "city", "tunnel", "studio"]
        animations = [
            "slow_push_in", "tactical_arrows", "pan_left", "label_reveal",
            "formation_build", "slow_zoom_out", "stat_counter", "timeline_wipe",
        ]
        characters = [[], ["Manager"], ["Midfielder", "Analyst"], ["Supporter"], ["Analyst"]]
        visuals = [
            ("Wide editorial view of a floodlit stadium at dusk, simplified stands, one team warming up.", "stadium"),
            ("Illustrated pitch from above, both teams in shape, the ball circulating between the lines.", "pitch"),
            ("Coach and analyst beside a tactics board in the dugout, reviewing a diagram.", "dugout"),
            ("Supporters filling a terrace, scarves raised, the city skyline behind the stand.", "city"),
            ("Player walking alone down the tunnel, floodlight spill across the floor.", "tunnel"),
            ("Analyst at a desk with printed shape diagrams and a stopwatch.", "studio"),
        ]
        scenes: list[dict[str, Any]] = []
        for index, section in enumerate(script["sections"]):
            narration = str(section["narration"]).strip()
            words = len(narration.split())
            visual, background = visuals[index % len(visuals)]
            animation = animations[index % len(animations)]
            scene_id = f"S{index + 1:02d}"
            scenes.append(
                {
                    "scene_id": scene_id,
                    "title": section["heading"][:80],
                    "narration": narration,
                    "duration_sec": round(max(3.0, words / 2.6 + 1.2), 1),
                    "visual_description": visual,
                    "illustration_prompt": (
                        f"Editorial flat-vector illustration: {visual} Scene intent: {narration[:180]}"
                    ),
                    "characters": characters[index % len(characters)],
                    "background": background,
                    "animation": animation,
                    "camera": "static" if animation == "tactical_arrows" else animation,
                    "on_screen_text": section["heading"][:28].upper(),
                    "tactical_diagram": (
                        {"type": "passing_lanes", "labels": ["space", "support", "switch"]}
                        if index % 3 == 1
                        else None
                    ),
                    "audio": "Narration over the ambient bed.",
                    "research_refs": section.get("research_refs", []),
                    "image_qa_status": "PENDING",
                }
            )
        return {
            "scenes": scenes,
            "total_duration_sec": round(sum(scene["duration_sec"] for scene in scenes), 1),
            "dry_run": True,
            "notice": DRY_RUN_BANNER,
        }


class OfflineImageProvider(ImageProvider):
    """Renders original flat-vector artwork with Pillow.

    The first attempt for a scene deliberately contains a defect so the
    rejection → regeneration path is exercised by the real pipeline (not by a
    test double). Attempt 2+ renders clean artwork.
    """

    name = "offline-flat-vector"
    metered = False

    def generate(
        self,
        prompt: str,
        *,
        aspect_ratio: str = "16:9",
        reference_images: list[tuple[bytes, str]] | None = None,
        negative_prompt: str | None = None,
        model: str | None = None,
        scene_meta: dict[str, Any] | None = None,
    ) -> GeneratedImage:
        meta = scene_meta or {}
        scene_id = str(meta.get("scene_id", "S00"))
        attempt = int(meta.get("attempt", 1))
        motif = meta.get("motif") or motif_from_text(f"{meta.get('visual', '')} {prompt}")
        defect = None
        if attempt == 1 and scene_id in {"S01", "S02"}:
            defect = "watermark" if scene_id == "S01" else "wrong_subject"
        if attempt == 1 and scene_id not in {"S01", "S02"}:
            defect = "soft_focus"
        data = render(ArtSpec(motif=motif, seed=f"{scene_id}:{attempt}", defect=defect, caption=scene_id))
        return GeneratedImage(
            data=data,
            mime_type="image/png",
            model="offline-flat-vector-v1",
            provider=self.name,
            width=1920,
            height=1080,
            metadata={"motif": motif, "attempt": attempt, "defect": defect, "simulated": True},
        )


class OfflineVisionProvider(VisionProvider):
    """Rule-based inspector: real pixel statistics + the renderer's manifest."""

    name = "offline-rule-inspector"
    metered = False

    def inspect_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        prompt: str,
        schema: dict[str, Any],
        system: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        title = (schema.get("title") or "").lower()
        if "video" in title:
            return self._inspect_video_sheet(image, prompt)
        pil = Image.open(io.BytesIO(image))
        width, height = pil.size
        info = dict(getattr(pil, "text", {}) or {})
        grey = pil.convert("L")
        stats = ImageStat.Stat(grey)
        contrast = float(stats.stddev[0])
        mean_luma = float(stats.mean[0])
        histogram = grey.histogram()
        distinct_tones = sum(1 for value in histogram if value > width * height * 0.001)

        defect = info.get("fss_defect", "none")
        requested = info.get("fss_requested_motif")
        rendered = info.get("fss_motif")
        critical: list[str] = []
        notes: list[str] = []

        if defect == "watermark":
            critical.append("watermark")
            notes.append("A visible 'SAMPLE — NOT FOR BROADCAST' watermark covers the frame.")
        if defect == "wrong_subject":
            critical.append("wrong_subject")
            notes.append(
                f"The illustration depicts '{rendered}' but the scene asked for '{requested}'."
            )
        # Workers AI's flux models return 1024x1024 and cannot be asked for more, so
        # the floor is a 1024 short side. The renderer composes onto 1920x1080; a
        # smaller asset would visibly soften, a square one only needs a designed crop.
        if min(width, height) < 1024:
            critical.append("unusable_dimensions")
            notes.append(f"Image is {width}x{height}, below the 1024px short-side minimum.")
        if contrast < 12:
            critical.append("flat_or_blank")
            notes.append("Very low contrast: the frame is close to blank.")
        if mean_luma < 8 or mean_luma > 250:
            notes.append("Exposure is at the edge of the usable range.")

        # Percentages, matching the rubric the studio applies to every inspector.
        penalties = {
            "scene_accuracy": 100 if "wrong_subject" in critical else (36 if defect != "none" else 96),
            "composition": 70 if defect == "soft_focus" else 95,
            "character_consistency": 90,
            "illustration_quality": 53 if defect == "soft_focus" else 93,
            "art_direction": 87,
            "technical": 0 if "unusable_dimensions" in critical else (40 if defect == "watermark" else 100),
        }
        if defect == "watermark":
            penalties["composition"] = 40
            penalties["art_direction"] = 33
        total = round(
            (
                penalties["scene_accuracy"] * 25
                + penalties["composition"] * 20
                + penalties["character_consistency"] * 15
                + penalties["illustration_quality"] * 15
                + penalties["art_direction"] * 15
                + penalties["technical"] * 10
            )
            / 100,
            2,
        )
        if not critical and contrast >= 20 and distinct_tones >= 6:
            total = min(100, round(total + 2, 2))

        passed = not critical and total >= 90
        if critical:
            summary = "Rejected: " + ", ".join(critical)
        elif passed:
            summary = "Approved: clean composition, consistent palette, technically usable."
        else:
            summary = "Below the acceptance threshold; regenerate with the feedback applied."

        return {
            "score": {
                **penalties,
                "total": total,
            },
            "critical_defects": critical,
            "passed": passed,
            "feedback": " ".join(notes + [summary]).strip(),
            "summary": summary,
            "inspector": "offline-rule-engine (pixel statistics + renderer manifest)",
            "observed": {
                "width": width,
                "height": height,
                "contrast": round(contrast, 2),
                "mean_luma": round(mean_luma, 2),
                "distinct_tones": distinct_tones,
                "manifest_motif": rendered,
                "requested_motif": requested,
                "manifest_defect": defect,
            },
            "simulated": True,
        }


    def _inspect_video_sheet(self, image: bytes, prompt: str = "") -> dict[str, Any]:
        """Deterministic video-frame inspection: checks the frames are real, varied and not blank."""
        pil = Image.open(io.BytesIO(image))
        width, height = pil.size
        grey = pil.convert("L")
        stats = ImageStat.Stat(grey)
        contrast = float(stats.stddev[0])
        mean_luma = float(stats.mean[0])
        blank_tiles = 0
        columns, rows = 3, 2
        grid = re.search(r"in a (\d+)x(\d+) grid", prompt or "")
        if grid:
            columns, rows = int(grid.group(1)), int(grid.group(2))
        frames_match = re.search(r"exactly (\d+) frame", prompt or "")
        frame_count = int(frames_match.group(1)) if frames_match else columns * rows
        tile_w, tile_h = width // columns, height // rows
        for index in range(min(frame_count, columns * rows)):
            row, column = divmod(index, columns)
            box = (column * tile_w, row * tile_h, (column + 1) * tile_w, (row + 1) * tile_h)
            tile = grey.crop(box)
            tile_stats = ImageStat.Stat(tile)
            if tile_stats.stddev[0] < 6 or tile_stats.mean[0] < 6:
                blank_tiles += 1
        checks = [
            {
                "name": "frames_present",
                "status": "pass" if contrast > 8 else "fail",
                "detail": f"contact sheet contrast {contrast:.1f}",
            },
            {
                "name": "no_blank_tiles",
                "status": "pass" if blank_tiles == 0 else "fail",
                "detail": f"{blank_tiles} blank tile(s) detected",
            },
        ]
        verdict = "PASS" if all(check["status"] == "pass" for check in checks) else "FAIL"
        return {
            "verdict": verdict,
            "score": 100.0 if verdict == "PASS" else 40.0,
            "checks": checks,
            "issues": [check["detail"] for check in checks if check["status"] != "pass"],
            "summary": (
                "Offline rule inspection: frames are present, varied and free of blank tiles."
                if verdict == "PASS"
                else "Offline rule inspection found blank or unreadable frames."
            ),
            "inspector": "offline-rule-engine (frame statistics)",
        }


class OfflineTTSProvider(TTSProvider):
    """espeak-ng narration: real audio with real durations, clearly labelled."""

    name = "offline-espeak"
    metered = False

    def __init__(self) -> None:
        self.binary = shutil.which("espeak-ng") or shutil.which("espeak")

    def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        style: str | None = None,
        speed: float = 1.0,
        model: str | None = None,
    ) -> GeneratedAudio:
        if not self.binary:
            raise ProviderUnavailable(
                "espeak-ng is not installed, so offline narration is unavailable. "
                "Install espeak-ng or use PROVIDER_MODE=gemini.",
                reason="missing_dependency",
            )
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            target = handle.name
        words_per_minute = int(165 * max(0.6, min(1.6, speed)))
        try:
            subprocess.run(
                [
                    self.binary,
                    "-v",
                    "en-gb",
                    "-s",
                    str(words_per_minute),
                    "-p",
                    "38",
                    "-a",
                    "150",
                    "-w",
                    target,
                    text,
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
            data = Path(target).read_bytes()
        finally:
            Path(target).unlink(missing_ok=True)
        return GeneratedAudio(
            data=data,
            mime_type="audio/wav",
            model="espeak-ng",
            provider=self.name,
            voice=voice or "en-gb (offline)",
            sample_rate=22050,
            metadata={"simulated": True, "speech": True, "engine": "espeak-ng"},
        )


def build_offline_providers() -> tuple[
    OfflineTextProvider, OfflineVisionProvider, OfflineImageProvider, OfflineTTSProvider
]:
    return (
        OfflineTextProvider(),
        OfflineVisionProvider(),
        OfflineImageProvider(),
        OfflineTTSProvider(),
    )


def describe_offline() -> dict[str, Any]:
    return json.loads(json.dumps({"notice": DRY_RUN_BANNER, "simulated": True}))
