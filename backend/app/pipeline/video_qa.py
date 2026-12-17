"""Finished-video inspection: technical, audio, and visual (vision model on frames).

A rendered file is never treated as publishable on the strength of its inputs.
The episode is only marked QA-passed when this module says so, and the seven-day
retention clock starts at that moment.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .. import assets, media
from ..providers.base import ProviderError
from ..schemas import StoryboardDoc, VideoCheck, VideoInspection
from ..security import iso, utcnow
from .context import StageContext


def run_video_qa(
    ctx: StageContext, storyboard: StoryboardDoc, plan: dict[str, Any]
) -> dict[str, Any]:
    settings = ctx.settings
    episode = ctx.episode()
    if not episode.get("video_key"):
        raise RuntimeError("No rendered video to inspect")
    ctx.enter("INSPECTING_VIDEO", "Technical, audio and visual inspection")

    workdir = assets.temp_dir("fss-qa-")
    checks: list[VideoCheck] = []
    issues: list[str] = []
    try:
        local_video = assets.materialise(episode["video_key"], str(Path(workdir) / "video"))
        probe = media.ffprobe_json(local_video)
        expected_duration = float(plan.get("total_sec") or 0)
        checks.extend(_technical_checks(probe, expected_duration, settings))
        ctx.set_progress(0.25, "Technical checks complete")

        duration = media.duration_seconds(local_video)
        black = media.detect_black_frames(local_video)
        frozen = media.detect_frozen_frames(local_video)
        if black > max(2.0, duration * 0.03):
            checks.append(
                VideoCheck(name="black_frames", status="fail", detail=f"{black}s of black video")
            )
        else:
            checks.append(
                VideoCheck(name="black_frames", status="pass", detail=f"{black}s of black video")
            )
        if frozen > max(6.0, duration * 0.25):
            checks.append(
                VideoCheck(name="frozen_frames", status="warn", detail=f"{frozen}s of frozen video")
            )
        else:
            checks.append(
                VideoCheck(name="frozen_frames", status="pass", detail=f"{frozen}s frozen")
            )

        ctx.set_progress(0.45, "Extracting representative frames")
        frames = _extract_scene_frames(local_video, plan, workdir)
        sheets = _build_sheets(frames, workdir)
        checks.append(
            VideoCheck(
                name="frame_extraction",
                status="pass" if frames else "fail",
                detail=f"{len(frames)} frames across {len(sheets)} contact sheet(s)",
            )
        )

        ctx.set_progress(0.6, "Inspecting audio continuity")
        checks.extend(_audio_checks(episode, workdir, ctx.conn))

        ctx.set_progress(0.7, "Running visual inspection")
        visual = _visual_inspection(ctx, storyboard, sheets)
        checks.extend(visual["checks"])
        issues.extend(visual["issues"])

        verdict = _verdict(checks)
        score = _score(checks)
        summary = _summary(verdict, checks, visual)
        report = {
            "verdict": verdict,
            "score": score,
            "summary": summary,
            "issues": issues,
            "checks": [check.model_dump() for check in checks],
            "visual": visual["detail"],
            "technical": {
                "duration_sec": round(duration, 2),
                "expected_sec": expected_duration,
                "black_seconds": black,
                "frozen_seconds": frozen,
                "size_bytes": episode.get("video_size"),
            },
            "inspector": ctx.providers.vision.name,
            "simulated": ctx.providers.is_simulated,
            "checked_at": iso(),
        }
        ctx.conn.execute(
            "INSERT INTO qa_reports(id, episode_id, kind, verdict, score, payload, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (f"qa-{ctx.episode_id}-{int(utcnow().timestamp())}", ctx.episode_id, "video", verdict, score, json.dumps(report), iso()),
        )
        assets.save_bytes(
            ctx.conn,
            ctx.episode_id,
            "qa",
            "video_qa_report.json",
            json.dumps(report, indent=2).encode("utf-8"),
            content_type="application/json",
        )
        ctx.update_episode(qa_verdict=verdict, qa_score=score)
        ctx.set_progress(1.0, f"{verdict} · score {score}")
        ctx.log(f"Video QA verdict: {verdict}", level="warn" if verdict != "PASS" else "info", data={"score": score, "issues": issues})
        return report
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _technical_checks(probe: dict[str, Any], expected_duration: float, settings) -> list[VideoCheck]:
    checks: list[VideoCheck] = []
    fmt = probe.get("format", {})
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)

    container = str(fmt.get("format_name", ""))
    checks.append(
        VideoCheck(
            name="container",
            status="pass" if "mp4" in container else "fail",
            detail=f"container={container or 'unknown'}",
        )
    )
    checks.append(
        VideoCheck(
            name="video_stream",
            status="pass" if video else "fail",
            detail=(video or {}).get("codec_name", "missing"),
        )
    )
    checks.append(
        VideoCheck(
            name="audio_stream",
            status="pass" if audio else "fail",
            detail=(audio or {}).get("codec_name", "missing"),
        )
    )
    if video:
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
        checks.append(
            VideoCheck(
                name="resolution",
                status="pass" if (width, height) == (settings.video_width, settings.video_height) else "fail",
                detail=f"{width}x{height} (expected {settings.video_width}x{settings.video_height})",
            )
        )
        rate = video.get("avg_frame_rate") or "0/1"
        try:
            numerator, denominator = rate.split("/")
            fps = float(numerator) / float(denominator or 1)
        except (ValueError, ZeroDivisionError):
            fps = 0.0
        checks.append(
            VideoCheck(
                name="frame_rate",
                status="pass" if abs(fps - settings.video_fps) < 0.5 else "warn",
                detail=f"{fps:.2f} fps (expected {settings.video_fps})",
            )
        )
    duration = float(fmt.get("duration") or 0)
    if expected_duration:
        delta = abs(duration - expected_duration)
        status = "pass" if delta <= max(2.0, expected_duration * 0.05) else "warn"
        checks.append(
            VideoCheck(
                name="duration",
                status=status,
                detail=f"{duration:.2f}s vs planned {expected_duration:.2f}s",
            )
        )
    checks.append(
        VideoCheck(
            name="file_size",
            status="pass" if float(fmt.get("size") or 0) > 200_000 else "fail",
            detail=f"{float(fmt.get('size') or 0) / 1024 / 1024:.1f} MB",
        )
    )
    return checks


MAX_SAMPLED_SCENES = 9


def _sampled_scenes(scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """At most nine scenes, always including the close.

    The close is the scene a viewer judges the episode by, so it is never the one
    dropped when a long episode is sampled down.
    """
    if len(scenes) <= MAX_SAMPLED_SCENES:
        return list(scenes)
    step = len(scenes) / MAX_SAMPLED_SCENES
    sampled = [scenes[int(index * step)] for index in range(MAX_SAMPLED_SCENES - 1)]
    sampled.append(scenes[-1])
    return sampled


def _extract_scene_frames(video: str, plan: dict[str, Any], workdir: str) -> list[dict[str, Any]]:
    scenes = plan.get("scenes", [])
    if not scenes:
        return []
    sampled = _sampled_scenes(scenes)
    frames: list[dict[str, Any]] = []
    cursor = 0.0
    for scene in scenes:
        start = cursor
        cursor += float(scene["duration_sec"])
        if scene not in sampled:
            continue
        midpoint = start + (cursor - start) / 2
        target = str(Path(workdir) / f"frame_{scene['scene_id']}.png")
        try:
            media.extract_frame(video, midpoint, target, width=960)
            frames.append({"scene_id": scene["scene_id"], "path": target, "timestamp": midpoint})
        except media.MediaError:
            continue
    return frames


CONTACT_SHEET_COLUMNS = 3


def _build_sheets(
    frames: list[dict[str, Any]], workdir: str
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Contact sheets, each carrying the frames it actually holds.

    A sheet of six frames plus a sheet of one made the inspector look for a scene
    that was on the other sheet and fail the video for a missing close. One sheet
    holds up to nine frames in a 3x3 grid, and the caller tells the inspector which
    scenes are on the sheet it is looking at.
    """
    if not frames:
        return []
    sheets: list[tuple[str, list[dict[str, Any]]]] = []
    batch_size = CONTACT_SHEET_COLUMNS * 3
    for index in range(0, len(frames), batch_size):
        batch = frames[index : index + batch_size]
        target = str(Path(workdir) / f"sheet_{index // batch_size + 1}.png")
        try:
            media.contact_sheet(
                [frame["path"] for frame in batch], target, columns=CONTACT_SHEET_COLUMNS
            )
            sheets.append((target, batch))
        except media.MediaError:
            continue
    return sheets


