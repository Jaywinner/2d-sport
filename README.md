# Football Story Studio

An AI-assisted production studio for illustrated football documentaries and
explainers: research with sources, script, storyboard, inspected illustrations,
narration, Remotion animation, a rendered 1920×1080 MP4, an automated video QA
pass, human approval, and a temporary media workspace that cleans itself up
after seven days.

The studio is cloud-first and mobile-first. The dashboard is a normal web app, so
it works from an Android browser while the worker keeps producing episodes with
no laptop involved.

> **What is real today.** The pipeline, storage adapters, retention, QA gates,
> dashboard, worker and render engine are implemented and tested end to end. The
> Gemini adapters have been run against a live key: research, script, storyboard,
> vision inspection and narration all returned usable results, and one illustration
> was approved at 96/100. What has *not* happened yet is a single episode with real
> artwork and real Gemini narration in the same run — the free allowances ran out
> first. Free tiers are small and metered per day; see
> [docs/QUOTA_BUDGET.md](docs/QUOTA_BUDGET.md) for the measured limits, the cost of
> one episode, and how the studio stops before the cap and resumes after it. With
> `PROVIDER_MODE=offline` (the default) every stage runs against deterministic local
> providers and the UI labels the result as a dry run.

---

### Staying inside free quotas

Free tiers are metered per day: about twenty text or vision requests, ten
narration requests, and a Workers AI allowance that one episode with retries can
reach. The studio therefore counts every metered call before sending it
(`app/quota.py`). When a cap is hit, the episode is parked until the counter resets
and continues by itself; the reply cache (`app/providers/budgeted.py`) means the
resumed run does not pay again for research, artwork or narration it already has.
Caps are set with `QUOTA_TEXT_PER_DAY`, `QUOTA_VISION_PER_DAY`,
`QUOTA_IMAGE_PER_DAY` and `QUOTA_TTS_PER_DAY`, and today's spend is shown under
Storage & system. See [docs/QUOTA_BUDGET.md](docs/QUOTA_BUDGET.md).

## 1. What it does

1. You submit a football topic, audience, tone and target duration.
2. The worker researches the topic and records every factual claim with a source.
3. It writes a structured script and turns the script into a validated storyboard.
4. Each scene is illustrated, then **inspected**: a 100-point score plus critical
   defect checks. Failing images are regenerated with the inspector's feedback.
   After three failures the scene is `BLOCKED` and a human is asked to decide.
5. Narration is generated per scene, cached by text hash, and checked.
6. Remotion composes the episode (illustrations, camera moves, tactical overlays,
   on-screen text, narration, music bed) and FFmpeg muxes the final MP4.
7. Video QA checks the container, streams, resolution, frame rate, duration, black
   and frozen frames, audio levels, clipping, continuity and sampled frames.
8. The episode waits for **your** approval. Nothing publishes itself.
9. Media lives in a temporary workspace with a seven-day clock that starts when QA
   passes, and is removed by scheduled cleanup after that.

---

## 2. Architecture at a glance

```
┌──────────────┐      HTTPS + session cookie      ┌──────────────────────┐
│  Next.js 16  │ ───────────────────────────────► │  FastAPI dashboard   │
│  dashboard   │      X-API-Token (server-side)   │  API + media routes  │
│  (mobile)    │ ◄─────────────────────────────── │  SQLite metadata     │
└──────────────┘                                  └──────────┬───────────┘
       │                                                     │
       │ signed media URLs / streamed proxy                  │ job rows
       ▼                                                     ▼
┌──────────────┐                                  ┌──────────────────────┐
│  Object      │ ◄───── upload/download ───────── │  Worker process      │
│  storage     │                                  │  research → script → │
│  (R2/local)  │                                  │  storyboard → images │
└──────────────┘                                  │  → QA → narration →  │
                                                  │  Remotion → video QA │
                                                  │  → cleanup           │
                                                  └──────────────────────┘
```

* **Metadata** (episodes, jobs, sources, scenes, illustration records, narration
  manifest, QA reports, storage object keys, cleanup runs) lives in SQLite. Blobs
  never do.
* **Media** lives in object storage behind a `StorageAdapter` interface with
  `local` and `r2` implementations.
