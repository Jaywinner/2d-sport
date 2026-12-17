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


def test_seven_scenes_land_on_one_sheet_including_the_close(tmp_path):
    """A 6-frame sheet plus a 1-frame sheet made the inspector report the close as
    missing, because it was looking at the first sheet only. One sheet must hold the
    whole episode up to nine scenes, and the last scene must never be dropped."""
    from app.pipeline.video_qa import CONTACT_SHEET_COLUMNS, _build_sheets

    frames = [
        {"scene_id": f"S{index + 1:02d}", "path": path, "timestamp": float(index)}
        for index, path in enumerate(_frames(tmp_path, 7))
    ]
    sheets = _build_sheets(frames, str(tmp_path))

    assert len(sheets) == 1
    _, batch = sheets[0]
    assert [frame["scene_id"] for frame in batch][-1] == "S07"
    assert len(batch) == 7
    assert CONTACT_SHEET_COLUMNS == 3


def test_the_sampling_never_drops_the_final_scene():
    """Eleven scenes sample down to nine; the close survives the sampling."""
    from app.pipeline.video_qa import _sampled_scenes

    scenes = [{"scene_id": f"S{i:02d}", "duration_sec": 5.0} for i in range(1, 12)]
    sampled = _sampled_scenes(scenes)
    assert len(sampled) <= 9
    assert sampled[-1]["scene_id"] == "S11"


def test_the_mastered_mix_is_loud_enough_and_does_not_clip(tmp_path):
    """Gemini narration measured -18.5 LUFS with a +0.3 dBTP peak: quiet and clipping
    on inter-sample peaks. The mux now normalises, so the delivered file must land
    near -16 LUFS with the peak below full scale."""
    import re
    import subprocess

    from app import media

    video = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:d=3:r=15",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )
    narration = tmp_path / "n.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
         "-af", "volume=0.9", "-ar", "44100", str(narration)],
        check=True,
    )

    target = media.mux_audio_tracks(str(video), str(narration), None, str(tmp_path / "out.mp4"))
    measured = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", target,
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    ).stderr
    # ebur128 logs a running value per frame, so the summary is the last match
    loudness = float(re.findall(r"I:\s+(-?\d+\.\d+) LUFS", measured)[-1])
    peak = float(re.findall(r"Peak:\s+(-?\d+\.\d+) dBFS", measured)[-1])

    assert -17.5 <= loudness <= -14.5, loudness
    assert peak <= -1.0, peak