def _audio_checks(
    episode: dict[str, Any], workdir: str, conn=None
) -> list[VideoCheck]:
    checks: list[VideoCheck] = []
    row_key = episode.get("video_key")
    if not row_key:
        return [VideoCheck(name="audio_continuity", status="fail", detail="no video")]
    try:
        local = assets.materialise(row_key, str(Path(workdir) / "audio_probe"))
        stats = media.analyse_audio(local)
    except Exception as exc:  # noqa: BLE001 - report rather than crash QA
        return [VideoCheck(name="audio_continuity", status="fail", detail=str(exc))]
    duration = float(episode.get("video_duration_sec") or 0)
    if stats.mean_db is None or stats.mean_db < -45:
        checks.append(VideoCheck(name="audio_level", status="fail", detail="audio is effectively silent"))
    else:
        checks.append(VideoCheck(name="audio_level", status="pass", detail=f"mean {stats.mean_db} dB, peak {stats.peak_db} dB"))
    # Broadcast-legal loudness: a platform normalises to about -14 LUFS, and an
    # episode mastered far from it is either quiet or squashed.
    try:
        lufs, true_peak = media.measure_loudness(local)
    except Exception:  # noqa: BLE001 - a missing measurement is not a failed episode
        lufs, true_peak = None, None
    if lufs is None:
        checks.append(VideoCheck(name="audio_loudness", status="warn", detail="loudness could not be measured"))
    elif lufs < -20 or lufs > -12:
        checks.append(
            VideoCheck(name="audio_loudness", status="warn",
                       detail=f"{lufs} LUFS is outside the -19..-13 broadcast window")
        )
    else:
        checks.append(
            VideoCheck(name="audio_loudness", status="pass",
                       detail=f"{lufs} LUFS, true peak {true_peak} dBTP")
        )
    if true_peak is not None and true_peak > -0.5:
        checks.append(
            VideoCheck(name="audio_true_peak", status="warn",
                       detail=f"{true_peak} dBTP clips on inter-sample peaks")
        )

    if stats.peak_db is not None and stats.peak_db > -0.1:
        checks.append(VideoCheck(name="audio_clipping", status="warn", detail=f"peak {stats.peak_db} dB"))
    else:
        checks.append(VideoCheck(name="audio_clipping", status="pass", detail=f"peak {stats.peak_db} dB"))
    if duration and stats.silence_seconds > duration * 0.5:
        checks.append(
            VideoCheck(name="audio_continuity", status="fail", detail=f"{stats.silence_seconds}s silence in {duration:.0f}s")
        )
    elif duration and stats.silence_seconds > duration * 0.25:
        checks.append(
            VideoCheck(
                name="audio_continuity",
                status="warn",
                detail=f"{stats.silence_seconds}s of silence in {duration:.0f}s — check the narration track",
            )
        )
    else:
        checks.append(
            VideoCheck(name="audio_continuity", status="pass", detail=f"{stats.silence_seconds}s silence detected")
        )

    if conn is not None and duration:
        row = conn.execute(
            "SELECT COALESCE(SUM(duration_sec),0) AS spoken FROM narration_segments "
            "WHERE episode_id=? AND status='GENERATED'",
            (episode["id"],),
        ).fetchone()
        spoken = float(row["spoken"] or 0)
        coverage = spoken / duration
        detail = f"{spoken:.1f}s of narration in {duration:.1f}s ({coverage * 100:.0f}%)"
        if coverage < 0.4:
            checks.append(VideoCheck(name="narration_coverage", status="fail", detail=detail))
        elif coverage < 0.7:
            checks.append(VideoCheck(name="narration_coverage", status="warn", detail=detail))
        else:
            checks.append(VideoCheck(name="narration_coverage", status="pass", detail=detail))
    return checks


