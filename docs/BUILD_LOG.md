# Build log

A phase-by-phase record of what was built, what was actually run, and what is
still missing. "Tested" means a command was executed in this environment and its
output observed. Anything that needs an account we do not have is listed as
unverified, not as done.

Environment: Linux container, Python 3.13 venv, Node 20, FFmpeg, espeak-ng,
Chromium via Remotion, Docker (with `sudo`).

---

## Phase 1 — Foundation

Built: repository layout (`backend/`, `frontend/`, `remotion/`, `docker/`,
`scripts/`, `docs/`), FastAPI app with session-cookie auth and a shared
`BACKEND_API_TOKEN` for the BFF, SQLite schema (`episodes`, `jobs`, `scripts`,
`storyboards`, `illustrations`, `narration_segments`, `storage_objects`,
`cleanup_runs`, `audit_log`, `sessions`), settings module with every value
env-driven, `.env.example`, `.gitignore`, README.

Tested: `pytest` auth and API suites; `curl /api/health` returns storage and
provider status.

## Phase 2 — Visual engine

Built: Remotion composition at 1920x1080/30fps, scene components (illustration
plate with camera moves, lower third, scene counter, tactical overlay, stats,
timeline), art-direction tokens matching `docs/ART_DIRECTION.md`, offline flat
vector renderer in Pillow for deterministic artwork without a key.

Tested: `npx tsc --noEmit` in `remotion/`; renders produced inside Docker and
locally.

## Phase 3 — Illustration generation and QA

Built: prompt composition (`app/art.py`) including art direction, character
blocks and the previous rejection feedback; `illustrations` pipeline with a
100-point rubric, critical defects, a 90-point threshold, a three-attempt budget
and `BLOCKED` escalation; manual review with recorded override; per-scene
`image_qa_status` written back into the storyboard.

Tested: `tests/test_illustrations.py` — rejection on attempt 1, regeneration with
different prompt, blocking after the budget, override requires a note.

Demonstrated: in a live run, S01 attempt 1 scored 52/100 with critical
`watermark`, attempt 2 scored 92/100 and was approved. The review UI shows both.

## Phase 4 — Content engine

Built: research with per-claim sources and confidence, disagreement handling,
script with a seconds-based word budget, storyboard as validated JSON (scene id,
duration, visual brief, characters, animation, camera, on-screen text, tactical
diagram, research refs, QA status).

Tested: `tests/test_content.py`; schema validation rejects malformed storyboards.

## Phase 5 — Narration

Built: Gemini TTS adapter plus an espeak-ng offline adapter, per-scene segments
with a manifest, caching keyed by text hash and voice settings, audio analysis
(duration, peak, silence) before a segment is accepted.

Tested: `tests/` narration cases; live run produced five scene MP3s plus a
stitched narration track that QA measured at 92% coverage.

## Phase 6 — Video engine

Built: render plan from approved illustrations and narration, Remotion render,
FFmpeg mux with a synthesised music bed and sidechain ducking, minimum scene
duration so narration never overruns a scene.

Tested: renders at 45s and 63s targets; `ffprobe` confirms h264/aac, 1920x1080,
30fps.

## Phase 7 — Video QA

Built: container/stream/resolution/fps/duration/size checks, black-frame and
frozen-frame detection, audio level/clipping/continuity, narration coverage,
representative frame extraction, contact sheets, vision inspection, verdicts
`PASS` / `PASS_WITH_WARNINGS` / `FAIL`, a bounded correction loop that invalidates
only the flagged scenes and re-renders, and a stored QA report.

Tested: `tests/test_video_qa.py`, plus the end-to-end suite.

Two real defects were found and fixed here:

* **Contact-sheet padding read as blank frames.** A sheet holding fewer frames
  than the 3x2 grid was reported as having blank tiles, so a valid render failed
  QA. The frame count and grid now travel with the sheet, and the inspector only
  examines cells that hold a frame. Regression test:
  `test_offline_inspector_ignores_unused_grid_cells`.
* **Correction rounds could not regenerate images.** After QA flagged scenes, the
  illustrations were superseded and the next attempt immediately exhausted the
  three-attempt budget, blocking every scene. Illustrations now carry a
  `correction_round`, so each correction round gets a fresh budget. Regression
  test: `test_video_qa_correction_round_gets_a_fresh_image_budget`.

## Phase 8 — Dashboard

Built: mobile-first Next.js dashboard — studio overview (counts, storage,
activity), commission screen with the pilot preset, episode workspace (stage
timeline, video preview, QA checks, illustration attempts with scores and
feedback, narration, sources, script/storyboard, system log), approve/reject,
delete-now, downloads, and an admin page (storage by kind, cleanup runs,
provider and QA gate settings, object list with expiry).

Tested by hand in a browser against a live API and worker: sign in, create the
pilot, watch it reach `AWAITING_APPROVAL`, download the MP4 (12,402,828 bytes,
53.37s, `video/mp4`) and the asset bundle (17 MB zip with research, script,
storyboard, all illustrations, narration, music, QA report), approve with a note,
open the admin page, then delete the media and confirm 21 objects soft-deleted
and zero files left on disk.

Responsive check: login screen captured at 390x900; nav collapses to a mobile
menu and grids step down at `sm`/`lg`.

## Phase 9 — Temporary storage

Built: storage interface (`upload`, `download`, `delete`, `exists`, `stat`,
`list`, signed URLs, expiry) with local and R2 implementations, `expires_at` set
when QA passes, cleanup worker for expired and failed/abandoned jobs, per-object
delete attempts and error capture, capacity guard that pauses new jobs, admin
visibility.

Tested: `tests/test_storage.py`, `tests/test_retention.py` — expiry is computed
from completion, active jobs are skipped, deletion is retry-safe, failed jobs use
a separate 48-hour policy.

## Phase 10 — Cloud deployment

Built: multi-stage backend image (Node, Chromium, Remotion, FFmpeg, espeak-ng,
non-root user), standalone Next.js image, compose file with `api`, `worker` and
`web` sharing a volume, `docs/DEPLOYMENT.md`.

Tested: `docker build` for both images; `docker compose config`; a container run
of the full pipeline ending `AWAITING_APPROVAL` with QA `PASS` 100, 53.37s,
11.8 MB; the standalone web container serving `/login` with HTTP 200.

Not tested: a real VM, DNS/TLS, a real R2 bucket, Gemini, YouTube.

## Phase 11 — YouTube

Prepared, not wired: `docs/YOUTUBE_COMPLIANCE.md` documents originality,
copyright, reuse, synthetic-content disclosure, music and footage licensing, and
monetisation. The admin page reports publishing as "not configured". No upload
code path exists, so nothing can publish itself.

---

## Current test status

```
backend:  pytest                     49 passed, 1 skipped
backend:  RUN_E2E=1 pytest e2e       1 passed (real render + QA, ~2 min)
frontend: npm run build              passed (type-checked, 8 routes)
remotion: npx tsc --noEmit           passed
docker:   backend + frontend images  built, pipeline and web smoke-tested
```

## Known gaps

* Gemini adapters have never run against a live key. Model names are settings.
* R2 adapter is written against the S3-compatible API but has not been exercised
  against a real bucket; the local adapter carries the tests.
* No YouTube upload implementation, by design until compliance review.
* Offline artwork and narration are placeholders for pipeline verification.

## Next milestone

Deploy to a free-tier VM with an R2 bucket, run one episode with `PROVIDER_MODE=gemini`,
and record the first live QA report here.