* **Rendering** runs in the worker process, not in the web process and not in the
  browser, so a closed tab or a sleeping phone changes nothing.

See `docs/ARCHITECTURE.md` for the module map, data model and state machine.

---

## 3. Requirements

* Python 3.11+
* Node.js 20+ (Next.js and Remotion)
* FFmpeg and FFprobe on `PATH`
* ~2 GB free disk for `node_modules` and temporary renders

---

## 4. Install and run locally

```bash
git clone https://github.com/Jaywinner/2d-sport.git
cd 2d-sport

# --- backend -------------------------------------------------------------
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env          # then edit ADMIN_PASSWORD and BACKEND_API_TOKEN
uvicorn app.main:app --host 127.0.0.1 --port 8000 &   # creates the schema on start

# worker: claims jobs and runs the pipeline
python -m app.worker &

# --- frontend ------------------------------------------------------------
cd ../frontend
npm install
printf 'BACKEND_URL=http://127.0.0.1:8000\nBACKEND_API_TOKEN=%s\n' "$BACKEND_API_TOKEN" > .env.local
npm run build && npm start -- -p 3000

# --- renderer ------------------------------------------------------------
cd ../remotion
npm install
```

Open <http://127.0.0.1:3000>, sign in with `ADMIN_PASSWORD`, then **New episode**.

### Generating an episode

1. **New episode** → topic, optional description, audience, tone, duration.
   Use 30–45 seconds for a pilot, 480–720 for a full episode.
2. Watch the stage timeline on the episode page: research, script, storyboard,
   images, narration, render, QA.
3. Review illustrations under **Review**. Rejected attempts show their score and
   the inspector's reason; approve, reject or regenerate by hand if you disagree.
4. When QA finishes, watch the video, read the QA report, then **Approve episode**
   or **Reject and block**. Approval is recorded with your email and note.

---

## 5. Configuration

Everything is environment driven; see `.env.example` for the full list. The
values you are most likely to change:

| Variable | Meaning |
| --- | --- |
| `PROVIDER_MODE` | `offline` (default) or `gemini` |
| `GEMINI_API_KEY` | Required when `PROVIDER_MODE=gemini` |
| `IMAGE_PROVIDER` | `gemini`, `cloudflare`, `offline`, or empty to follow `PROVIDER_MODE` |
| `TEXT_PROVIDER` / `VISION_PROVIDER` / `TTS_PROVIDER` | Same choices as `IMAGE_PROVIDER` (minus `cloudflare`), for splitting one capability at a time |
| `CLOUDFLARE_ACCOUNT_ID` / `CLOUDFLARE_API_TOKEN` | Workers AI credentials when `IMAGE_PROVIDER=cloudflare` |
| `CLOUDFLARE_IMAGE_MODEL` | Workers AI model id (default `@cf/black-forest-labs/flux-1-schnell`) |
| `STORAGE_BACKEND` | `local` or `r2` |
| `R2_*` | Cloudflare R2 credentials, bucket and quota |
| `RETENTION_DAYS` | Retention window for completed episodes (default 7) |
| `IMAGE_SCORE_THRESHOLD` | Illustration pass mark (default 90/100) |
| `ADMIN_PASSWORD` / `ADMIN_PASSWORD_HASH` | Dashboard login |
| `BACKEND_API_TOKEN` | Shared token the Next.js BFF uses to call the API |

Secrets are read server-side only. The browser never receives a provider key or
an R2 credential; it receives short-lived signed media URLs.

### Changing providers from the dashboard

You do not need a redeploy, a laptop or a shell to switch to real Gemini. Open
**Storage & system → AI providers & credentials** on the live site:

* Paste a Gemini API key and press **Save key**. That stores the key on the server,
  switches `provider_mode` to `gemini` and clears the provider cache, so the worker
  picks it up within seconds. The key is written to
  `var/secrets/credentials.json` (mode `0600`) beside the database, never to the
  database itself and never back to the browser — the page only ever shows a
  fingerprint such as `AIza…7f2c`.
* Press **Test connection** to make one real request. It reports success with a
  latency, or explains exactly what failed: a rejected key, an exhausted free-tier
  quota (Google resets daily at midnight Pacific), or a model that no longer exists.
  The test never falls back to a paid service.
