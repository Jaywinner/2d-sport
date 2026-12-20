"""Background worker: claims jobs, runs the pipeline, runs scheduled cleanup.

Run with::

    python -m app.worker

It is a separate process from the API so a long render never blocks the dashboard,
and it keeps working when no browser is open.
"""

from __future__ import annotations

import json
import logging
import signal
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any

from . import jobs, retention
from .db import connect, init_db
from .pipeline.orchestrator import BlockedError, run_episode_pipeline
from . import runtime_config
from .providers.base import ProviderError, ProviderUnavailable
from .security import iso
from .settings import get_settings

log = logging.getLogger("fss.worker")
_running = True


def _handle_signal(signum: int, _frame: Any) -> None:
    global _running
    log.info("Received signal %s, finishing current task before exit", signum)
    _running = False


def _next_provider_reset(now: datetime | None = None) -> datetime:
    """The next daily allowance reset, a few minutes past midnight UTC.

    Workers AI and Gemini both meter by the UTC day. The margin covers the gap
    between the clock turning over and the provider releasing the counter.
    """
    now = now or datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return tomorrow


def process_job(job: dict[str, Any]) -> None:
    settings = get_settings()
    with connect() as conn:
        try:
            result = run_episode_pipeline(conn, job["episode_id"], job["id"])
            jobs.finish_job(conn, job["id"], "COMPLETED", None)
            log.info("Job %s finished: %s", job["id"], result.get("status"))
        except BlockedError as exc:
            jobs.finish_job(conn, job["id"], "BLOCKED", str(exc))
            conn.execute(
                "UPDATE episodes SET status='BLOCKED', error=?, stage_detail=?, updated_at=? WHERE id=?",
                (str(exc)[:2000], str(exc)[:300], iso(), job["episode_id"]),
            )
            conn.execute(
                "INSERT INTO job_events(job_id, episode_id, level, message, created_at) VALUES(?,?,?,?,?)",
                (job["id"], job["episode_id"], "error", str(exc), iso()),
            )
            log.warning("Job %s blocked: %s", job["id"], exc)
        except ProviderUnavailable as exc:
            resume_at = getattr(exc, "resume_at", None)
            if exc.reason == "budget" and resume_at is not None:
                # The studio spent its own daily allowance, so the work is not
                # broken — it is early. Park the job until the counter resets; the
                # reply cache means the resumed run does not pay for finished scenes.
                jobs.defer_job(conn, job["id"], iso(resume_at), str(exc))
                conn.execute(
                    "UPDATE episodes SET status='QUEUED', error=?, stage_detail=?, updated_at=? "
                    "WHERE id=?",
                    (
                        str(exc)[:2000],
                        f"Paused until {resume_at.strftime('%Y-%m-%d %H:%M UTC')}: {exc}",
                        iso(),
                        job["episode_id"],
                    ),
                )
                conn.execute(
                    "INSERT INTO job_events(job_id, episode_id, level, message, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (job["id"], job["episode_id"], "warn", f"Deferred: {exc}", iso()),
                )
                log.warning("Job %s deferred until %s: %s", job["id"], resume_at, exc)
                return
            if exc.reason == "quota":
                # The provider's own free allowance is spent, not the studio's. It
                # resets on a daily boundary, so park the job and let it resume by
                # itself: the operator should not have to remember to press retry
                # while their laptop is off. Credentials are the opposite case and
                # stay blocked, because no amount of waiting fixes a wrong key.
                resume_at = _next_provider_reset()
                jobs.defer_job(conn, job["id"], iso(resume_at), str(exc))
                conn.execute(
                    "UPDATE episodes SET status='QUEUED', error=?, stage_detail=?, updated_at=? "
                    "WHERE id=?",
                    (
                        str(exc)[:2000],
                        f"Waiting for the provider allowance to reset at "
                        f"{resume_at.strftime('%Y-%m-%d %H:%M UTC')}",
                        iso(),
                        job["episode_id"],
                    ),
                )
                conn.execute(
                    "INSERT INTO job_events(job_id, episode_id, level, message, created_at) "
                    "VALUES(?,?,?,?,?)",
                    (
                        job["id"],
                        job["episode_id"],
                        "warn",
                        f"Provider quota spent; resuming at "
                        f"{resume_at.strftime('%Y-%m-%d %H:%M UTC')}",
                        iso(),
                    ),
                )
                log.warning("Job %s waiting for provider quota reset at %s", job["id"], resume_at)
                return
            jobs.finish_job(conn, job["id"], "BLOCKED", str(exc))
            conn.execute(
                "UPDATE episodes SET status='BLOCKED', error=?, stage_detail=?, updated_at=? WHERE id=?",
                (
                    f"Provider unavailable ({exc.reason}): {exc}",
                    "Paused: provider unavailable",
                    iso(),
                    job["episode_id"],
                ),
            )
            log.error("Job %s paused, provider unavailable: %s", job["id"], exc)
        except ProviderError as exc:
            attempts = int(job.get("attempts") or 1)
            max_attempts = int(job.get("max_attempts") or settings.job_max_attempts)
            if exc.retryable and attempts < max_attempts:
                # A free-tier 503 arrives in bursts that last minutes. Requeueing at
                # once walks straight back into the same spike, so the job waits
                # longer each time; the reply cache means it resumes where it stopped.
                wait = min(120 * attempts, 600)
                resume_at = datetime.now(timezone.utc) + timedelta(seconds=wait)
                jobs.defer_job(conn, job["id"], iso(resume_at), str(exc))
                conn.execute(
                    "UPDATE episodes SET status='QUEUED', error=?, stage_detail=?, updated_at=? "
                    "WHERE id=?",
                    (
                        str(exc)[:2000],
                        f"Waiting out a provider error until "
                        f"{resume_at.strftime('%H:%M UTC')} ({attempts}/{max_attempts})",
                        iso(),
                        job["episode_id"],
                    ),
                )
                log.warning(
                    "Job %s deferred %ss after provider error (%s/%s): %s",
                    job["id"], wait, attempts, max_attempts, exc,
                )
            else:
                jobs.finish_job(conn, job["id"], "FAILED", str(exc))
                conn.execute(
                    "UPDATE episodes SET status='FAILED', error=?, updated_at=? WHERE id=?",
                    (str(exc)[:2000], iso(), job["episode_id"]),
                )
                log.error("Job %s failed: %s", job["id"], exc)
        except Exception as exc:  # noqa: BLE001 - a worker must never die on one job
            jobs.finish_job(conn, job["id"], "FAILED", str(exc))
            conn.execute(
                "UPDATE episodes SET status='FAILED', error=?, updated_at=? WHERE id=?",
                (str(exc)[:2000], iso(), job["episode_id"]),
            )
            conn.execute(
                "INSERT INTO job_events(job_id, episode_id, level, message, data, created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    job["id"],
                    job["episode_id"],
                    "error",
                    "Unhandled pipeline error",
                    json.dumps({"traceback": traceback.format_exc()[-3000:]}),
                    iso(),
                ),
            )
            log.exception("Job %s crashed", job["id"])


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    init_db()
    log.info(
        "Worker started (provider_mode=%s, storage=%s, retention=%sd)",
        runtime_config.provider_mode(),
        settings.storage_backend,
        settings.retention_days,
    )
    last_cleanup = 0.0
    while _running:
        with connect() as conn:
            recovered = jobs.recover_stale_jobs(conn)
            if recovered:
                log.info("Re-queued %s stale job(s)", recovered)
            job = jobs.claim_next_job(conn)
        if job:
            process_job(job)
            continue
        if time.time() - last_cleanup > settings.cleanup_interval_seconds:
            try:
                with connect() as conn:
                    result = retention.run_cleanup(conn)
                log.info("Cleanup run: %s", result)
            except Exception:  # noqa: BLE001 - cleanup must not kill the worker
                log.exception("Cleanup failed")
            last_cleanup = time.time()
        time.sleep(settings.worker_poll_seconds)
    log.info("Worker stopped")


if __name__ == "__main__":
    main()