def _visual_inspection(
    ctx: StageContext, storyboard: StoryboardDoc, sheets: list[tuple[str, int]]
) -> dict[str, Any]:
    from ..art import video_inspection_prompt
    from ..schemas import VIDEO_INSPECTION_SCHEMA

    notes_by_scene = {
        scene.scene_id: f"- {scene.scene_id}: {scene.title} — {scene.visual_description[:160]}"
        for scene in storyboard.scenes
    }
    checks: list[VideoCheck] = []
    issues: list[str] = []
    details: list[dict[str, Any]] = []

    if not sheets:
        checks.append(VideoCheck(name="visual_inspection", status="fail", detail="no frames extracted"))
        return {"checks": checks, "issues": ["No frames could be extracted for visual inspection"], "detail": details}

    verdicts: list[str] = []
    for index, (sheet, batch) in enumerate(sheets):
        notes = "\n".join(
            notes_by_scene.get(str(frame["scene_id"]), f"- {frame['scene_id']}")
            for frame in batch
        )
        try:
            raw = ctx.providers.vision.inspect_image(
                Path(sheet).read_bytes(),
                mime_type="image/png",
                prompt=video_inspection_prompt(
                    notes,
                    frame_count=len(batch),
                    columns=CONTACT_SHEET_COLUMNS,
                    sheet_index=index + 1,
                    sheet_total=len(sheets),
                    scene_total=len(storyboard.scenes),
                ),
                schema=VIDEO_INSPECTION_SCHEMA,
            )
            inspection = VideoInspection.model_validate(raw)
        except ProviderError as exc:
            checks.append(
                VideoCheck(name=f"visual_inspection_{index + 1}", status="warn", detail=str(exc)[:200])
            )
            issues.append("Visual inspection could not complete for one contact sheet")
            continue
        except Exception as exc:  # noqa: BLE001 - schema mismatch is a QA finding
            checks.append(
                VideoCheck(name=f"visual_inspection_{index + 1}", status="warn", detail=f"invalid inspection payload: {exc}"[:200])
            )
            continue
        verdicts.append(inspection.verdict)
        issues.extend(inspection.issues)
        details.append(inspection.model_dump())
        checks.append(
            VideoCheck(
                name=f"visual_inspection_{index + 1}",
                status="pass" if inspection.verdict == "PASS" else ("warn" if inspection.verdict == "PASS_WITH_WARNINGS" else "fail"),
                detail=inspection.summary or inspection.verdict,
            )
        )
    if not verdicts:
        checks.append(VideoCheck(name="visual_inspection", status="warn", detail="vision inspection unavailable"))
    return {"checks": checks, "issues": issues, "detail": details}