* **Model names** can be edited here too. Google renames and retires models, so a
  `model not found` error is fixed by pasting the current name instead of waiting
  for a release.
* **Dashboard password** can be changed here. The current password is required, and
  every other signed-in browser is signed out. The change is stored as a hash beside
  the database, so `ADMIN_PASSWORD` in the environment becomes the recovery route.
* **Remove key** deletes the stored key and falls back to `GEMINI_API_KEY` from the
  environment, if the deployment has one.

Every change is written to the admin audit log, which the same page shows under
*Recent settings changes*. Secrets never appear in it.

### Splitting providers across vendors

Capabilities are independent, so the free-first setup narrates and reasons with
Gemini while drawing with Cloudflare Workers AI:

```bash
PROVIDER_MODE=gemini              # research, script, storyboard, vision, narration
GEMINI_API_KEY=...                # free tier: Gemini TTS is "free of charge"
IMAGE_PROVIDER=cloudflare         # illustrations on Workers AI
CLOUDFLARE_ACCOUNT_ID=...
CLOUDFLARE_API_TOKEN=...          # token with the Workers AI permission
```

Both credentials can be entered on the dashboard instead of in the environment:
*Storage & system → AI providers & credentials → Illustrations*. The account ID is
stored with the other settings; the token goes into the same file as the Gemini key
and is never returned to the browser. **Test Workers AI** checks the token and the
account's Workers AI access without spending any Neurons, so a failed test costs
nothing.

Why split them: Google currently lists **every** Gemini image model as "Not
available" on the free tier, so AI illustrations there mean enabling billing.
Workers AI includes 10,000 Neurons per day on the Workers Free plan with no card,
which covers a documentary's illustrations at the default model.

`IMAGE_PROVIDER=offline` is also valid — useful for testing narration and vision
without spending image quota.

### When the Gemini text quota is spent

Gemini's free tier meters text requests per day, and research, script and
storyboard are the stages that spend them. Workers AI can carry all of that on the
same daily Neuron allowance, leaving Gemini for the voice alone:

```bash
TEXT_PROVIDER=cloudflare          # research, script, storyboard
VISION_PROVIDER=cloudflare        # image inspection
IMAGE_PROVIDER=cloudflare         # illustrations
TTS_PROVIDER=gemini               # narration stays on Gemini TTS
CLOUDFLARE_TEXT_MODEL=@cf/openai/gpt-oss-120b
CLOUDFLARE_VISION_MODEL=@cf/meta/llama-4-scout-17b-16e-instruct
```

The settings screen has the same split as a single button: *Cloudflare for words
& pictures, Gemini for voice*. Two notes on the vision model: it must accept image
parts, and models behind a licence agreement (Meta's `llama-3.2-11b-vision`) are
refused with an explanation rather than accepted — agreeing to a licence is your
decision, not the studio's. `llama-4-scout` needs no agreement.

Each capability has its own override, which is what makes a half-spent free tier
usable. Gemini's free tier meters text requests per day (20 for the flash models at
the time of writing) and answers `429` with a retry delay once that is gone, while
TTS and Workers AI keep their own budgets:

```bash
PROVIDER_MODE=offline             # research/script/storyboard on the offline provider
TTS_PROVIDER=gemini               # ...but a real narrated voice
IMAGE_PROVIDER=cloudflare         # ...and real illustrations
```

Episodes built that way are labelled a dry run in the dashboard, and every asset
records which provider produced it, so a simulated script is never presented as a
researched one. Any mixture whose words, artwork or voice come from an offline
provider is reported as a dry run, and the episode page names the provider that
produced each asset. A rule-based inspector does not by itself make an episode a dry
run: the pictures and the voice are real, only the judging is heuristic.

### The keyless free stack

Everything below runs with no account, no API key and no card, which is what makes
a live episode possible when every keyed free tier is spent:

```bash
PROVIDER_MODE=free
TEXT_PROVIDER=local               # llama.cpp + Qwen2.5-3B-Instruct on the CPU
IMAGE_PROVIDER=vector             # the studio's own vector illustrator
TTS_PROVIDER=piper                # Piper neural voices, on the CPU
VISION_PROVIDER=offline           # the rule-based inspector
QUOTA_TEXT_PER_DAY=40             # local calls are not metered, this bounds the rest
QUOTA_IMAGE_PER_DAY=60
```

Each piece is a normal provider behind the same interface, so any one of them can be
swapped back to Gemini or Workers AI with one variable.

- **Text** (`app/providers/local.py`): a quantised GGUF model served by llama.cpp on
  the worker's CPU. Free and unlimited, but slow — a research brief takes minutes,
  not seconds — and blunter than Gemini. Because it cannot hold a whole script in one
  reply, `app/pipeline/content.py` writes the script one beat at a time and assembles
  the storyboard from those beats instead of asking the model to cut a script into
  scenes. Download once with
  `scripts/fetch-free-models.sh`; set `LOCAL_LLM_MODEL` to move it.
- **Images** (`app/providers/vector.py`, drawn by `app/vector_studio.py`): the studio
  draws its own illustrations as flat vector artwork in the channel palette —
  touchline, crowd, stadium, tactics board, pitch, press desk, trophy. No network, no
  key, no watermark, and the output matches the art direction by construction. A
  scene costs 4–8 s and 0.6–1.0 MB. `IMAGE_PROVIDER=pollinations` (keyless Flux, with
  a cropped watermark band) remains available as an alternative.
- **Narration** (`app/providers/piper.py`): `en_GB-alan-medium`, a British documentary
  read. Speed is Piper's `length_scale`, so the studio's speed setting maps onto it.
- **Inspection** (`app/providers/offline.py`): a rule-based inspector. It checks
  dimensions, flatness, colour spread and the art direction's own metadata, and it
  cannot see a watermark or a wrong subject. It is reported as
  `vision_is_rule_based` in `/api/config` so the operator knows the judging is
  heuristic.

Because these providers are local or keyless, they are marked `metered = False` and
never consume a paid daily slot; the quota ledger still bounds the vendors that
count against a free tier.

Model names change on both vendors. `CLOUDFLARE_IMAGE_MODEL` and the `GEMINI_*_MODEL`
variables exist so you can move without a code change; verify the current ids
before deploying.

---

## 6. How temporary storage and the seven-day clock work

* Every upload is registered in `storage_objects` with its size and key.
* When video QA returns `PASS` or `PASS_WITH_WARNINGS`, the episode is stamped
  with `qa_passed_at` and `expires_at = qa_passed_at + RETENTION_DAYS`, and every
  object of that episode gets the same expiry. **The clock never starts at
  submission.**
* A worker task runs cleanup every `CLEANUP_INTERVAL_SECONDS`:
  * expired objects are deleted, retried up to `CLEANUP_MAX_DELETE_ATTEMPTS`;
  * objects of episodes that are still producing (or awaiting approval) are
    never touched;
  * failed or abandoned episodes are cleaned after `FAILED_RETENTION_HOURS`;
  * a completed episode keeps its promised window even if later jobs fail;
  * every run is recorded in `cleanup_runs` and shown on the admin page.
* You can delete an episode's media at any time with **Delete now**; it refuses
  while a job is running for that episode.
* Configure an R2 lifecycle rule as a backstop, but treat it as a backstop only:
  lifecycle rules fire on their own schedule, so the dashboard shows the policy
  expiry and notes that provider cleanup may lag.

Downloads: final MP4, individual illustrations, narration audio and a ZIP bundle
of research, script, storyboard, illustrations and narration.

---

## 7. Deploy to the cloud

`docs/DEPLOYMENT.md` has the step-by-step recipe (Render or Fly.io for the API
and worker, a persistent disk for SQLite, Cloudflare R2 for media, Vercel for the
dashboard) plus a free-tier cost table and the exact checks to run after deploy.
The short version:

1. Create the R2 bucket and an API token scoped to that bucket.
2. Deploy the API and the worker as two services sharing one disk.
3. Set the environment variables from `.env.example` (never commit them).
4. Deploy the dashboard with `BACKEND_URL` pointing at the API.
5. Sign in from your phone and produce a pilot.

Once deployed, your laptop can be off. The worker holds the job queue.

