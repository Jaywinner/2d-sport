# Architecture

## 1. Design constraints that shaped everything

| Constraint | Consequence |
| --- | --- |
| Works with the laptop switched off | Every long task runs in a worker process, not in the browser and not in a request handler |
| Free-first | Offline providers are the default; Gemini, R2 and hosting are opt-in through configuration |
| No Supabase | SQLite for metadata, S3-compatible object storage for media |
| Seven-day media only | Objects are registered with expiry; a scheduled cleanup enforces it |
| Nothing ships unreviewed | Image QA and video QA are pipeline stages, not optional buttons |
| Provider replaceability | `TextProvider`, `VisionProvider`, `ImageProvider`, `TTSProvider` and `StorageAdapter` interfaces |

## 2. Processes

```
api      uvicorn app.main:app        dashboard API, media delivery, auth
worker   python -m app.worker        job queue, pipeline, scheduled cleanup
render   subprocess: npx remotion    spawned by the worker for a single episode
web      next start                  dashboard UI + BFF proxy
```

Three OS processes share one SQLite file and one storage backend. The API never
renders; the worker never serves HTTP. A render that takes ten minutes therefore
cannot block a page load.

## 3. Backend modules

| Module | Responsibility |
| --- | --- |
| `app/settings.py` | Environment-backed configuration dataclasses, read at instantiation |
| `app/db.py` | Schema, connection helpers (WAL, busy timeout), migrations |
| `app/security.py` | Password hashing, session tokens, CSRF-safe cookie auth, API token |
| `app/jobs.py` | Episode and job creation, atomic claim, lease/heartbeat, retry policy |
| `app/assets.py` | Storage registry: save/read/delete, signed URLs, usage accounting, capacity guard |
| `app/storage/` | `base.py` interface, `local.py` filesystem adapter, `r2.py` S3 adapter |
| `app/providers/` | `base.py` interfaces, `gemini.py` REST adapters, `offline.py` deterministic dry-run providers |
| `app/schemas.py` | Pydantic models for research, script, storyboard, inspection results |
| `app/pipeline/content.py` | Research → script → storyboard, with prompt construction and validation |
| `app/pipeline/illustrations.py` | Prompt building, generation, inspection, scoring, regeneration, blocking, manual review |
| `app/pipeline/narration.py` | Scene-based TTS, text-hash caching, audio checks, manifest |
| `app/pipeline/render.py` | Remotion invocation, asset staging, audio assembly, FFmpeg mux |
| `app/pipeline/video_qa.py` | Container/stream/technical checks, frame extraction, vision inspection, verdict and expiry stamp |
| `app/pipeline/orchestrator.py` | Stage sequencing, correction loop, status transitions |
| `app/pipeline/context.py` | `StageContext`: connection, episode, job, providers, logging, progress |
| `app/media.py` | FFmpeg/FFprobe wrappers: loudness, music bed, contact sheets, frame extraction |
| `app/art.py`, `app/offline_art.py` | Art direction constants and the deterministic illustration generator |
| `app/retention.py` | Expiry rules, cleanup run, failure retries, admin status |
| `app/main.py` | HTTP API, auth dependencies, media routes, exception mapping |

## 4. Frontend

| Path | Responsibility |
| --- | --- |
| `app/page.tsx` | Dashboard: totals, storage, activity, recent episodes |
| `app/new/page.tsx` | Episode submission form |
| `app/episodes/[id]/page.tsx` | Workspace: stage timeline, illustration review, video preview, QA report, approval, downloads |
| `app/admin/page.tsx` | Storage cleanup status, delete failures, provider and config warnings |
| `app/login/page.tsx` | Password login |
| `app/api/auth/*` | Session cookie handling (httpOnly, sameSite) |
| `app/api/bff/[...path]/route.ts` | Server-side proxy that attaches `X-API-Token`; streams bytes unchanged |
| `app/api/media/[...key]/route.ts` | Media proxy so signed URLs never need to be exposed |
| `components/*`, `lib/*` | Shell, UI primitives, typed fetch helpers |

The BFF exists so the API token never reaches the browser. It reads responses as
`arrayBuffer`, not text, so MP4 downloads are byte-accurate.

## 5. Data model (SQLite)