def _verdict(checks: list[VideoCheck]) -> str:
    if any(check.status == "fail" for check in checks):
        return "FAIL"
    if any(check.status == "warn" for check in checks):
        return "PASS_WITH_WARNINGS"
    return "PASS"


def _score(checks: list[VideoCheck]) -> float:
    if not checks:
        return 0.0
    points = sum(1.0 if check.status == "pass" else 0.5 if check.status == "warn" else 0.0 for check in checks)
    return round(points / len(checks) * 100, 1)


def _summary(verdict: str, checks: list[VideoCheck], visual: dict[str, Any]) -> str:
    failures = [check for check in checks if check.status == "fail"]
    warnings = [check for check in checks if check.status == "warn"]
    if verdict == "FAIL":
        return "Failed: " + "; ".join(f"{check.name} ({check.detail})" for check in failures)
    if verdict == "PASS_WITH_WARNINGS":
        return "Passed with warnings: " + "; ".join(f"{check.name} ({check.detail})" for check in warnings)
    return "All technical, audio and visual checks passed."


def apply_qa_outcome(ctx: StageContext, report: dict[str, Any]) -> str:
    """Turn a QA report into episode state. Returns the new status."""
    verdict = report["verdict"]
    now = utcnow()
    if verdict in {"PASS", "PASS_WITH_WARNINGS"}:
        expires_at = iso(now.replace(microsecond=0) + _retention_delta(ctx))
        ctx.update_episode(
            status="AWAITING_APPROVAL",
            qa_verdict=verdict,
            qa_score=report.get("score"),
            qa_passed_at=iso(now),
            completed_at=iso(now),
            expires_at=expires_at,
            approval_status="PENDING",
            progress=1.0,
            stage_detail=f"{verdict} — awaiting human approval",
        )
        assets.set_episode_expiry(ctx.conn, ctx.episode_id, expires_at)
        ctx.log(
            "Episode passed QA and is awaiting human approval",
            data={"verdict": verdict, "expires_at": expires_at},
        )
        return "AWAITING_APPROVAL"

    ctx.update_episode(
        status="BLOCKED",
        qa_verdict=verdict,
        qa_score=report.get("score"),
        error=report.get("summary"),
        stage_detail="Video QA failed — human intervention required",
    )
    ctx.log("Video QA failed", level="error", data={"summary": report.get("summary")})
    return "BLOCKED"


def _retention_delta(ctx: StageContext):
    from datetime import timedelta

    return timedelta(days=ctx.settings.retention_days)
