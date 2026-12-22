"""Render stage: approved illustrations + narration -> Remotion -> MP4.

The renderer is a separate process (Remotion + headless Chromium) driven from the
worker. Approved assets are materialised to a temporary directory and served over
loopback HTTP, because the headless browser cannot read ``file://`` URLs.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from .. import assets, media
from ..providers.base import ProviderError
from ..schemas import StoryboardDoc
from ..security import iso
from .context import StageContext
from .illustrations import approved_illustration
from .shots import extract_cues, plan_shots
from .narration import narration_map

# Just enough air after a line to let it land. Anything larger and the narration
# stops and restarts between scenes, which is what "it sounds like breaks" means.
SCENE_PADDING_SECONDS = 0.35
MIN_SCENE_SECONDS = 2.5

# A scene lasts as long as its narration, which can be half a minute. Past this
# length one held frame reads as a slideshow, so the shot is cut into beats instead.
BEAT_SCENE_SECONDS = 18.0
BEAT_SECONDS = 11.0


def _beats_for(duration: float) -> int:
    if duration < BEAT_SCENE_SECONDS:
        return 1
    return max(2, min(4, round(duration / BEAT_SECONDS)))


def _camera_for(camera: str, duration: float) -> str:
    """Long scenes get several framings; short ones keep the storyboard's move."""
    return "multi_shot" if _beats_for(duration) > 1 else camera
# Bumped when the plan's shape or timing rules change, so a cached plan from an
# older build is rebuilt instead of silently reused.
PLAN_VERSION = 5


class RenderError(RuntimeError):
    pass


@functools.lru_cache(maxsize=1)
def _chromium_path() -> str | None:
    for candidate in (
        os.environ.get("CHROME_PATH"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("google-chrome"),
        "/usr/bin/chromium",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args, **_kwargs) -> None:  # noqa: D102 - silence render logs
        return


def serve_directory(directory: str) -> tuple[http.server.ThreadingHTTPServer, str]:
    handler = functools.partial(_QuietHandler, directory=directory)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}"


def _cues_for(scene: Any, duration: float) -> list[dict[str, Any]]:
    """Cue cards for a scene, minus anything the scene's own label already says."""
    label = " ".join((getattr(scene, "on_screen_text", None) or "").split()).lower()
    cues = extract_cues(scene.narration, duration)
    if not label:
        return cues
    return [cue for cue in cues if cue["text"].strip().lower() not in label]


def build_render_plan(ctx: StageContext, storyboard: StoryboardDoc) -> dict[str, Any]:
    """Assemble everything the composition needs, with real durations."""
    narration = narration_map(ctx)
    scenes: list[dict[str, Any]] = []
    for scene in storyboard.scenes:
        illustration = approved_illustration(ctx, scene.scene_id)
        if not illustration:
            raise RenderError(
                f"Scene {scene.scene_id} has no approved illustration; refusing to render."
            )
        segment = narration.get(scene.scene_id)
        if not segment:
            raise RenderError(
                f"Scene {scene.scene_id} has no narration segment; refusing to render."
            )
        audio_duration = float(segment.get("duration_sec") or 0)
        # Narration drives the cut, full stop: a scene lasts exactly as long as its
        # line plus a beat of air. The storyboard's own estimate is ignored here
        # because a model that misreads the target length would otherwise leave most
        # of the scene in silence — video QA rightly flags an episode whose
        # narration covers half its runtime.
        duration = round(max(MIN_SCENE_SECONDS, audio_duration + SCENE_PADDING_SECONDS), 2)
        scenes.append(
            {
                "scene_id": scene.scene_id,
                "title": scene.title,
                "narration": scene.narration,
                "duration_sec": duration,
                "image_key": illustration["storage_key"],
                "audio_key": segment["storage_key"],
                "audio_duration_sec": audio_duration,
                "animation": scene.animation,
                "camera": _camera_for(scene.camera, duration),
                "beats": _beats_for(duration),
                "shots": plan_shots(scene.narration, duration, scene.camera),
                "cues": _cues_for(scene, duration),
                "on_screen_text": scene.on_screen_text,
                "tactical_diagram": (
                    scene.tactical_diagram.model_dump() if scene.tactical_diagram else None
                ),
                "illustration_id": illustration["id"],
                # The renderer caps crops by this, so it must travel with the plan.
                "image_width": illustration.get("width"),
            }
        )
    return {
        "version": PLAN_VERSION,
        "scenes": scenes,
        "total_sec": round(sum(scene["duration_sec"] for scene in scenes), 2),
    }


