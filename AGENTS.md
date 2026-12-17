# Notes for agents working in this repository

Football Story Studio: a FastAPI backend that runs an episode pipeline (research →
script → storyboard → illustrations → narration → render → QA → approval) and a
Next.js dashboard. Everything must work with no paid services and with no network
at all: the offline providers are the ones the test suite exercises.

## Layout

```
backend/app/
  api/            FastAPI routers (auth, episodes, assets, admin)
  pipeline/       content.py, illustrations.py, narration.py, video_qa.py, orchestrator.py
  providers/      gemini.py, cloudflare.py, offline.py — one interface, three backends
  vector_studio.py  the illustrator: flat-vector scenes drawn with Pillow
  art.py          art direction, the SHOTS list, illustration and inspection prompts
  schemas.py      pydantic models + JSON schemas handed to the model
remotion/         the video composition (React, 1920x1080, 30 FPS)
frontend/         Next.js dashboard
docs/             ART_DIRECTION, QUALITY_ASSURANCE, DEPLOYMENT, SECURITY, BUILD_LOG
```

## Commands

```bash
cd backend && .venv/bin/python -m pytest -q          # the real gate
cd backend && .venv/bin/uvicorn app.main:app --reload
cd remotion && npx remotion render <composition> out.mp4
gh workflow run produce-episode.yml -f topic="..." -f provider_mode=offline \
  -f vision_provider=gemini -f image_provider=vector
```

A workflow run is the only honest end-to-end test. Read its log before touching
anything: the summary prints every scene's score and the inspector's own words.

## Invariants that broke in the past — do not regress them

1. **One shot list.** `art.SHOTS` is the only list of shots. The storyboard prompt,
   the offline writer and `vector_studio._SCENES` all read it, and a test fails if
   they drift. When a writer invents a shot the illustrator cannot draw, the
   illustrator draws the nearest one and inspection rejects the scene — correctly.
2. **The inspector scores the whole rubric or nothing.** Every criterion in
   `ImageScore` is required by the JSON schema; `_normalise_inspection` raises on a
   partial answer. Defaults of `0` once turned `scene_accuracy: 95` into `23.75`.
3. **The prompt, the art direction and the inspector must agree.** A prompt that
   says "no text, no logos" while the illustrator draws label chips and shirt
   numbers gets every diagram blocked for a defect it was asked to contain.
4. **A contact sheet is inspected with the scenes that are on it.** One sheet holds
   up to nine frames; the prompt names only those scenes. Sampling a long episode
   always keeps the close.
5. **Provider errors are waited out, not retried into.** A retryable error defers
   the job 2, 4, 6 minutes; the reply cache resumes at the failed stage.
6. **Retention starts when QA passes**, not when the topic is submitted.
7. **The mix is mastered, and measured with `ebur128`, not `volumedetect`.** The
   mux ends with `loudnorm=I=-16:TP=-1.5:LRA=11`; a delivered episode that leaves
   -19..-13 LUFS or peaks above -0.5 dBTP is a bug, not a taste question.

## Working style that failed here

Re-running the workflow and hoping cost hours. The fast path is: read the
inspector's `defects`/`why` text, open the rejected PNG in `episode-N/`, and fix the
thing that is actually wrong. Most "the model is bad" complaints were our own
contract bugs.