---

## 8. Tests

```bash
cd backend
. .venv/bin/activate
python -m pytest                 # 49 fast tests: auth, storage, retention, QA, API
RUN_E2E=1 python -m pytest tests/test_pipeline_e2e.py   # real render + QA (~100s)
```

The end-to-end test produces a real MP4 with the offline providers, asserts the
container, codecs, resolution and frame rate with `ffprobe`, and checks that a
deliberately bad first illustration was rejected and regenerated.

`frontend`: `npm run build` (type-checked production build), `remotion`:
`npx tsc --noEmit`.

---

### Show it to someone in one command

```bash
ADMIN_PASSWORD=choose-something WEB_PORT=12000 API_PORT=12001 \
  ./scripts/serve-live.sh
```

That runs the API, the worker and the dashboard together on the offline providers, so
no credentials are needed. Put a tunnel or reverse proxy in front of `WEB_PORT` and the
studio is reachable from a phone. This script lives as long as the shell that started
it; for something you intend to keep, deploy with `docs/DEPLOYMENT.md`.

### Switch the same instance to real providers

The launcher reads `./.env.live` if it exists (gitignored), so credentials live in one
file on the host instead of in a shell history:

```bash
cat > .env.live <<'ENV'
PROVIDER_MODE=gemini
GEMINI_API_KEY=your-key
IMAGE_PROVIDER=cloudflare
CLOUDFLARE_ACCOUNT_ID=your-account-id
CLOUDFLARE_API_TOKEN=your-workers-ai-token
ENV
chmod 600 .env.live
backend/.venv/bin/python scripts/verify_providers.py   # gate: keys and models work
ADMIN_PASSWORD=choose-something ./scripts/serve-live.sh
```

The file is parsed literally, one `KEY=value` per line, with `#` comments. It is never
executed, so a malformed line is ignored rather than run. `PROVIDER_MODE` and
`IMAGE_PROVIDER` are honoured from the environment or the file; anything unset keeps
the offline default, so a half-configured file cannot silently half-spend.

## 9. Known limitations

* **Gemini and Workers AI are unverified against live keys.** The adapters follow
  the documented request and response shapes and are tested against a local HTTP
  server, but no credential has been exercised here. Run
  `scripts/verify_providers.py` first; it checks the key, the model ids and one real
  narration and illustration before an episode is attempted. Quota or auth failures
  pause the job and mark it `BLOCKED` with the provider's message — there is no
  silent fallback to a paid service.
* **SQLite** suits a single always-on instance. Two instances sharing one file is
  not supported; move to Postgres before scaling horizontally.
* **Offline providers are placeholders**, clearly labelled in the UI. They prove
  the pipeline, not editorial quality.
* **Illustration inspection is only as good as the vision model.** A human still
  owns the final call, which is why approval is mandatory.
* **Music** is a synthesised ambient bed, not licensed music. Replace it before
  publishing if you want a real score.
* **YouTube publishing is not wired up.** `docs/YOUTUBE_COMPLIANCE.md` documents
  the rules and the intended private-first flow.
* **Shorts/TikTok** would need a new Remotion composition and aspect ratio; the
  scene data model already supports it.

---

## 10. Documentation

| File | Contents |
| --- | --- |
| `docs/ARCHITECTURE.md` | Modules, data model, job state machine, decisions |
| `docs/DEPLOYMENT.md` | Free-first cloud deployment, phone-only operation |
| `docs/QUALITY_ASSURANCE.md` | Image and video QA rules, thresholds, correction loop |
| `docs/ART_DIRECTION.md` | Illustration style, palette, character and layout rules |
| `docs/SECURITY.md` | Auth, secrets, storage permissions, threats |
| `docs/YOUTUBE_COMPLIANCE.md` | Copyright, disclosure, monetisation, editorial duty |
| `docs/BUILD_LOG.md` | Phase-by-phase record of what was built and tested |
| `CONTRIBUTING.md` | Workflow, conventions, review checklist |

## 11. Licence

MIT for the application code. See `LICENSE.md`. Generated artwork, narration and
footage rights are your responsibility; see `docs/YOUTUBE_COMPLIANCE.md`.