### Post-build polish: deleted media must not look like a broken render

- **Implemented.** After `delete-now`, illustration and narration rows keep their
  QA/review history but lose their `storage_key`, so the API stops advertising
  files that no longer exist. The episode page says the media was deleted instead
  of "No rendered video yet", hides approve/regenerate/save once the files are
  gone, and shows a "File no longer stored" tile rather than a broken image.
- **Files.** `backend/app/main.py` (delete path), `backend/tests/test_api.py`
  (`test_delete_now_stops_handing_out_dead_asset_keys`), `backend/tests/conftest.py`
  (pins `ADMIN_EMAIL`, clears `GEMINI_API_KEY` so the suite cannot inherit a
  developer shell), `frontend/app/episodes/[id]/page.tsx`, `scripts/preflight.py`,
  `docs/DEPLOYMENT.md`, `README.md`, `CONTRIBUTING.md`.
- **Tests.** Full suite: 49 passed, 1 skipped. Frontend: `tsc --noEmit` clean and
  `next build` succeeds. Live check on a fresh offline pilot: 30 objects deleted,
  video and illustration URLs went 200 → 404, 0 files left, QA report retained,
  and the rendered page showed the deleted-state copy.
- **Remaining.** Nothing outstanding for this change.


### Provider split: Gemini narration with Cloudflare Workers AI illustrations

The pilot exposed the honest gap between the offline dry run and real output:
placeholder artwork and espeak-ng narration. Fixing that turned into a provider
decision, because checking current pricing showed the two capabilities are not
free in the same place — Gemini TTS is "free of charge" on the free tier, while
every Gemini image model is listed as "Not available" there.

- **Implemented.** `IMAGE_PROVIDER` selects the illustration vendor independently
  of `PROVIDER_MODE`, so the production setup is Gemini (research, script,
  storyboard, vision, narration) plus Cloudflare Workers AI (illustrations).
  `app/providers/cloudflare.py` talks to
  `POST /accounts/{id}/ai/run/{model}`, handles both the JSON reply shape and raw
  image bytes, sends `width`/`height` only to models that accept them, uses
  multipart plus reference images for `flux-2-*`, fits prompts to Cloudflare's
  2048-character cap while keeping the head and the style tail, and maps 401/403
  to a credentials block and 429 to a quota block instead of retrying forever.
  Seeds are derived from scene id and attempt, so a retry varies while a re-run
  does not drift.
- **Also changed.** `ProviderBundle.is_simulated` now follows the providers
  themselves rather than the mode string, so a mixed setup is reported honestly;
  episodes expose a `providers` object naming the vendor behind each asset;
  illustration filenames follow the real mime type (Workers AI returns JPEG);
  the prompt builder now warns the model that the frame is centre-cropped to
  16:9, because `flux-1-schnell` only emits square images.
- **Files.** `backend/app/providers/cloudflare.py` (new),
  `backend/app/providers/__init__.py`, `backend/app/providers/base.py`,
  `backend/app/settings.py`, `backend/app/art.py`,
  `backend/app/pipeline/illustrations.py`, `backend/app/main.py`,
  `backend/tests/test_cloudflare_provider.py` (new, 13 tests),
  `backend/tests/test_provider_selection.py` (new, 7 tests),
  `frontend/app/episodes/[id]/page.tsx`, `frontend/app/admin/page.tsx`,
  `.env.example`, `README.md`, `docs/DEPLOYMENT.md`.
- **Tests.** Full suite: 69 passed, 1 skipped. The Cloudflare tests run the
  provider against a real local HTTP server, so the wire format (bearer token,
  JSON vs multipart body, size parameters, prompt fitting, error mapping) is
  asserted on actual bytes rather than on a mock. `tsc --noEmit` clean.
- **Unverified.** No Cloudflare or Gemini credentials exist in this environment,
  so no live Workers AI image has been produced yet. The adapter is tested
  against the documented request and response shapes, not against the live
  service. First real run is the acceptance test.
- **Remaining.** Produce one episode with `PROVIDER_MODE=gemini
  IMAGE_PROVIDER=cloudflare` once the keys are set, then compare the illustration
  QA scores and the narration against the dry run.

## Phase 3/5/6/7 (continued) — the live run, and what it taught us

**Live quota reality, measured.** The free tier is tighter than the docs suggest.
`gemini-2.5-flash` answers 20 requests a day; the flash-lite models carry the
work. Gemini TTS allows **10 requests a day** on `gemini-2.5-flash-tts`.
Cloudflare Workers AI has a daily Neuron allowance that a nine-scene episode with
retries can reach. All three were exhausted during one afternoon of testing,
which is why the pipeline must treat "quota" as a first-class pause, not a retry.

**What was fixed, in the order the run exposed it.**

1. *Thinking config.* A model that refuses `thinkingLevel`/`thinkingBudget` now
   has that refusal remembered per model, so later calls simply omit it.
2. *Structured-output schemas.* The sanitiser allowed 6 enum values and 24-char
   enums; the script's nine section kinds exceeded both. Limits raised to 24 and
   40, and `flatten_text()` coerces `{"heading":…, "subtext":…}` into a string so
   a model that over-structures a text field cannot fail validation.
3. *Illustration prompts.* Diffusion models weight the opening words, so the
   style block moved to the end and the subject leads. `STYLE_CLAUSE` also names
   the teal pitch and plain unmarked shirts, which were the recurring
   art-direction deductions.
4. *Incidental text.* Every rejection cited a stray shirt number or a scribble on
   a chart, while the same reply scored the artwork correct. Critical text is now
   narrow — watermarks, brand marks, text that damages the composition — and
   incidental marks are recorded with a severity and deducted from the score.
   `text_artifact_severity: major` still blocks.
5. *Scoring scale.* The rubric asked for 25/20/15/15/15/10 points. Live inspectors
   answered on their own scale and awarded zero to criteria a scene did not need,
   so a clean trophy room scored 22/100 while its feedback said "well composed".
   Criteria are now percentages, the studio applies the weights itself, and the
   prompt states that an inapplicable criterion scores 100.
6. *Narration batching.* One TTS request per scene cannot fit in ten requests a
   day. Consecutive scenes are synthesised as one take under a character budget
   and cut back apart at the pauses the reader leaves between paragraphs
   (`media.detect_silences` + `media.trim_audio`); where a take has fewer pauses
   than scenes, the leftover span is shared by text length so picture and voice
   cannot drift by whole scenes.

**Verified live.** `S01` of the pilot was generated by Workers AI (`flux-1-schnell`),
inspected by Gemini vision and approved at **96/100**; the same run then hit the
TTS quota and paused, which is the intended behaviour. With every provider
simulated, one full episode ran end to end: 8 scenes, illustrations rejected for a
watermark and a wrong subject then regenerated, narration in one take cut into
per-scene clips, Remotion render, video QA **PASS 100**, status `AWAITING_APPROVAL`,
expiry set seven days from QA, `download` byte-identical to the stored object,
asset bundle produced, and manual deletion of a previous episode freed 30 objects.

**Unverified.** A complete episode with real artwork *and* real Gemini narration in
the same run has not happened yet: the two quotas ran out on the same afternoon.
The produce workflow now runs daily at 09:00 UTC, which is the first unattended
attempt with fresh quota.

## Phase 15 (continued) — the daily budget

