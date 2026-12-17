# Quality assurance

Two gates stand between an idea and a downloadable video. Both are pipeline
stages with recorded evidence; neither can be skipped by the UI.

## 1. Illustration QA

### Scoring (100 points)

| Criterion | Points | What it measures |
| --- | ---: | --- |
| Scene accuracy | 25 | Does the image show what the scene needs? |
| Visual composition | 20 | Framing, focal point, room for text and motion |
| Character consistency | 15 | Same person as the reference, same proportions |
| Illustration quality | 15 | Anatomy, faces, hands, artefacts |
| Art direction consistency | 15 | Palette, flat vector look, editorial restraint |
| Technical suitability | 10 | Dimensions, sharpness, clean edges, no baked text |

Pass mark: `IMAGE_SCORE_THRESHOLD`, default **90**.

### Critical defects

Any of these rejects the image regardless of score:

* wrong subject or completely wrong scene;
* severe anatomical defects (extra limbs, broken faces, melted hands);
* major character inconsistency with the reference;
* unusable dimensions or aspect ratio;
* watermark or signature;
* unwanted text that damages the composition.

### Loop

1. Build the prompt from art direction + character references + scene intent +
   feedback from previous rejections.
2. Generate, store, inspect.
3. Pass → `APPROVED`, scene marked approved.
4. Fail → `REJECTED` with score, defects and feedback. Retry with new prompt.
5. After `MAX_IMAGE_ATTEMPTS` (default 3) the scene is `BLOCKED`; the episode
   stops and the dashboard asks for a human decision.
6. Human options: approve (override + justification if critical defects exist),
   reject, or regenerate.

Every attempt is kept as a row: prompt, characters, storage key, score, defects,
feedback. The review screen shows all attempts side by side, so a rejected image
is evidence, not a mystery.

### Proven in tests

`tests/test_illustrations.py`:

* the offline provider's first attempt is rejected for a watermark and the second
  is approved, with a *different* prompt;
* a vision provider that always fails drives the scene to `BLOCKED` after exactly
  `MAX_IMAGE_ATTEMPTS` attempts, and the storyboard scene is flagged;
* manual approval of a critical defect is refused without an override and without
  a written note, then succeeds and is attributed;
* the summary counts regenerations.

## 2. Video QA

### Technical

* file exists, size plausible;
* valid MP4 container, readable by `ffprobe`;
* expected duration within tolerance of the storyboard total;
* video stream present, 1920×1080, 30 fps;
* audio stream present, not silent;
* no black run longer than the threshold;
* no frozen run longer than the threshold.

### Audio

* narration segments all present and non-empty;
* no clipping (true peak), loudness within a documentary range;
* no unexpected silence inside a scene;
* no abrupt cut at the end;
* narration aligned to its scene (duration vs scene duration).

### Visual

Representative frames (scene midpoints) plus a contact sheet go to a vision
model, which checks subject presence, readable text, clipping, continuity and
agreement with the script.

### Verdict

| Verdict | Meaning | Effect |
| --- | --- | --- |
| `PASS` | No defects | `AWAITING_APPROVAL`, expiry stamped |
| `PASS_WITH_WARNINGS` | Non-blocking issues listed | `AWAITING_APPROVAL`, expiry stamped |
| `FAIL` | Critical defect | `BLOCKED`, no expiry, correction loop |

Critical defects are never downgraded to warnings to make a render "pass". A
failed episode cannot be approved and cannot be downloaded as a finished film.

### Correction

1. The QA report names the affected scenes.
2. Only those scenes are invalidated; their illustrations and narration are
   regenerated.
3. The composition is re-rendered and QA runs again.
4. Up to `MAX_VIDEO_CORRECTIONS` (default 3) rounds, then `BLOCKED` for a human.

### When the inspector is a rule engine

`VISION_PROVIDER=offline` (the default in `PROVIDER_MODE=free` and `offline`) replaces
the vision model with a deterministic inspector. It measures what can be measured
without eyes: dimensions, sharpness, colour spread, flatness, and the art-direction
metadata the provider attached. It cannot judge a subject, a face, an anatomy error or
a watermark.

That is reported honestly rather than hidden:

* `/api/config` sets `vision_is_rule_based`, and the dashboard shows it next to the
  provider list;
* every illustration record stores which inspector scored it;
* a rule-engine `PASS` is weaker evidence than a vision-model `PASS`, so the operator
  is expected to look at the contact sheet before approving an episode.

An episode is only labelled a dry run when its **words, artwork or narration** come
from a simulated provider. A heuristic inspector alone does not make real artwork
fake, and the badge says so.

### Watermarks from keyless image tiers

The anonymous pollinations.ai tier stamps its address into the bottom-right corner and
ignores `nologo=true`. The provider crops 7% off both dimensions before storing the
asset — equal fractions, so 16:9 survives — and records `watermark_crop` in the asset
metadata. This is a crop, not a repair: if a stamp ever moves somewhere the crop
cannot reach, the illustration is rejected rather than shipped.

## 3. What the human still owns

* editorial judgement: is the story fair, sourced and worth publishing?
* illustration override decisions, with a written reason;
* the final approval. `AWAITING_APPROVAL` is a hard stop — no code path publishes
  an episode without an explicit approval call from an authenticated user.

## 4. Evidence

QA reports are stored in `qa_reports` and rendered in the episode workspace, and
they are included in the downloadable asset bundle. Every run is reproducible:
the same scene data plus the same providers produces the same checks.

## 5. Test coverage summary

| Area | Test file | Count |
| --- | --- | ---: |
| Auth, rate limits, password handling | `tests/test_security.py` | 9 |
| Storage adapter, usage accounting, traversal | `tests/test_storage.py` | 7 |
| Retention, expiry origin, protected jobs, retries | `tests/test_retention.py` | 8 |
| Image QA, regeneration, blocking, override | `tests/test_illustrations.py` | 4 |
| Research/script/storyboard structure | `tests/test_content.py` | 3 |
| API lifecycle, approval guards, media, deletion | `tests/test_api.py` | 14 |
| Full render + QA (opt-in, `RUN_E2E=1`) | `tests/test_pipeline_e2e.py` | 1 |