```
episodes(id, title, topic, description, audience, tone, target_duration_sec,
         status, stage_detail, progress, provider_mode, is_pilot,
         qa_verdict, qa_score, qa_passed_at, expires_at, completed_at,
         approval_status, approved_by, approved_at, approval_note,
         video_key, video_size, video_duration_sec, deleted_at, error, ...)

jobs(id, episode_id, status, attempts, max_attempts, lease_until, last_heartbeat,
     reason, error, created_at, started_at, finished_at)

job_events(id, episode_id, level, message, data, created_at)   -- activity log + audit

research(episode_id, payload)      -- ResearchDoc incl. sourced claims
scripts(episode_id, payload)       -- ScriptDoc
storyboards(episode_id, payload, scene_count)

illustrations(id, episode_id, scene_id, attempt, prompt, characters,
              storage_key, status, score, critical_defects, feedback,
              reviewed_by, review_note, override, ...)

narration_segments(id, episode_id, scene_id, text_hash, text, storage_key,
                   duration_sec, voice, style, speed, checks, ...)

qa_reports(id, episode_id, kind, verdict, score, payload, created_at)

storage_objects(key, episode_id, kind, size_bytes, mime_type, created_at,
                expires_at, deleted_at, delete_attempts, last_error)

cleanup_runs(id, started_at, finished_at, status, deleted_count, failed_count,
             bytes_freed, details)

sessions(token_hash, email, expires_at)
```

Only metadata, prompts, scores, keys and sizes are stored. Blobs are in object
storage.

## 6. Job state machine

```
QUEUED
  → RESEARCHING → SCRIPTING → STORYBOARDING
  → GENERATING_IMAGES → INSPECTING_IMAGES
  → GENERATING_NARRATION
  → RENDERING → INSPECTING_VIDEO
  → AWAITING_APPROVAL
  → APPROVED → COMPLETED
```

Terminal or parked states: `FAILED` (error, retryable up to `JOB_MAX_ATTEMPTS`),
`BLOCKED` (needs a human: image QA, video QA, quota, missing credentials).

Claiming is atomic: a single `UPDATE ... WHERE status='QUEUED'` guarded by the
lease column, so two workers cannot take the same job. The worker heartbeats
every stage; a job whose lease expires is reclaimed and retried.

## 7. Illustration QA contract

```
scene → prompt (art direction + character refs + scene intent + previous feedback)
      → image → inspector
      → score = scene accuracy 25 + composition 20 + character 15
                + quality 15 + art direction 15 + technical 10
      → reject if score < threshold OR any critical defect
      → regenerate with feedback (max attempts), else BLOCKED
```

Critical defects override a high score: wrong subject, wrong scene, severe
anatomy, major character drift, unusable dimensions, watermarks, destructive text.
Only `APPROVED` or `MANUAL_APPROVED` images reach the renderer. Manual approval of
a critical defect requires `allow_override` plus a written justification, and is
recorded with the reviewer's identity.

## 8. Video QA contract

1. File exists and is non-trivial in size.
2. `ffprobe`: container, duration, video stream, audio stream, resolution, fps.
3. Frame extraction at scene midpoints plus a contact sheet.
4. Black-frame and frozen-frame detection with `ffmpeg` filters.
5. Loudness and clipping measurement (`ebur128`), silence detection.
6. Vision inspection of sampled frames against the script.
7. Verdict: `PASS`, `PASS_WITH_WARNINGS`, `FAIL`.
8. Only `PASS`/`PASS_WITH_WARNINGS` stamp `qa_passed_at` and the seven-day expiry.

## 9. Decisions and their reasons

* **SQLite over Postgres** — one always-on instance, zero cost, real transactions.
  The schema is plain SQL, so a Postgres move is mechanical.
* **Worker over request-time work** — renders exceed any serverless request limit.
* **BFF proxy over CORS + token in browser** — keeps the API token server-side.
* **Signed, short-lived media URLs plus an authenticated media route** — no bucket
  is ever public.
* **Offline providers as the default** — CI and development cost nothing and the
  UI never pretends a dry run is a real production.
* **Remotion over a Python animation library** — React components make tactical
  overlays and camera moves maintainable, and the same scene data can later drive
  a 9:16 composition.