**The problem, stated plainly.** Six live attempts in one afternoon spent every
allowance. Each attempt paid for research, script and storyboard again; each
retry paid for another image and another inspection. Nothing in the studio knew
it was spending.

**Implemented.**

- `app/quota.py` — `Ledger` counts metered calls per UTC day in `ai_spend` and
  `check()` raises `BudgetExhausted` *before* the request is sent. The error
  carries `resume_at`, the next UTC midnight plus a five-minute grace period.
- `app/providers/budgeted.py` — a wrapper around all four providers that serves
  identical requests from `ai_cache` (digest of provider, model, prompt, schema,
  and for media the bytes themselves) and meters the ones that reach the vendor.
  Cached images and audio are written to object storage under the episode, so
  SQLite stays a metadata database and cache objects expire with the episode.
- `jobs.defer_job` + `run_after` — a job parked on a budget is invisible to
  `claim_next_job` until its resume time. The worker sets the episode back to
  `QUEUED` with "Paused until …", so the dashboard shows a wait, not a failure.
- `GET /api/admin/quota` and a "Daily AI budget" card on Storage & system showing
  spend per capability, the cap, and the reset time.
- Caps: `QUOTA_TEXT_PER_DAY=20`, `QUOTA_VISION_PER_DAY=24`,
  `QUOTA_IMAGE_PER_DAY=16`, `QUOTA_TTS_PER_DAY=3`; `0` disables one.

**Tested live, on purpose.** A 45-second offline episode was run with
`QUOTA_IMAGE_PER_DAY=4` so the cap would bite mid-illustrations:

1. The run stopped at `image 4/4` and `vision 4/4` — the fifth image was refused
   locally, never sent. Job `a4a64ca69b12` became `QUEUED` with
   `run_after=2026-12-18T00:05:00Z`, episode `9f3f294b2619` showed "Paused until
   2026-12-18 00:05 UTC: Daily image budget spent (4/4)".
2. Clearing `run_after` while the cap stayed at 4 proved the refusal is
   deterministic: the worker re-claimed the job, was refused again, and re-deferred
   it without spending a call.
3. Raising the cap and clearing `run_after` finished the episode:
   **AWAITING_APPROVAL**, 54.55 s, 1920×1080, 30 fps, 12.6 MB. Spend went from
   text 3 / vision 4 / image 4 / tts 0 to text **3** / vision 11 / image 10 /
   tts 1 — the three text stages and four finished illustrations were replayed
   from cache, so the resume paid only for the six new images, their inspections
   and the narration.

**Tests.** `backend/tests/test_quota_budget.py` (6 new): identical requests hit
the cache once; a different prompt is a different request; cached media never
lands in SQLite; a spent budget is refused before the provider is called; a cap of
zero disables the guard; a deferred job is not claimed until its resume time.
Full suite 98 passed, 1 skipped. `tsc --noEmit` clean.

**Known limitation.** The GitHub Actions run cannot resume — empty database, no
worker, so a quota stop there is a failed run. The workflow therefore stays a
once-a-day 09:00 UTC job and the caps only bound what one run may spend. Recorded
in `docs/QUOTA_BUDGET.md`.

---

## Phase 12 — a keyless free stack, so a live episode does not need a key

**Why.** Every keyed free tier was spent (Gemini text 20/day, Workers AI images
16/day), and a spent tier parks the job until midnight. That is correct behaviour,
but it left no way to produce an episode on demand. Four providers were added behind
the existing interfaces, none of which needs an account, a key or a card:

| Capability | Provider | File |
|---|---|---|
| Text | llama.cpp + Qwen2.5-3B-Instruct q4_k_m on the CPU | `app/providers/local.py` |
| Images | pollinations.ai (keyless Flux) | `app/providers/pollinations.py` |
| Narration | Piper `en_GB-alan-medium`, CPU | `app/providers/piper.py` |
| Inspection | the existing rule-based inspector | `app/providers/offline.py` |

`PROVIDER_MODE=free` selects all four; each still has its own `*_PROVIDER` override.
`scripts/fetch-free-models.sh` downloads the two model files (1.8 GB + 60 MB).

**Bugs found and fixed while getting one episode through:**

1. *Anonymous Flux returns 1024×576.* Below the 1024 px short-side minimum, so every
   image scored `unusable_dimensions` and the scene blocked. The provider now asks
   for a canvas large enough to survive the cap and crops to 16:9.
2. *The anonymous tier stamps a watermark that `nologo=true` ignores.* It sat in the
   bottom-right of the frame, inside the lower third. The provider now crops 7% off
   both dimensions (16:9 preserved, corner gone) and records `watermark_crop` on the
   asset.
3. *A retry could not fix anything.* The correction budget was counted from every
   video QA report ever written, so a blocked episode retried straight back into
   `BLOCKED` with the old render. Manual retries now clear `video_key` and restore
   `episodes.correction_attempts`; the attempt is recorded in the job log.
4. *A model's duration guess left 60% of the episode silent.* Scene length was
   `max(2.5, audio + 0.9, planned * 0.5)`, and the local model guessed 30 s per scene
   for a 30 s episode, so three 15 s scenes carried 17 s of narration. Video QA
   failed `narration_coverage` at 38%, correctly. Narration now drives the cut: a
   scene stretches to at most 1.8× its own audio. `PLAN_VERSION` invalidates plans
   cached under the old rule.
5. *Piper's `length_scale` is not a `synthesize_wav` keyword.* Passing it raised
   `wave.Error: # channels not specified` from inside Piper. Speed now goes through
   `SynthesisConfig(length_scale=...)`.
6. *One malformed log row took the episode page down.* `job_events.data` held a raw
   traceback, and `GET /api/episodes/{id}` parsed every `data` column as JSON, so the
   page 500'd. Tracebacks are stored as `{"traceback": ...}` and reads go through a
   tolerant parser.
7. *A 3B model asked for 16k–24k tokens generates for twenty minutes.* The local
   provider now clamps to `LOCAL_LLM_MAX_TOKENS` (default 3072; the demo ran with
   1200).
8. *Offline providers were consuming paid budget slots.* `metered = False` on the
   local, Piper and rule-based providers; the ledger still bounds the vendors that
   count against a free tier.
9. *"Development dry run" was stamped on a real episode.* `is_simulated` counted the
   inspector, so genuine artwork and a genuine voice were labelled fake. It now
   follows text, image and narration only; the heuristic inspector is reported
   separately as `vision_is_rule_based`.

**Tested live, end to end.** Episode `91dfd8e35896`, "Why the False Nine Keeps Coming
Back", 30 s target, on 4 vCPU:

- research → script → storyboard: 6 min (local model)
- 3 illustrations, all approved first attempt at 93.5/100, watermark cropped: 4 min
- Piper narration, 3 segments, QA pass
- Remotion render 1920×1080 @ 30 fps: 2 min
- video QA: **PASS, 100/100** — container, streams, resolution, frame rate, duration,
  file size, black frames, frozen frames, frame extraction, audio level, clipping
- delivered **26.75 s, 10.0 MB**, `AWAITING_APPROVAL`, expires 2026-12-24 08:48 UTC

Total: 25 minutes from topic to a reviewable video, with no account and no key.

**Tests.** `test_local_and_offline_providers_are_not_metered` proves a local model and
a keyless image provider can be called twice against a cap of 1 without raising
`BudgetSpent`. Full suite 98 passed, 1 skipped.

