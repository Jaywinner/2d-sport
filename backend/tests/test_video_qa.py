"""Video QA: the contact sheet inspector must not invent blank frames."""

from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

# These tests exercise real FFmpeg. A container without it should skip loudly rather
# than fail, so the suite still means something on a minimal image.
pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for video QA tests",
)


def _frames(tmp_path: Path, count: int) -> list[str]:
    paths = []
    for index in range(count):
        image = Image.new("RGB", (320, 180), (31, 52, 70))
        draw = ImageDraw.Draw(image)
        draw.rectangle([20 + index * 10, 40, 160, 140], fill=(225, 169, 75))
        draw.ellipse([180, 60, 260, 140], fill=(111, 169, 184))
        target = tmp_path / f"frame_{index}.png"
        image.save(target)
        paths.append(str(target))
    return paths


def test_offline_inspector_ignores_unused_grid_cells(tmp_path):
    """A 3x2 grid holding 4 frames has two empty cells; padding is not a defect."""
    from app import media
    from app.art import video_inspection_prompt
    from app.providers.offline import OfflineVisionProvider
    from app.schemas import VIDEO_INSPECTION_SCHEMA

    sheet = tmp_path / "sheet.png"
    media.contact_sheet(_frames(tmp_path, 4), str(sheet), columns=3)

    result = OfflineVisionProvider().inspect_image(
        sheet.read_bytes(),
        mime_type="image/png",
        prompt=video_inspection_prompt("scene notes", frame_count=4, columns=3),
        schema=VIDEO_INSPECTION_SCHEMA,
    )
    assert result["verdict"] == "PASS", result
    assert "0 blank tile" in result["checks"][1]["detail"]

    # Without the frame count the inspector falls back to the whole grid and
    # reads the padding as blank frames, which is why the count travels with the sheet.
    fallback = OfflineVisionProvider().inspect_image(
        sheet.read_bytes(),
        mime_type="image/png",
        prompt=video_inspection_prompt("scene notes"),
        schema=VIDEO_INSPECTION_SCHEMA,
    )
    assert fallback["verdict"] == "FAIL"


def test_contact_sheet_holds_every_frame_it_is_given(tmp_path):
    from app import media

    sheet = tmp_path / "sheet.png"
    media.contact_sheet(_frames(tmp_path, 5), str(sheet), columns=3)
    with Image.open(io.BytesIO(sheet.read_bytes())) as image:
        assert image.size == (3 * 640, 2 * 360)