def render_episode(ctx: StageContext, storyboard: StoryboardDoc) -> dict[str, Any]:
    settings = ctx.settings
    ctx.enter("RENDERING", "Preparing assets for the Remotion renderer")
    plan = build_render_plan(ctx, storyboard)

    workdir = assets.temp_dir("fss-render-")
    public_dir = Path(workdir) / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        ctx.set_progress(0.05, "Copying approved assets")
        props_scenes = []
        for index, scene in enumerate(plan["scenes"]):
            image_path = assets.materialise(scene["image_key"], str(public_dir))
            audio_path = assets.materialise(scene["audio_key"], str(public_dir))
            props_scenes.append(
                {
                    **scene,
                    "image_file": Path(image_path).name,
                    "audio_file": Path(audio_path).name,
                    "_audio_path": audio_path,
                }
            )

        server, base_url = serve_directory(str(public_dir))
        props = {
            "episodeId": ctx.episode_id,
            "title": ctx.episode().get("title"),
            "brand": settings.app_name,
            "style": settings.art_style,
            "dryRun": ctx.providers.is_simulated,
            "fps": settings.video_fps,
            "width": settings.video_width,
            "height": settings.video_height,
            "palette": {
                "navy": "#1F3446",
                "yellow": "#E1A94B",
                "cream": "#F6F3E9",
                "teal": "#6FA9B8",
                "charcoal": "#2B2B2B",
                "white": "#FFFFFF",
            },
            "scenes": [
                {
                    "sceneId": scene["scene_id"],
                    "title": scene["title"],
                    "imageUrl": f"{base_url}/{scene['image_file']}",
                    "durationInFrames": int(round(scene["duration_sec"] * settings.video_fps)),
                    "animation": scene["animation"],
                    "camera": scene["camera"],
                    "beats": scene.get("beats", 1),
                    "shots": scene.get("shots", []),
                    "cues": scene.get("cues", []),
                    "imageWidth": scene.get("image_width"),
                    "onScreenText": scene["on_screen_text"],
                    "tacticalDiagram": scene["tactical_diagram"],
                    "narration": scene["narration"],
                }
                for scene in props_scenes
            ],
        }
        props_path = Path(workdir) / "props.json"
        props_path.write_text(json.dumps(props, indent=2))

        rendered = Path(workdir) / "silent.mp4"
        ctx.set_progress(0.15, f"Rendering {len(props['scenes'])} scenes with Remotion")
        _run_remotion(ctx, props_path, rendered)
        if not rendered.exists() or rendered.stat().st_size < 1024:
            raise RenderError("Remotion produced no usable output file")

        ctx.set_progress(0.75, "Building the narration track")
        segment_inputs: list[tuple[str, float]] = []
        for scene in props_scenes:
            segment_inputs.append((scene["_audio_path"], float(scene["duration_sec"])))
        narration_track = media.build_narration_track(
            segment_inputs, str(Path(workdir) / "narration.wav")
        )

        music_path = None
        if not os.environ.get("DISABLE_MUSIC_BED"):
            try:
                music_path = media.make_music_bed(
                    str(Path(workdir) / "music.wav"), float(plan["total_sec"])
                )
            except media.MediaError as exc:
                ctx.log(f"Music bed skipped: {exc}", level="warn")

        ctx.set_progress(0.85, "Muxing audio")
        final_path = Path(workdir) / "episode.mp4"
        media.mux_audio_tracks(
            str(rendered), narration_track, music_path, str(final_path)
        )

        probe = media.ffprobe_json(str(final_path))
        duration = float(probe.get("format", {}).get("duration") or 0)
        size = final_path.stat().st_size

        ctx.set_progress(0.95, "Uploading the rendered episode")
        video_key, video_size = assets.save_file(
            ctx.conn,
            ctx.episode_id,
            "video",
            "episode.mp4",
            str(final_path),
            content_type="video/mp4",
        )
        assets.save_file(
            ctx.conn,
            ctx.episode_id,
            "audio",
            "narration.wav",
            narration_track,
            content_type="audio/wav",
        )
        if music_path:
            assets.save_file(
                ctx.conn, ctx.episode_id, "music", "music_bed.wav", music_path, content_type="audio/wav"
            )
        assets.save_bytes(
            ctx.conn,
            ctx.episode_id,
            "manifest",
            "render_plan.json",
            json.dumps(plan, indent=2).encode("utf-8"),
            content_type="application/json",
        )

        ctx.update_episode(
            video_key=video_key,
            video_size=video_size,
            video_duration_sec=round(duration, 2),
            storage_bytes=assets.episode_bytes(ctx.conn, ctx.episode_id),
        )
        ctx.set_progress(1.0, f"Rendered {duration:.1f}s · {size / 1024 / 1024:.1f} MB")
        ctx.log(
            "Render complete",
            data={"duration_sec": duration, "size_bytes": size, "video_key": video_key},
        )
        return {
            "video_key": video_key,
            "duration_sec": duration,
            "size_bytes": size,
            "scenes": len(props["scenes"]),
        }
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        shutil.rmtree(workdir, ignore_errors=True)


def _run_remotion(ctx: StageContext, props_path: Path, target: Path) -> None:
    settings = ctx.settings
    entry = Path(settings.remotion_dir) / "src" / "index.ts"
    if not entry.exists():
        raise RenderError(
            f"Remotion project not found at {settings.remotion_dir}. "
            "Set REMOTION_DIR to the bundled remotion/ directory."
        )
    command = [
        settings.npx_binary,
        "--yes",
        "remotion",
        "render",
        str(entry),
        "Episode",
        str(target),
        f"--props={props_path}",
        "--codec=h264",
        "--crf=18",
        "--concurrency=2",
        "--log=info",
    ]
    chromium = _chromium_path()
    if chromium:
        command.append(f"--browser-executable={chromium}")
    env = dict(os.environ, CI="1")
    try:
        result = subprocess.run(
            command,
            cwd=str(settings.remotion_dir),
            capture_output=True,
            text=True,
            timeout=settings.render_timeout_seconds,
            env=env,
        )
    except FileNotFoundError as exc:
        raise RenderError(f"Node tooling not found: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RenderError(
            f"Remotion render timed out after {settings.render_timeout_seconds}s"
        ) from exc
    tail = (result.stdout or "")[-2000:] + (result.stderr or "")[-2000:]
    if result.returncode != 0:
        raise ProviderError(f"Remotion render failed: {tail}", retryable=True)
    ctx.log("Remotion render finished", data={"returncode": result.returncode})