**Known limitations.** The 3B model is slow and blunt: its research brief cites
plausible outlets rather than verified URLs, so a free-mode episode is a production
test, not a publishable script. The rule-based inspector cannot see a wrong subject or
a watermark — it checks dimensions, flatness and colour, nothing semantic. Watermark
removal is a crop, not a repair. Free-mode episodes are only labelled a dry run when
text, images or narration are simulated.

## Phase 12: story shape, drawn visuals and a narration that does not stop

The first episodes produced by the keyless stack passed QA and were still wrong to
watch: the narration was a list of unrelated facts, the pictures were photographic
stock from an image API, and the voice restarted at every scene boundary.

**The script is now built beat by beat.** A 3B model asked for a whole script in one
JSON reply returns one short fact per section — the schema is satisfied and the story
is not. `content.py` owns the beat plan (`BEATS`, `_beat_plan`) and asks for one beat
at a time, passing a gist of what came before, exactly one research fact to write
about, and the rule that the beat may not open with "But", "So" or "That is why".
`_echoes` rejects a beat that mostly repeats the previous one and the writer moves to
the next fact; a shorter line is kept rather than dropping the beat.

**The storyboard is assembled, not re-sliced.** Asked to cut a script into scenes, the
same model repeated one line and lost another. For local runs `_storyboard_from_sections`
builds one scene per script beat: narration verbatim, a visual cue per beat type
(`_VISUAL_CUES`), a human title per beat (`_BEAT_TITLES`), and on-screen labels taken
from the proper nouns in the line.

**Illustrations are drawn, not fetched.** `app/vector_studio.py` renders every scene
as flat vector artwork with Pillow — touchline, crowd, stadium, tactics board, pitch
with positional lanes, press desk, trophy — in the channel palette. `app/providers/vector.py`
wraps it as an image provider, so `IMAGE_PROVIDER=vector` needs no network, no key and
no quota, and the illustration pipeline keeps its inspection and regeneration steps.
Render cost is 4–8 s and 0.6–1.0 MB per scene.

**The narration runs on.** Each scene is its own take, so `media.trim_silence_edges`
strips the lead-in and tail silence from every local clip before it is stored; the
only pause left between scenes is the padding the timeline adds. A full 30 s episode
now reports zero silences longer than 400 ms.

**Tests.** Episode `f410b63e0286` (topic: *Why Everyone Wants to Play Like Pep
Guardiola*) ran topic → research → five beats → five drawn scenes → narration →
Remotion → video QA in 2 minutes and finished `PASS` at 100 with no warnings.
`ffprobe` reads 30.37 s; download returned 12.7 MB; sampled frames show the touchline,
board and pitch scenes with readable labels.

**Known limitations.** A 3B model still writes short, general beats — five lines of
about 13 words each, so a "60 second" request produces a 30 second test. The research
brief cites plausible outlets rather than verified URLs. The drawn figures are simple
flat characters, not portraits. Set `GEMINI_API_KEY` and the same pipeline uses
Gemini for research, script, storyboard, narration and inspection with no code change.

## Phase 13 — Illustration pass: the vector studio, redrawn

The illustrator was rebuilt around depth rather than decoration. Every scene now
composes in layers: gradient sky, floodlight bloom, a stand drawn row by row in
perspective, a haze band, a pitch built in perspective, then the figures, then a
blurred foreground. Flat vector art only looks expensive when it has depth.

### What changed

* `backend/app/vector_studio.py`
  * `_person` rebuilt: hair-covered skull seen from behind, short neck, sloping
    shoulders, long coat with its own sleeves and no floating hands, boots on the
    ground, per-pose stances.
  * `_crowd` rebuilt: rows recede with a perspective curve, row height grows with
    distance, shoulders wider than heads, optional scarves, distance blur.
  * `_pitch` now takes a vanishing point and near-field width, so the touchline and
    stadium shots share one honest perspective model.
  * `touchline`, `stadium`, `crowd`, `board`, `pitch`, `press`, `trophy` recomposed.
  * `board` draws a true 105×68 pitch inside the board, two teams of numbered
    magnets, a chalk-dashed pocket, two curved runs and a chalk underline.
  * `pitch` draws the full pitch with half-space bands, numbered 4-3-3 against
    4-4-2 and curved runs.
  * `_scene_labels` ignores placeholder on-screen text ("TEAMS") and falls back to
    the scene title, then to the diagram's own vocabulary.
* `backend/app/settings.py` accepts `IMAGE_PROVIDER=vector`.
* `docs/ART_DIRECTION.md` documents the new scene vocabulary and the rule that
  people are drawn from behind or at a distance.

### Why no faces

A flat vector face reads as a mannequin at close range. The channel's idiom is the
back of the head, the long coat, the diagram — posture and framing carry the story,
and the art stays honest about being an illustration.

### Tests performed

* Rendered all seven scene kinds at 2048×1152 and inspected each PNG.
* Ran the full pipeline offline (`PROVIDER_MODE=free`, `IMAGE_PROVIDER=vector`,
  Piper narration): episode `b567972b7656` reached `AWAITING_APPROVAL` with
  `PASS`, 34.4 s, 14.4 MB, five scenes.
* Extracted frames at 2 s, 8 s, 15 s, 22 s, 29 s, 33 s and inspected them in
  motion, including the lower third, scene counter and progress rule.
* `pytest` green.

### Known limitations

* Faces are deliberately absent; a story that needs a portrait needs a different
  provider.
* The local text model produces clumsy titles; the Gemini path is used for
  anything published.

## Phase 3f: Why every run kept blocking, and the first fully green episode

Three separate faults were making illustration QA block scenes. Each was found by
reading the inspector's own words and the rejected PNGs rather than by re-running
the workflow and hoping.

### Root cause 1 — the inspector was scoring a partial rubric

`ImageScore` had pydantic defaults of `0` on every criterion, so a model that
answered only `scene_accuracy: 95` was scored `95 × 0.25 = 23.75`. That is where
the recurring 23.75 came from. Every criterion is now required in the JSON schema,
and `_normalise_inspection` raises instead of scoring an incomplete answer.

### Root cause 2 — the writer asked for shots that do not exist

The offline storyboarder built its visuals from a hardcoded list naming a dugout,
a tunnel, a city skyline and a studio desk. The illustrator has seven shots. It
drew the nearest one, and inspection rejected the scene as a wrong shot — correctly,
because the storyboard had asked for artwork that could not be drawn.

`app/art.py` now owns `SHOTS`, the single list of shots with a one-sentence brief
each. The storyboard prompt is generated from it, the offline writer picks from it,
and the illustrator draws it. `tests/test_art.py` fails if the illustrator's scene
table and `SHOTS` drift apart.

### Root cause 3 — video QA inspected a sheet, not the episode

A seven-scene episode was cut into a six-frame contact sheet plus a one-frame sheet.
The inspector was given all seven scene notes for the first sheet, could not find
the close, and failed a good render for a missing trophy. One sheet now holds up to
nine frames in a 3x3 grid, the prompt names only the scenes on the sheet in front of
it, and sampling a long episode always keeps the close.

### Also fixed

* Chip labels break on a word boundary: "WHERE THE IDEA CAME FR" was read by
  inspection as a spelling error.
* A retryable provider error defers the job for 2, 4, 6 minutes instead of
  requeueing at once into the same 503 spike.
* Figure drawing: sloped shoulders, the neck drawn before the coat, no arms on a
  coat figure (the folded-arm band read as a belt with a circle on it), the trophy
  shot lost its two flanking figures.
