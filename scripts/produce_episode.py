#!/usr/bin/env python3
"""Produce one episode without the dashboard.

The worker is the normal way to run the pipeline, but a CI job or a cron host
needs a single command that returns when the episode is finished. This runs the
same job queue and the same pipeline in-process, then reports the outcome and the
path of the rendered video.

    python scripts/produce_episode.py --topic "Why does everyone want to play like Pep Guardiola?"
    python scripts/produce_episode.py --topic "..." --duration 45 --out /tmp/episode

Exit codes: 0 finished and awaiting approval, 1 failed or blocked, 2 nothing ran.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app import jobs  # noqa: E402
from app.db import connect, init_db  # noqa: E402
from app.settings import get_settings  # noqa: E402
from app.worker import process_job  # noqa: E402

TERMINAL = {"AWAITING_APPROVAL", "APPROVED", "FAILED", "BLOCKED", "COMPLETED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", default=None)
    parser.add_argument(
        "--report",
        metavar="EPISODE_ID",
        default=None,
        help="skip production and report on an episode that already ran",
    )
    parser.add_argument("--description", default=None)
    parser.add_argument("--audience", default="ordinary football fans")
    parser.add_argument("--tone", default="documentary")
    parser.add_argument(
        "--duration",
        type=int,
        default=600,
        help="target narration length in seconds (600 = 10 minutes)",
    )
    parser.add_argument("--instructions", default=None)
    parser.add_argument("--out", default=None, help="copy the finished MP4 here")
    parser.add_argument("--timeout", type=int, default=7200)
    args = parser.parse_args()

    settings = get_settings()
    init_db()

    if args.report:
        episode_id = args.report
    elif not args.topic:
        parser.error("--topic is required unless --report is used")

    deadline = time.time() + args.timeout

    if not args.report:
        with connect() as conn:
            episode_id = jobs.create_episode(
                conn,
                topic=args.topic,
                description=args.description,
                audience=args.audience,
                tone=args.tone,
                target_duration_sec=args.duration,
                extra_instructions=args.instructions,
                provider_mode=settings.provider_mode,
            )
        print(f"episode  : {episode_id}")
        print(
            f"providers: mode={settings.provider_mode} "
            f"image={settings.image_provider or '(follow)'}"
        )

    while not args.report and time.time() < deadline:
        with connect() as conn:
            job = jobs.claim_next_job(conn)
        if job is None:
            with connect() as conn:
                row = conn.execute(
                    "SELECT status FROM episodes WHERE id=?", (episode_id,)
                ).fetchone()
            if row is None or row["status"] in TERMINAL:
                break
            time.sleep(2)
            continue
        process_job(job)

    with connect() as conn:
        row = conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        if row is None:
            print("episode row disappeared", file=sys.stderr)
            return 2
        episode = dict(row)
        # Every attempt is kept so a rejected image and its replacement are both
        # visible; the summary reports the highest attempt per scene.
        images = conn.execute(
            "SELECT scene_id, status, score, attempt, provider, critical_defects, feedback"
            " FROM illustrations WHERE episode_id=? ORDER BY scene_id, attempt",
            (episode_id,),
        ).fetchall()

    print(f"status   : {episode['status']}")
    print(f"qa       : {episode.get('qa_verdict')} ({episode.get('qa_score')})")
    if episode.get("error"):
        print(f"error    : {episode['error'][:800]}")
    approved = [dict(i) for i in images]
    if approved:
        print(f"images   : {len(approved)} scenes")
        for image in approved:
            print(
                f"  {image['scene_id']:<6} attempt {image['attempt']} "
                f"{image['status']:<10} score={image['score']} provider={image['provider']}"
            )
            # The reason matters more than the number: it is what tells a reader
            # whether the artwork or the inspector is at fault.
            if image["status"] not in {"APPROVED", "MANUAL_APPROVED"}:
                if image["critical_defects"] and image["critical_defects"] != "[]":
                    print(f"         defects: {image['critical_defects'][:200]}")
                if image["feedback"]:
                    print(f"         why: {image['feedback'][:400]}")

    video_key = episode.get("video_key")
    if video_key:
        source = Path(settings.storage_dir) / video_key
        print(f"video    : {source} ({episode.get('video_size')} bytes)")
        if args.out:
            target = Path(args.out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            print(f"copied   : {target}")
        print(f"expires  : {episode.get('expires_at')}")
    else:
        print("video    : none produced")

    summary = {
        "episode_id": episode_id,
        "status": episode["status"],
        "qa_verdict": episode.get("qa_verdict"),
        "qa_score": episode.get("qa_score"),
        "video_key": video_key,
        "video_size": episode.get("video_size"),
        "expires_at": episode.get("expires_at"),
        "error": episode.get("error"),
    }
    Path("/tmp/episode-summary.json").write_text(json.dumps(summary, indent=2))
    return 0 if episode["status"] in {"AWAITING_APPROVAL", "APPROVED", "COMPLETED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
