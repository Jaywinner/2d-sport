"""The studio's own illustrator as an image provider.

Free, offline, no quota, no watermark, no resolution cap: the artwork is drawn by
``app.vector_studio`` from the storyboard scene. It ignores the text prompt because
it composes from the scene itself — subject, setting, characters and the tactical
diagram are all in ``scene_meta``.
"""

from __future__ import annotations

import json
from typing import Any

from .. import vector_studio
from ..settings import get_settings
from .base import GeneratedImage, ImageProvider


class VectorStudioImage(ImageProvider):
    name = "vector-studio"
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
        scene = dict((scene_meta or {}).get("scene") or {})
        if not scene:
            scene = {
                "scene_id": (scene_meta or {}).get("scene_id") or "scene",
                "visual_description": (scene_meta or {}).get("visual") or prompt,
                "background": (scene_meta or {}).get("motif") or "",
            }
        data = vector_studio.render_scene(
            scene,
            seed=f"{(scene_meta or {}).get('round', 0)}:{(scene_meta or {}).get('attempt', 1)}",
            attempt=int((scene_meta or {}).get("attempt", 1) or 1),
            style=get_settings().art_style,
        )
        return GeneratedImage(
            data=data,
            mime_type="image/png",
            model="studio-vector-1",
            provider=self.name,
            width=vector_studio.WIDTH,
            height=vector_studio.HEIGHT,
            metadata={
                "scene_kind": vector_studio.scene_kind(scene),
                "characters": scene.get("characters") or [],
                "illustrator": "procedural",
                "note": json.dumps({"kind": vector_studio.scene_kind(scene)}),
            },
        )


def build_vector_image_provider() -> ImageProvider:
    return VectorStudioImage()