* Crowd shot: cloth flags with a wavy trailing edge, and advertising hoardings
  instead of a row of colour chips that read as a palette legend.
* The illustrator no longer stamps the scene title into the artwork; Remotion
  already shows it as a lower third.

### Result

Run `50093901016`, 67 s episode, seven scenes:

| Scene | Shot | Score |
|---|---|---:|
| S01 | touchline | 90.5 |
| S02 | pitch | 92.5 |
| S03 | crowd | 94.5 |
| S04 | board | 100.0 |
| S05 | pitch | 100.0 |
| S06 | press | 96.5 |
| S07 | trophy | 100.0 |

All seven approved on the first attempt, video QA `PASS (100.0)`, 24.6 MB,
1920×1080 at 30 FPS, `AWAITING_APPROVAL`, expiry `2026-12-24T16:01:10Z` — seven
days from the moment the render passed QA, not from submission.

### Remaining

* The Gemini text path still 503s when the free tier is under load. The pipeline now
  waits it out instead of failing, but a run started during a long spike will take
  as long as the spike lasts.
* The narrator is still Piper in offline mode; the Gemini TTS path needs a run while
  the quota is available.

## Phase 9f: The mix, measured

The narration sounded thin, and it was. Measured with `ebur128`, the delivered
Gemini episode sat at **-24.6 LUFS** — roughly 10 dB below where a documentary
voice belongs — and the narration stem alone carried a true peak of **+0.3 dBFS**,
so it clipped on inter-sample peaks once AAC-encoded.

The mux now ends both paths with `loudnorm=I=-16:TP=-1.5:LRA=11`. The same offline
episode, re-rendered, delivers **-17.3 LUFS with a -1.1 dBTP peak**.

`volumedetect`, which QA used before, reports a sample peak and a mean. Neither is
the number a platform normalises against, so `media.measure_loudness()` now reports
integrated loudness and true peak, and video QA carries `audio_loudness` and
`audio_true_peak` checks: a file outside -19..-13 LUFS or above -0.5 dBTP produces
a warning rather than a silent pass.

`tests/test_video_qa.py::test_the_mastered_mix_is_loud_enough_and_does_not_clip`
renders a real file and fails if the delivered audio leaves that window.

### The quota pause, working as specified

A later Gemini run hit the free-tier daily limit (HTTP 429) and the pipeline
**paused**: status `BLOCKED`, the provider's own message recorded, no paid fallback
selected, no partial episode presented as finished. That is the required behaviour
under section 2, rule 5 — and it is worth recording that it fired for real rather
than being assumed.

## Phase 10b: A live instance to test from a phone

`scripts/serve-live.sh` now runs the whole studio on one host: API on 12001,
Next.js dashboard on 12000, the worker beside them, local storage and the 7-day
cleanup loop. Only the dashboard port needs to be public, because every API call
is proxied server-side through `/api/bff/*` and media through `/api/media/*`.

### Verified end to end through the public URL

| Step | Result |
|---|---|
| Sign in | `200`, cookie set |
| Create episode (same payload the New episode form sends) | `201`, `QUEUED` |
| Worker picks it up with no browser open | `RENDERING` at 75% two minutes in |
| Render + QA | `AWAITING_APPROVAL`, `PASS`, 100.0 |
| Video | 1920×1080, 30 FPS, 67.7 s, 24.9 MB |
| Download MP4 | `200 video/mp4`, 24,947,142 bytes, `ffprobe` agrees |
| Illustration | `200 image/png`, 1.49 MB |
| Asset bundle | `200 application/zip`, 38 MB |
| Admin storage | per-kind byte counts, 95 MB across 60 objects |
| QA report in the UI | includes `audio_loudness -17.3 LUFS, true peak -1.0 dBTP` |
| Retention | `expires 2026-12-27`, "6d 23h left", counted from the QA pass |

### What this instance is not

It runs `PROVIDER_MODE=offline`: no Gemini key exists in this environment, so text,
research and the vision inspector are the offline stand-ins and narration is
espeak-ng. The illustrations are the real vector illustrator. Storage is local disk
rather than R2, and the processes live inside this sandbox, so the instance is a
test deployment, not permanent hosting — `docs/DEPLOYMENT.md` covers the host that
survives a laptop being switched off.

### One correction worth recording

Checking that the approval route was wired, a `POST .../approve` with an empty body
was accepted and approved the episode — the route validates nothing it does not
need, which is right, but the request should have been made against a throwaway
episode. The approval was withdrawn in the database and the withdrawal is in the
audit log: `"Approval recorded during an endpoint check was withdrawn: the approval
was not made by the channel owner."` An approval that the channel owner did not
make is not an approval.

---

## Phase 12 — Dashboard-managed credentials and providers

### What was implemented

An operator can now configure the studio from the live dashboard, from a phone,
without a redeploy: paste a Gemini API key, switch between `gemini` and `offline`,
correct a retired model name, test the connection, and change the dashboard
password.

* `backend/app/secrets_store.py` — credentials in `var/secrets/credentials.json`
  (`0700` directory, `0600` file, atomic replace). Deliberately outside SQLite so a
  copied database cannot leak a key. Corrupt files degrade to "nothing stored"
  instead of crashing the dashboard.
* `backend/app/runtime_config.py` — non-secret overrides (`provider_mode`, per
  capability provider, five Gemini model names) in a `runtime_settings` table,
  layered over the environment, cached 5 s. The provider cache key includes a
  fingerprint of the effective credentials, so a key pasted in the API process
  rebuilds the worker's clients instead of reusing one holding the old key.
* `backend/app/main.py` — `GET/PUT /api/admin/providers`,
  `POST /api/admin/providers/test`, `PUT /api/admin/password`,
  `GET /api/admin/audit`. The key is validated for shape before it is stored, never
  echoed, and audited by fingerprint only. The password route requires the current
  password and deletes every other session.
* `frontend/app/admin/page.tsx` — an **AI providers & credentials** card: mode
  switch, key field, save/test/remove, editable model names, password form, and the
  audit trail. `frontend/app/page.tsx` now asks for the key on the dashboard when
  none is configured.
* `frontend/app/api/bff/[...path]/route.ts` — the proxy forwarded only
  `GET/POST/DELETE`, so the new `PUT` routes would have answered `405`. Added
  `PUT` and `PATCH`.
* `backend/app/providers/gemini.py` — Google answers an invalid key with `400`
  "API key not valid", which fell through to the generic non-retryable path and
  marked the job `FAILED`. It now maps to `ProviderUnavailable(reason="auth")`, so
  the episode is `BLOCKED` with "open Storage & system → AI providers &
  credentials to paste a valid key". A rejected key is an operator problem, not a
  broken pipeline.
* Episodes now record the mode the operator selected rather than the deployment
  default, so the dashboard does not claim an episode ran offline when it did not.

### Tests performed

`backend/tests/test_runtime_config.py`, 14 tests, all passing; full suite 122
passing, 1 skipped. The connection test is exercised against a real local HTTP
server that speaks the Gemini response shape, so the request the client builds
(path, `x-goog-api-key` header, body) is what gets checked.

