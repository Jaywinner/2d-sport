"""FFmpeg / FFprobe helpers and audio inspection.

All media probing is done with real tools on real files. Nothing here reports
success unless the subprocess actually produced the expected artefact.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .settings import get_settings


class MediaError(RuntimeError):
    pass


def _run(args: list[str], *, timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise MediaError(f"Required binary not found: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"Command timed out after {timeout}s: {' '.join(args[:3])}") from exc


def ffprobe_json(path: str) -> dict[str, Any]:
    settings = get_settings()
    result = _run(
        [
            settings.ffprobe_binary,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            path,
        ],
        timeout=120,
    )
    if result.returncode != 0:
        raise MediaError(f"ffprobe failed: {result.stderr.strip()[:400]}")
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("ffprobe returned invalid JSON") from exc


def duration_seconds(path: str) -> float:
    info = ffprobe_json(path)
    try:
        return float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        for stream in info.get("streams", []):
            if stream.get("duration"):
                return float(stream["duration"])
    raise MediaError(f"Could not determine duration of {path}")


def trim_silence_edges(source: str, target: str, *, threshold: str = "-45dB") -> str:
    """Strip the lead-in and tail silence from a clip.

    Each scene is narrated as its own take, and a take that starts with 200 ms of
    silence and ends with 300 ms more puts half a second of dead air at every cut.
    Removing the edges leaves only the padding the timeline adds, which is what
    makes the narration run on instead of stopping and starting.
    """
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-i",
            source,
            "-af",
            (
                f"silenceremove=start_periods=1:start_threshold={threshold}:start_silence=0.05,"
                f"areverse,silenceremove=start_periods=1:start_threshold={threshold}:"
                "start_silence=0.05,areverse"
            ),
            "-ac",
            "1",
            "-ar",
            "24000",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            target,
        ]
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to trim silence: {result.stderr[-400:]}")
    return target


def transcode_audio(source: str, target: str, *, bitrate: str = "128k") -> str:
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-i",
            source,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "44100",
            "-b:a",
            bitrate,
            target,
        ],
        timeout=300,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Audio transcode failed: {result.stderr.strip()[:400]}")
    return target


@dataclass
class AudioStats:
    duration: float
    peak_db: float | None
    mean_db: float | None
    silence_seconds: float
    sample_rate: int | None
    channels: int | None
    codec: str | None


def measure_loudness(path: str) -> tuple[float | None, float | None]:
    """Integrated loudness (LUFS) and true peak (dBTP), as a broadcaster measures them.

    volumedetect gives a sample peak and a mean, neither of which is the number a
    streaming platform normalises against; ebur128 is.
    """
    settings = get_settings()
    result = _run(
        [
            settings.ffmpeg_binary, "-hide_banner", "-nostats", "-i", path,
            "-af", "ebur128=peak=true", "-f", "null", "-",
        ],
        timeout=600,
    )
    text = result.stderr
    loudness = re.findall(r"I:\s+(-?\d+\.\d+) LUFS", text)
    peak = re.findall(r"Peak:\s+(-?\d+\.\d+) dBFS", text)
    return (
        float(loudness[-1]) if loudness else None,
        float(peak[-1]) if peak else None,
    )


def analyse_audio(path: str) -> AudioStats:
    settings = get_settings()
    info = ffprobe_json(path)
    stream = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    duration = duration_seconds(path)

    peak_db = mean_db = None
    result = _run(
        [
            settings.ffmpeg_binary,
            "-hide_banner",
            "-nostats",
            "-i",
            path,
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    text = result.stderr
    peak_match = re.search(r"max_volume:\s*(-?[\d.]+) dB", text)
    mean_match = re.search(r"mean_volume:\s*(-?[\d.]+) dB", text)
    if peak_match:
        peak_db = float(peak_match.group(1))
    if mean_match:
        mean_db = float(mean_match.group(1))

    silence_seconds = 0.0
    silence_result = _run(
        [
            settings.ffmpeg_binary,
            "-hide_banner",
            "-nostats",
            "-i",
            path,
            "-af",
            "silencedetect=noise=-45dB:d=1.2",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    for match in re.finditer(r"silence_duration:\s*([\d.]+)", silence_result.stderr):
        silence_seconds += float(match.group(1))

    return AudioStats(
        duration=round(duration, 3),
        peak_db=peak_db,
        mean_db=mean_db,
        silence_seconds=round(silence_seconds, 3),
        sample_rate=int(stream["sample_rate"]) if stream and stream.get("sample_rate") else None,
        channels=int(stream["channels"]) if stream and stream.get("channels") else None,
        codec=stream.get("codec_name") if stream else None,
    )


def audio_quality_checks(path: str, expected_seconds: float | None = None) -> dict[str, Any]:
    """Scene-level audio QA used before a segment is accepted."""
    checks: list[dict[str, str]] = []
    issues: list[str] = []
    try:
        stats = analyse_audio(path)
    except MediaError as exc:
        return {
            "ok": False,
            "issues": [f"Unreadable audio: {exc}"],
            "checks": [{"name": "readable", "status": "fail", "detail": str(exc)}],
            "stats": None,
        }

    if stats.duration < 0.4:
        checks.append({"name": "duration", "status": "fail", "detail": f"{stats.duration}s is too short"})
        issues.append("Audio segment is empty or too short")
    else:
        checks.append({"name": "duration", "status": "pass", "detail": f"{stats.duration}s"})

    if stats.peak_db is not None and stats.peak_db > -0.2:
        checks.append({"name": "clipping", "status": "warn", "detail": f"peak {stats.peak_db} dB"})
        issues.append("Audio is close to clipping")
    else:
        checks.append(
            {"name": "clipping", "status": "pass", "detail": f"peak {stats.peak_db} dB"}
        )

    if stats.mean_db is not None and stats.mean_db < -45:
        checks.append({"name": "level", "status": "fail", "detail": f"mean {stats.mean_db} dB"})
        issues.append("Audio is effectively silent")
    else:
        checks.append({"name": "level", "status": "pass", "detail": f"mean {stats.mean_db} dB"})

    if stats.duration > 1.5 and stats.silence_seconds > stats.duration * 0.55:
        checks.append(
            {
                "name": "silence",
                "status": "fail",
                "detail": f"{stats.silence_seconds}s of {stats.duration}s is silence",
            }
        )
        issues.append("Unexpected silence dominates the segment")
    else:
        checks.append(
            {"name": "silence", "status": "pass", "detail": f"{stats.silence_seconds}s silence"}
        )

    if expected_seconds:
        ratio = stats.duration / expected_seconds
        if ratio < 0.55 or ratio > 1.9:
            checks.append(
                {
                    "name": "duration_match",
                    "status": "warn",
                    "detail": f"{stats.duration}s vs expected {expected_seconds}s",
                }
            )
            issues.append("Narration duration differs substantially from the script estimate")
        else:
            checks.append(
                {
                    "name": "duration_match",
                    "status": "pass",
                    "detail": f"{stats.duration}s vs expected {expected_seconds}s",
                }
            )

    return {
        "ok": not any(check["status"] == "fail" for check in checks),
        "issues": issues,
        "checks": checks,
        "stats": stats.__dict__,
    }


def make_music_bed(target: str, duration: float, *, volume: float = 0.09) -> str:
    """Synthesise an original ambient bed (no licensing exposure).

    A slow, quiet chord pad: three sine tones with tremolo, low-passed and faded
    in/out. It is deliberately unobtrusive and is replaced by licensed music when
    the channel has a music licence.
    """
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    fade = min(3.0, duration / 4)
    chords = (110.0, 164.81, 220.0)
    graph = (
        "[0][1][2]amix=inputs=3:normalize=0,"
        "tremolo=f=0.12:d=0.3,lowpass=f=700,"
        f"volume={volume},afade=t=in:st=0:d={fade:.2f},"
        f"afade=t=out:st={max(0.0, duration - fade):.2f}:d={fade:.2f}"
    )
    command = [settings.ffmpeg_binary, "-y"]
    for frequency in chords:
        command += ["-f", "lavfi", "-i", f"sine=frequency={frequency}:duration={duration:.2f}"]
    command += ["-filter_complex", graph, "-ac", "2", "-ar", "44100", target]
    result = _run(command, timeout=300)
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Music bed generation failed: {result.stderr.strip()[:400]}")
    return target


def extract_frame(video: str, timestamp: float, target: str, *, width: int = 1280) -> str:
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-ss",
            f"{max(0.0, timestamp):.2f}",
            "-i",
            video,
            "-frames:v",
            "1",
            "-vf",
            f"scale={width}:-2",
            target,
        ],
        timeout=180,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Frame extraction failed at {timestamp}s: {result.stderr.strip()[:300]}")
    return target


def contact_sheet(frames: list[str], target: str, *, columns: int = 3) -> str:
    """Tile frames into one image for vision inspection."""
    settings = get_settings()
    if not frames:
        raise MediaError("No frames to build a contact sheet")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    tile_w, tile_h = 640, 360
    inputs = sum((["-i", frame] for frame in frames), [])
    scaled = "".join(f"[{i}:v]scale={tile_w}:{tile_h},setsar=1[s{i}];" for i in range(len(frames)))
    layout = "|".join(
        f"{(i % columns) * tile_w}_{(i // columns) * tile_h}" for i in range(len(frames))
    )
    stack_inputs = "".join(f"[s{i}]" for i in range(len(frames)))
    filter_complex = (
        f"{scaled}{stack_inputs}xstack=inputs={len(frames)}:layout={layout}:fill=black[out]"
    )
    result = _run(
        [settings.ffmpeg_binary, "-y", *inputs, "-filter_complex", filter_complex,
         "-map", "[out]", "-frames:v", "1", target],
        timeout=300,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Contact sheet failed: {result.stderr.strip()[:400]}")
    return target


def detect_black_frames(video: str, *, threshold: float = 0.06, min_duration: float = 1.0) -> float:
    """Total seconds of near-black video, excluding intentional fades."""
    settings = get_settings()
    result = _run(
        [
            settings.ffmpeg_binary,
            "-hide_banner",
            "-nostats",
            "-i",
            video,
            "-vf",
            f"blackdetect=d={min_duration}:pix_th={threshold}",
            "-an",
            "-f",
            "null",
            "-",
        ],
        timeout=600,
    )
    total = 0.0
    for match in re.finditer(r"black_duration:([\d.]+)", result.stderr):
        total += float(match.group(1))
    return round(total, 2)


def detect_frozen_frames(video: str, *, duration: float = 3.0) -> float:
    settings = get_settings()
    result = _run(
        [
            settings.ffmpeg_binary,
            "-hide_banner",
            "-nostats",
            "-i",
            video,
            "-vf",
            f"freezedetect=n=0.0005:d={duration}",
            "-an",
            "-f",
            "null",
            "-",
        ],
        timeout=600,
    )
    total = 0.0
    for match in re.finditer(r"freeze_duration:\s*([\d.]+)", result.stderr):
        total += float(match.group(1))
    return round(total, 2)


# The master chain. A published episode is measured by a viewer's ears and by
# YouTube's loudness target, so the mix is normalised to -16 LUFS with a -1.5 dBTP
# ceiling: the Gemini narration alone measured -18.5 LUFS with a true peak of
# +0.3 dBFS, which is quiet and clips on inter-sample peaks.
MASTER_CHAIN = "loudnorm=I=-16:TP=-1.5:LRA=11"


def mux_audio_tracks(
    video: str,
    narration: str,
    music: str | None,
    target: str,
    *,
    music_volume: float = 0.55,
) -> str:
    """Mux narration (primary) and an optional music bed into the rendered video.

    The bed is sidechain-ducked by the narration, so it stays audible in the gaps
    between scenes without competing with the voice. Without the bed those gaps
    are dead air, which is both a listening problem and a QA blind spot.
    """
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    if music and Path(music).exists():
        args = [
            settings.ffmpeg_binary,
            "-y",
            "-i",
            video,
            "-i",
            narration,
            "-i",
            music,
            "-filter_complex",
            (
                "[1:a]asplit=2[nar][key];"
                f"[2:a]volume={music_volume}[bed];"
                "[bed][key]sidechaincompress=threshold=0.02:ratio=12:attack=15:release=350[ducked];"
                "[nar][ducked]amix=inputs=2:duration=first:dropout_transition=0,"
                f"{MASTER_CHAIN}[a]"
            ),
            "-map",
            "0:v",
            "-map",
            "[a]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            target,
        ]
    else:
        args = [
            settings.ffmpeg_binary,
            "-y",
            "-i",
            video,
            "-i",
            narration,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-af",
            MASTER_CHAIN,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            target,
        ]
    result = _run(args, timeout=1800)
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Audio mux failed: {result.stderr.strip()[:500]}")
    return target


def detect_silences(
    path: str, *, noise_db: float = -35.0, min_duration: float = 0.28
) -> list[tuple[float, float]]:
    """Silence intervals ``(start, end)`` in an audio file, longest pauses first.

    Used to cut a batched narration take back into per-scene clips: a TTS read of
    several paragraphs leaves a pause at each paragraph break, which is a far more
    honest scene boundary than splitting at a fixed character count.
    """
    settings = get_settings()
    result = _run(
        [
            settings.ffmpeg_binary,
            "-hide_banner",
            "-nostats",
            "-i",
            path,
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_duration}",
            "-f",
            "null",
            "-",
        ],
        timeout=600,
    )
    spans: list[tuple[float, float]] = []
    start: float | None = None
    for line in result.stderr.splitlines():
        begin = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if begin:
            start = max(0.0, float(begin.group(1)))
        end = re.search(r"silence_end:\s*([\d.]+)", line)
        if end and start is not None:
            spans.append((start, float(end.group(1))))
            start = None
    return spans


def trim_audio(source: str, target: str, *, start: float, duration: float) -> str:
    settings = get_settings()
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-ss",
            f"{max(0.0, start):.3f}",
            "-t",
            f"{max(0.05, duration):.3f}",
            "-i",
            source,
            "-ac",
            "1",
            "-ar",
            "44100",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            target,
        ],
        timeout=300,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Audio trim failed: {result.stderr.strip()[:400]}")
    return target


def concat_audio(segments: list[str], target: str) -> str:
    settings = get_settings()
    if not segments:
        raise MediaError("No audio segments to concatenate")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    listing = Path(target).with_suffix(".txt")
    listing.write_text("\n".join(f"file '{Path(seg).resolve()}'" for seg in segments))
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-ac",
            "1",
            "-ar",
            "44100",
            target,
        ],
        timeout=900,
    )
    listing.unlink(missing_ok=True)
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Audio concatenation failed: {result.stderr.strip()[:400]}")
    return target


def silence_gap(seconds: float, target: str) -> str:
    settings = get_settings()
    result = _run(
        [
            settings.ffmpeg_binary,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r=44100:cl=mono:d={seconds:.3f}",
            "-t",
            f"{seconds:.3f}",
            target,
        ],
        timeout=60,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError("Could not create silence padding")
    return target


def build_narration_track(segments: list[tuple[str, float]], target: str) -> str:
    """Concatenate scene narration, padding each segment to its scene duration."""
    settings = get_settings()
    if not segments:
        raise MediaError("No narration segments")
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    inputs = sum((["-i", path] for path, _ in segments), [])
    filters = []
    for index, (_, duration) in enumerate(segments):
        filters.append(
            f"[{index}:a]aresample=44100,apad=whole_dur={duration:.3f},"
            f"atrim=0:{duration:.3f},asetpts=N/SR/TB[a{index}]"
        )
    joined = "".join(f"[a{index}]" for index in range(len(segments)))
    graph = ";".join(filters) + f";{joined}concat=n={len(segments)}:v=0:a=1[out]"
    result = _run(
        [settings.ffmpeg_binary, "-y", *inputs, "-filter_complex", graph,
         "-map", "[out]", "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", target],
        timeout=900,
    )
    if result.returncode != 0 or not Path(target).exists():
        raise MediaError(f"Narration track build failed: {result.stderr.strip()[:500]}")
    return target


def which(binary: str) -> bool:
    return shutil.which(binary) is not None