| Check | Result |
| --- | --- |
| Saved key appears in no API response and no database dump | pass |
| Credentials file is `0600` in a `0700` directory | pass |
| Switching to `gemini` rebuilds providers (`simulated: false`) | pass |
| Connection test sends the key to `:generateContent` | pass |
| `429` reported as exhausted quota with a reset hint, not as a bad key | pass |
| No key → `missing_credentials`, not a crash | pass |
| Removing the key falls back to the environment | pass |
| Malformed key refused before storage | pass |
| Password change needs the current password; old one stops working | pass |
| Short new password refused | pass |
| Audit records the change without the secret | pass |
| All four admin routes require a session | pass |
| Invalid key → `BLOCKED`/`auth`, not `FAILED` | pass |
| New episode records the selected mode | pass |

### Verified on the live instance

| Check | Result |
| --- | --- |
| Sign in with `ADMIN_PASSWORD=admin` | `200` |
| `GET /api/bff/admin/providers` through the BFF | `200`, models listed |
| Save a key + switch mode through the BFF | `200`, mode `gemini`, hint `AIza…0123` |
| **Test connection against Google with that key** | `ok:false`, "Gemini request rejected (400): API key not valid", 98 ms — the live instance really reached Google |
| Queue an episode in `gemini` mode with that key | `BLOCKED`, "Paused: provider unavailable", error names the settings screen |
| Password round trip | `admin` → `401`, temporary → `200`; override cleared, `admin` → `200` |
| Offline state restored, test episodes and overrides removed | 2 pilot episodes remain, both `AWAITING_APPROVAL` |

### Remaining issues

* The real Gemini path is unverified end to end: there is no key in this
  environment. The connection test proves reachability and error handling; the
  first real episode after the key is pasted is the remaining proof.
* There is no "reset to deployment default" button for a mode override; setting the
  same value explicitly is equivalent, and the override row can be deleted in SQL.
* The credentials file is protected by filesystem permissions, not encryption at
  rest. Documented in `docs/SECURITY.md`.

### Next milestone

Paste a real Gemini key on the live dashboard, run **Test connection**, then
generate the pilot episode with `provider_mode=gemini` and review the illustrations,
narration and QA report that come back.

### Correction: the key validator rejected valid keys

The first version accepted only `^[A-Za-z0-9_-]{20,200}$` and told the operator
"Google keys start with AIza". Both were wrong. Google AI Studio now also issues
`AQ.Ab8RN6…` keys, which contain a dot, so a newly created project could not save a
key at all and the error blamed the key.

The check no longer guesses the format. It strips surrounding whitespace and quotes
(a copy-paste habit, not an error), then rejects only what cannot be a key: anything
with whitespace or control characters, anything under 20 or over 300 characters.
Each case now says what is actually wrong. The dashboard no longer claims a prefix.

Covered by `test_the_newer_key_format_is_accepted`,
`test_a_key_pasted_with_quotes_or_a_newline_is_cleaned_not_rejected` and the
sharpened malformed-key test. Verified on the live instance: an `AQ.…` key saves
(`200`, hint `AQ.A…d1Fg`), a key with a stray space is refused with the space
message, and **Test connection** then reaches Google and reports the rejected key
truthfully rather than a format complaint.

## Phase 12 — Cloudflare illustrations from the dashboard, and a retry that retries

**Implemented**

* The settings screen now carries the illustration provider: account ID, API token
  and image model, all of which override the environment. The token joins the
  Gemini key in the credentials file (`var/<env>/secrets/credentials.json`), never
  the database, and is never returned by an API response.
* `POST /api/admin/providers/test` accepts `target: "cloudflare"` and verifies the
  token (`/user/tokens/verify`) and the account's Workers AI access
  (`/ai/models/search`). Neither call generates anything, so a failed test spends
  none of the 10,000 daily free Neurons.
* The provider factory reads `runtime_config.cloudflare_config()` rather than the
  static settings, so a phone can switch the studio to Workers AI without a
  redeploy. `capabilities.image` reports what is actually drawing.

**Defects found and fixed while testing on the live instance**

1. *Regeneration was not regeneration.* A rejected image whose inspection carried
   no prose stored an empty feedback string, and `last_rejection_feedback` then
   returned `None`, so attempt two was built from a byte-identical prompt. Attempts
   one and two of scene S04 produced the same picture. When the inspector gives no
   words, the two weakest criteria now become the directive.
2. *The studio illustrator ignored the critique.* The press-conference scene drew
   six identical panels tinted 13% and no warm accent, and the inspector said so
   twice (art direction 80/100). The backdrop now varies in panel width and depth,
   one wide amber panel sits behind the subject, the desk is a lit cream top with a
   teal front and an amber band, and attempt two strengthens the accent.
3. *A recovered run still showed its old error.* Entering a new stage now clears
   the previous attempt's message; the history stays in `job_events`.
4. *Test isolation.* The login and episode limiters are process-wide singletons and
   the runtime overrides are cached, so both leaked between tests and produced 429s
   and stale provider selections in unrelated tests. The fixtures reset them.

**Tests**

* `tests/test_cloudflare_settings.py` (11) — credentials saved and not echoed, the
  token kept out of the database, the probe against a real local HTTP server
  impersonating Cloudflare (working token, rejected token, missing permission, wrong
  account, missing credentials), environment fallback, session required, and the
  factory actually building the Workers AI provider.
* `tests/test_schema_leniency.py` — the reported `supporting: true` failure replayed
  through the real `run_research` stage, not only the model.
* Full backend suite: **148 passed, 1 skipped**.

**Live verification (this deployment, operator's own Gemini key)**

* The episode that failed with `Research output failed schema validation` resumed,
  passed research, and completed: `PASS`, QA 100, 80 s, 23.6 MB, no black or frozen
  seconds, expiry 2026-12-27T05:57:50Z (seven days from completion).
* Scene S04 was blocked at 86.75 after three attempts; after the illustrator fix a
  regeneration scored **97.5** (art direction 80 → 95) and the inspector approved it
  without a human override.

**Still required from the operator**

* A Cloudflare account ID and an API token with the Workers AI permission, entered
  on *Storage & system → Illustrations*. The free plan includes 10,000 Neurons per
  day and needs no payment method. Until they arrive the studio draws with the
  vector illustrator, which is free but diagrams rather than painted scenes.

**Fix after the first live Cloudflare save**

The operator's token verified against Cloudflare (1392 ms, Workers AI reachable for
account `e1ab82428fbbfbf59db57a46ffb177a0`), but *Save & use Cloudflare* answered
`422 Invalid value for cloudflare_image_model`. The generic settings pattern
(`^[A-Za-z0-9._:-]+$`) is right for provider names and account IDs and wrong for
model identifiers, which are vendor paths: `@cf/black-forest-labs/flux-1-schnell`.
Model fields now validate against a dedicated pattern that admits `@ . : + - _ /`
and still refuses whitespace, `;`, and `..`. Three tests cover it: the real model
names save, traversal and spaces are refused, and a saved model reaches the
provider. Backend suite: **153 passed, 1 skipped**.

---

## Phase 12 — Workers AI carries the words and the pictures

Requested split: *Cloudflare handles everything image-related; Gemini is used
only for the voice.* Before this phase Workers AI served illustrations only, so a
spent Gemini text quota still stopped research, scripting and storyboard — the
episode that prompted the request blocked at `SCRIPTING`.

Built:
- `CloudflareChatProvider` and `CloudflareVisionProvider` in
  `backend/app/providers/cloudflare.py`, on the same `/ai/run` endpoint as the
  image provider. `TEXT_PROVIDER=cloudflare` now covers research, script and
  storyboard; `VISION_PROVIDER=cloudflare` covers image inspection.
- `build_cloudflare_providers()` returns all three Cloudflare capabilities plus an
  offline TTS stand-in, so `IMAGE_PROVIDER=cloudflare` alone no longer implies
  "images only".
- Settings: `CLOUDFLARE_TEXT_MODEL`, `CLOUDFLARE_VISION_MODEL`, editable on the
  dashboard, with one button that applies the whole split
  ("Cloudflare for words & pictures, Gemini for voice").
- Provider cache key now includes model names. Before this, changing a model on
  the dashboard kept the old provider until the process restarted.
- Daily caps follow the provider: text, vision and image caps are lifted when that
  capability runs on Workers AI, because Neurons are the vendor's own daily meter
  and a second local cap of 24 turned a workable allowance into a blocked episode.
  Gemini capabilities keep their caps; narration keeps its own.
- 429 handling reads the body: a spent *daily allocation* is reported as such with
  its 00:00 UTC reset, a per-minute window is reported as a minute. Neither
  switches to a paid plan.
- A licence-gated model (Meta's `llama-3.2-11b-vision`) is refused with the exact
  action the operator must take. The studio never accepts a licence agreement.

Model choice, measured on this account with a 4-section script prompt:

| Model | Result |
|---|---|
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | 7.9 s, valid JSON, 319 words — chosen |
| `@cf/meta/llama-4-scout-17b-16e-instruct` | 13.6 s, valid JSON, 370 words — the vision model |
| `@cf/google/gemma-4-26b-a4b-it` | 26.3 s, valid JSON |
| `@cf/openai/gpt-oss-20b` | 18.8 s, empty content (budget spent on reasoning) |
| `@cf/meta/llama-3.3-70b-instruct-fp8-fast` | 0.4 s, truncated to `{"sections":[{"}` |

Tested: 162 backend tests pass, including a stub-server suite for the chat and
vision clients (JSON recovery from fenced or chatty replies, token floor and
ceiling, quota vs. rate-limit vs. licence vs. credential errors) and a settings
suite that saves the split in one call and asserts the resulting bundle.

Run live on a fresh 8-scene episode ("How the False Nine Quietly Changed the Way
Teams Attack"): research, script and storyboard all completed on Workers AI with
no Gemini text call; eight illustrations were drawn with flux; every scene was
inspected by `llama-4-scout`. Five scenes blocked at 87.5–89 against the 90
threshold.

Two defects that run exposed, both fixed:

1. **The inspector was judging layers it cannot see.** It deducted scene accuracy
   for a missing timeline ribbon, a missing goal tally and for numerals that
   disagreed with the script's statistics — all of which the Remotion layer draws
   on top of the still. `inspection_prompt` now states what the artwork is *not*
   responsible for and that invented numerals are a text artifact, scored and
   reported, never a reason to fail scene accuracy.
2. **Re-inspection was not deterministic.** A job retry re-inspected the same
   image with a prompt that had grown a rejection directive, so the digest
   changed, the cache missed and the same artwork scored differently.

Remaining limitation, measured: the Workers Free plan allows 10,000 Neurons a day,
and this 8-scene episode with its rejections spent it. A 10–12 minute episode
(~20 scenes) needs more than one day at that allowance, or a different image
provider. The studio pauses and reports the reset rather than upgrading.

Next milestone: finish the episode after the 00:00 UTC reset and check the render
and video QA on Cloudflare-drawn artwork.

## Visual quality: the square-crop and crest problem

Reported by the operator after reviewing episode `d365d6ceb496`: the narration was
good, the visuals were not.

**Diagnosis.** Seven frames were extracted from the delivered MP4 and inspected
alongside the illustration records. Three causes, all in the pipeline:

1. Every illustration was drawn by `flux-1-schnell`, which only emits 1024x1024.
   The renderer fitted that square into a 1920x1080 frame, so each composition lost
   its top and bottom and the leftover bars were filled with flat colour.
2. That model is distilled for four steps. The frames were soft, low contrast and
   drifted off the palette (a grey board instead of navy, a cream shirt instead of
   white).
3. The storyboard wrote "a tablet screen showing the Clearlake Capital logo" into
   the brief. The image model drew a large crest with the club name rendered as
   broken letters, and the inspector scored it 90+ and approved it, because the
   brief had asked for it.

**Fixed.**

- `providers/cloudflare.py` now knows which families draw a true wide frame
  (flux-2, Leonardo: 1280x720) and which are stuck at fixed buckets (SDXL family:
  1024x576), and asks each family for the step count it was trained for rather than
  one number for all of them.
- Default image model is `flux-2-klein-9b`. `flux-2-dev` is available for
  diagram-heavy scenes.
- `art.strip_brand_marks()` rewrites crests, logos, badges and headlines in a brief
  into the plain object that carries them, so the mark never reaches the model.
  Applied to both the subject and the beat of every illustration prompt.
- The storyboard instruction now forbids naming a brand mark.
- The inspection brief states that a crest or wordmark is a critical defect
  however small, and must never be treated as an incidental smudge.
- A rejected episode no longer locks its topic, so the same story can be tried
  again after a rejection.
- A job paused on a provider's own daily quota is now deferred to the next UTC
  reset instead of ending BLOCKED, so it resumes without anyone pressing retry.

**Tests.** `tests/test_image_model_quality.py` (8) pins the frame size per family,
the step counts, the multipart form for flux-2, the JSON body for Leonardo, the
brief rewriting and the crest rule. `tests/test_api_episodes.py` (2) covers the
topic lock. `tests/test_worker_resume.py` (2) covers the quota reset. Full suite
passes.

**Verified against the live provider.** Five models were run on the same two
scenes through the real Workers AI endpoint; the outputs are what the table in
`docs/ART_DIRECTION.md` is based on. See "Illustration providers" there.

**Not yet verified.** A complete episode has not yet been produced end to end on
the new model: the free Neuron allowance for the day was spent by the comparison
runs and the operator's own episode. Episode `d1395cd0233a` is queued and will
draw its illustrations when the allowance resets.

## Scene briefs: drawable, consistent, and judged the way they were drawn

Episode `d1395cd0233a` reached image generation on the new model and four of seven
scenes blocked after three attempts each. The inspector was not wrong; the briefs
were.

**What the briefs asked for.** `S02` read "A close-up of the Chelsea badge ... The
words 'New Ownership' appear in the foreground" and then, in the same prompt, "No
text, no lettering, no logos". The model drew a crest with `New Ownershipy` on it
and the inspector failed it, correctly. `S04` was named shot `pitch` and opened with
"The whole pitch from above with both teams in formation", then described
Pochettino on the touchline: the illustrator drew the first sentence, the inspector
judged the second, and no attempt could ever satisfy both.

**What the repair does.**

- `art.strip_brand_marks()` removes the whole clause that names a crest, a slogan or
  lettering, instead of splicing a substitute noun into the sentence. The previous
  version turned "a close-up of the Chelsea badge" into "a close-up a plain surface"
  and "deep navy for the badge" into "deep a plain surface", which the model then
  illustrated literally.
- `art.resolve_shot()` reads the shot from the scene's own words, so a scene whose
  subject is a manager on the touchline is drawn and judged as a touchline shot even
  when the storyboard labelled it `pitch`.
- `art._drop_other_shots()` removes sentences in a brief that describe a different
  shot than the one chosen, so the prompt holds one composition.
- `art.sanitise_scene()` applies all of it once, when the storyboard is created, and
  the repair is logged with a count. Illustrator, inspector and dashboard then read
  the same text instead of each repairing a private copy.
- The inspection brief now states that lettering, crests and brand marks belong to
  the renderer and must never be demanded from the illustrator.
- The prompt still leads with the subject, because a diffusion model weights the
  opening words; the shot sentence follows as the composition cue.

**Verified.** On a rebuilt storyboard the repair logged "Repaired 3 scene brief(s)":
`S04` came out as a coherent `touchline` scene, and the crest-only scene fell back
to its shot brief instead of asking for a mark. `S01`, `S03`, `S05`, `S06`, `S07`
were left alone. Tests: `test_brand_marks_are_removed_whole_so_the_sentence_still_reads`,
`test_a_scene_whose_brief_was_only_a_crest_falls_back_to_its_shot`,
`test_the_shot_follows_the_subject_when_the_brief_contradicts_it`, plus the existing
prompt-order and crest-is-fatal tests. Full suite passes.

**Not verified.** No illustration has been drawn from a repaired brief yet: the
account's daily Neurons ran out during the previous attempt. The episode is queued
and will resume at the next reset.

**Cost finding.** One seven-scene episode with four blocked scenes consumed roughly
the whole 10,000-Neuron daily allowance, because a blocked scene costs three
generations. The brief repair should remove most of that waste, but the free tier is
about one episode a day. Diagram-only scenes could be routed to the free vector
engine to cut the image count by roughly a third; that is a look decision, not a
default to switch silently.

## Diagrams: the model cannot spell, so it should not try

The approved diagram scenes from episode `d1395cd0233a` scored 93-94 and read well
at a glance, but their label chips said "Champions", "Falour", "MichAAGH" and
"Mudmo". The prompt had invited that: the art direction allows label chips, and the
illustration prompt passed the scene's labels to the model as text to draw.

Lettering is now split by engine. The vector engine sets real type and keeps the
chips. The AI prompt asks for blank label spaces and blank marker discs, and the
renderer sets the names, numbers and captions over the artwork in the studio's type,
which is where readable text has to come from anyway.

Test: `test_a_diagram_is_asked_for_blank_labels_not_lettering`, and
`test_the_prompt_does_not_forbid_what_the_illustrator_draws` now states the split
between the two engines. Full suite passes.

## A rendered episode, and what it exposed

The first full episode to reach `AWAITING_APPROVAL` with a passing QA report rendered
on the new Cloudflare account: 1920x1080, 30 fps, h264 + aac, 113 s, 64 MB, seven
scenes, all seven illustrations approved (93-95 except one manual approval at 89).
Retention started at completion: expires 2026-12-27T09:16Z.

Reviewing its frames found three defects, two of them in code:

1. **Stale artwork survived a brief repair.** Reuse keyed on scene id alone, so an
   approved image drawn from a broken brief came back after the brief was fixed. Reuse
   now requires the stored prompt to match the current one. Attempt budgets are counted
   per brief for the same reason: a repaired brief used to inherit the three failures of
   the broken one and could never be drawn.

2. **A 35-second scene held one frame.** Scene length follows narration length, so a
   long narration produced a single held illustration that read as a slideshow. Scenes
   over 18 s are now cut into two to four beats with a different framing each
   (`multi_shot`), so the artwork stays and the shot changes. Verified by re-rendering
   the existing approved art: three distinct framings in S04 where there was one.

3. **The shot sentence contradicted the scene.** The shot table described content, not
   framing, and was appended to every brief, so a scene about one dejected supporter on
   an empty pitch was also told to draw "both teams in formation". The illustrator
   obeyed the shot and the inspector judged the story, and three attempts were spent on
   team huddles. The shot table is now framing only.

Defect 3 is fixed in code but not yet exercised against the model: the redraw hit the
account's daily 10,000-neuron allocation. It resumes at 00:05 UTC.

Tests: `test_reuse_only_returns_art_drawn_from_the_same_brief`,
`test_a_long_scene_is_cut_into_beats_instead_of_holding_one_frame`, plus the existing
prompt/brand/shot contracts. Full suite passes; `tsc --noEmit` clean in `remotion/`.

## Dev bootstrap

A recycled sandbox keeps the workspace but loses system packages, so `ffmpeg` and
`espeak-ng` vanished twice and the studio would not start. `scripts/bootstrap-dev.sh`
restores only what is missing (apt packages, then the language dependencies) and runs
the preflight, so a fresh container is one command. The venv is uv-built and ships no
pip, so the script checks that the backend imports rather than assuming pip exists.

## Cuts and cues (visuals that follow the narration)

The episode was seven illustrations held for thirteen to thirty-five seconds each.
The beats work fixed that for long scenes but every beat was still the same picture,
and nothing on screen changed when the narration changed subject.

Two things now derive from the narration itself, in `backend/app/pipeline/shots.py`:

- **Shots.** The narration is split into sentences, each sentence gets a share of the
  scene proportional to its length, and each share becomes a shot with its own framing
  (wide, push, detail left, detail right, top). Framings are crops of the approved
  illustration, so no new artwork is needed. Shots are held between 3.2 s and ~10 s,
  a sentence too short to stand alone is carried by the shot before it, and the first
  shot always opens wide.
- **Cues.** Numbers, formations, names and tactical terms are lifted out of the
  narration and placed at the fraction of the scene where the narrator says them. The
  renderer shows each as an animated card for 2.8 s. A cue that repeats the scene's own
  on-screen label is dropped, because printing a name twice in one frame looks like a
  mistake.

`remotion/src/Cues.tsx` holds the card and the tactical motion; `Scene.tsx` cuts on the
shot list when one is present and falls back to the old camera moves when it is not, so
older render plans still play. Render plans are version 5.

Tactical terms also draw a passing pattern over the artwork — two legs, three nodes,
drawn on with a dash offset. It is drawn over the illustration, not into it, so a term
needs no new artwork to get motion.

Tests: `tests/test_shots.py` covers sentence splitting (abbreviations, years), shot
bounds, framing variety, single-shot scenes, cue timing and cue text. Two bugs were
caught by those tests: a year ending a sentence was treated as a decimal, and a short
opening sentence produced a 1.6 s flash cut.

### Correction: the first cut was mush, and it jolted

The first version of the cut list zoomed 1280x720 artwork to 1.6x inside a 1920 frame,
which is a 2.5x upscale. It looked like a broken zoom rather than a cut. Three fixes:

- **Crops are capped by the artwork's own resolution.** A shot may add at most 1.8x
  total upscale, so a 1280px illustration tops out around 1.2x. The renderer takes
  `imageWidth` with the plan and clamps every framing against it.
- **Cuts dip through the page colour** for a fifth of a second instead of jumping. Two
  crops of one drawing cut together read as a mistake; the dip reads as an edit.
- **Panel shots.** A sentence set beside the artwork at 62% width, with the image
  scaled down rather than up. Costs no sharpness, and the layout change is a real
  visual event rather than a nudge. Tactical arrows are suppressed on panel shots so
  they never draw across the text panel.

Short scenes now get a second shot too (anything six seconds or longer), and the
scene counter and duplicated episode title were removed from the frame: the chrome was
reading as template furniture rather than editorial design.

Not fixed, and not fixable in the renderer: the image model returns 1280x720, so a
close-up has no more detail to show. Real variety needs more illustrations per scene.
The pipeline still generates one per scene; `plan_shots` already carries the sentence
for each shot, so per-shot prompts are the next step once an image provider is
configured.
