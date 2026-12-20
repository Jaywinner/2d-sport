# Deployment

Goal: the studio runs in the cloud, you operate it from an Android browser, and
your laptop can stay switched off.

Everything here is free-tier-first. Free tiers change without notice — check the
current limits before you rely on them, and never let a provider upgrade you onto
a paid plan silently.

## 1. What has to run

| Process | Why it is separate | Can it sleep? |
| --- | --- | --- |
| `web` (Next.js) | Dashboard + BFF proxy | Yes, wakes on request |
| `api` (uvicorn) | Dashboard API, auth, media streaming | Should stay up |
| `worker` (`python -m app.worker`) | Job queue, pipeline, cleanup, renders | **No** — this is the point |
| `render` (Remotion) | Spawned by the worker per episode | No |

A serverless function cannot hold a ten-minute render, and a free web service that
spins down will not drain a queue. So the minimum honest deployment is **one
always-on small machine** running the API, the worker and the dashboard.

## 2. Recommended free-first layout

```
Android browser --HTTPS--> Caddy (TLS, same VM) --> web :3000 --> api :8000
                                                        |
                                          worker (same VM) --> SQLite + storage
                                                        |
                                                   Cloudflare R2 (media)
```

### 2a. Compute: an always-free VM

| Option | Free tier | Notes |
| --- | --- | --- |
| Oracle Cloud Always Free (ARM Ampere A1) | 4 OCPU / 24 GB total, always free | Best fit: always on, no charge for the free shapes. ARM works; the image is multi-arch. |
| Google Cloud free `e2-micro` | 1 small VM in select regions | Enough for the API + worker, slower renders. Disk beyond the free allowance is billed. |
| Fly.io / Railway / Render | Trial or small monthly credit | Convenient, but a background worker and a persistent disk are usually **paid**. Verify before committing. |
| Vercel / Netlify | Free | Frontend only. Cannot host the worker. |

The render is CPU-bound: one 8–12 minute episode at 1080p30 takes roughly 5–15
minutes on 2 shared vCPUs. On a 1-vCPU micro instance expect longer. The queue
absorbs it, which is exactly why the worker is a separate process.

### 2b. Media: Cloudflare R2

* The free tier has historically included 10 GB of storage, generous operation
  allowances and **no egress fees**. Confirm the current numbers on the R2 pricing
  page before you deploy.
* Create a bucket, e.g. `football-studio-media`, and an API token scoped to **that
  bucket only**, object read/write.
* Keep the bucket private. All access goes through signed URLs issued by the API.
* Optional belt and braces: add an R2 lifecycle rule deleting objects under
  `episodes/` after 8 days. The application enforces 7 days itself; the lifecycle
  rule only catches what the application missed, and R2 does not delete at an exact
  second, so never treat it as the source of truth.

If you stay on the local storage adapter, media lives on the VM's disk and the same
retention job deletes it — but your ceiling is the disk size, so set
`STORAGE_CAPACITY_GB` to something honest.

### 2c. Frontend

Two choices:

1. **Same VM** (simplest): `docker compose` runs `web` next to `api`. One machine,
   one certificate, no cross-service auth.
2. **Vercel free tier**: deploy `frontend/` and set `BACKEND_URL` to your API's
   public HTTPS URL and `BACKEND_API_TOKEN` to the same token the API expects. The
   BFF does the proxying, so the browser still never sees the token.

## 3. Deploy on a single VM (recommended)

```bash
# on the VM, as a normal user with docker installed
git clone https://github.com/<you>/2d-sport.git football-story-studio
cd football-story-studio
cp .env.example .env
# edit .env: ADMIN_PASSWORD, BACKEND_API_TOKEN (32+ random chars),
#            PUBLIC_BASE_URL, ALLOWED_ORIGINS, PROVIDER_MODE, GEMINI_API_KEY,
#            STORAGE_BACKEND=r2 and the R2_* values
docker compose -f docker/docker-compose.yml up -d --build
```

Then put TLS in front. With Caddy on the same host:

```
studio.example.com {
    reverse_proxy 127.0.0.1:3000
}
```

and point the DNS record at the VM. Caddy obtains the certificate automatically.

Verify:

```bash
curl -fsS https://studio.example.com/api/health     # {"status":"ok",...}
docker compose -f docker/docker-compose.yml logs -f worker
```

Open the dashboard on the phone, log in, submit a 45-second pilot, and watch the
stage timeline advance with the phone locked. If the stages advance, the worker is
independent of the browser — that is the requirement.

### 3a. Preflight before you trust it

```bash
BACKEND_URL=https://your-host BACKEND_API_TOKEN=... python3 scripts/preflight.py
```

It checks that `ffmpeg`, `ffprobe` and `node` are on `PATH`, warns when
`ADMIN_PASSWORD` or `BACKEND_API_TOKEN` still hold example values, fails if
`PROVIDER_MODE=gemini` has no key or `STORAGE_BACKEND=r2` has no bucket
credentials, and asks the running API whether its storage backend is reachable.
Exit code 0 means the machine is ready; anything else prints what to fix.

## 4. Configuration

All settings are environment variables read at startup (`app/settings.py`). The
full list with defaults is in `.env.example`. The ones that matter for a deploy:

| Variable | Purpose |
| --- | --- |
| `APP_ENV=production` | Secure cookies, stricter defaults |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` (or `ADMIN_PASSWORD_HASH`) | Dashboard login |
| `BACKEND_API_TOKEN` | Shared secret between the BFF and the API |
| `PUBLIC_BASE_URL`, `ALLOWED_ORIGINS` | Absolute URLs and CORS |
| `PROVIDER_MODE=offline\|gemini` | Offline is a real dry run; Gemini produces real content |
| `IMAGE_PROVIDER=gemini\|cloudflare\|offline` | Where illustrations come from; empty follows `PROVIDER_MODE` |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Workers AI credentials (free plan, no card) |
| `CLOUDFLARE_IMAGE_MODEL`, `CLOUDFLARE_IMAGE_STEPS` | Workers AI model id and diffusion steps |
| `GEMINI_API_KEY`, `GEMINI_TEXT_MODEL`, `GEMINI_IMAGE_MODEL`, `GEMINI_TTS_MODEL`, `GEMINI_VISION_MODEL` | Live providers; verify each model's capabilities before enabling |
| `STORAGE_BACKEND=local\|r2` | Media backend |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `R2_ENDPOINT` | R2 credentials |
| `RETENTION_DAYS=7` | Retention window after successful QA |
| `STORAGE_CAPACITY_GB` | Capacity guard; new jobs pause at the limit |
| `MAX_IMAGE_ATTEMPTS`, `IMAGE_SCORE_THRESHOLD`, `MAX_VIDEO_CORRECTIONS` | QA policy |
| `JOB_MAX_ATTEMPTS`, `WORKER_POLL_SECONDS` | Queue behaviour |

Never put secrets in the frontend environment. The browser only ever receives
`NEXT_PUBLIC_*` values, and this project needs none.

### The free-first production combination

```bash
PROVIDER_MODE=gemini          # research, script, storyboard, image QA, narration
GEMINI_API_KEY=...            # free tier; Gemini TTS is free of charge there
IMAGE_PROVIDER=cloudflare     # illustrations, 10,000 Neurons/day on Workers Free
CLOUDFLARE_ACCOUNT_ID=...
CLOUDFLARE_API_TOKEN=...      # "Workers AI" permission only
```

Gemini image models are not on the free tier — Google lists them as "Not
available" — so keeping `IMAGE_PROVIDER=cloudflare` is what makes the whole
pipeline free. If Workers AI quota runs out mid-episode the job blocks and says
so; it does not quietly spend money elsewhere.

Two operational notes:

* Workers AI resets its Neuron allowance at 00:00 UTC. A blocked illustration
  stage can be resumed with **Retry** after the reset; nothing is lost.
* `flux-1-schnell` returns square frames, which the renderer centre-crops to
  16:9. If compositions come back too tight, set
  `CLOUDFLARE_IMAGE_MODEL=@cf/bytedance/stable-diffusion-xl-lightning`, which
  accepts `width`/`height` and returns true 16:9. Verify the id first.

## 5. Operating from the phone only

* Bookmark the dashboard; it is a responsive layout, not a scaled desktop.
* Approvals, illustration review and downloads all work with taps.
* The worker keeps going when the tab closes — check back later, not live.
* Use the episode page's "Delete now" to reclaim storage before the 7 days are up.
* The admin page shows cleanup runs, deletion failures and storage usage.

## 6. Backups and recovery

* `studio.db` is the only irreplaceable state. Back it up nightly from cron with
  `sqlite3 /data/studio.db ".backup '/data/backups/studio-$(date +%F).db'"` and keep
  a week of copies.
* Media is deliberately disposable. Do not back up the storage directory.
* To restore: stop the worker, restore the DB, start the worker. Expired rows are
  reconciled by the next cleanup run.

## 7. Scaling notes

* One worker per host. A render already uses every core.
* More throughput means more hosts, and SQLite does not want to be shared. Move to
  Postgres before adding workers; the job claim is atomic, so the code is ready.
* Shorts/TikTok: add a second Remotion composition (1080x1920) fed by the same
  storyboard JSON. Nothing in the data model is 16:9-specific.

## 8. What is verified and what is not

Verified in this environment:

* the image builds and runs the whole pipeline (Remotion + Chromium + FFmpeg +
  espeak) to a QA-passing MP4, inside the container;
* the API, worker, retention, illustration QA and video QA paths pass their tests.

Not verified here, because it needs your accounts and cannot be tested without
them:

* a real Oracle/GCP VM, real DNS and TLS;
* a real R2 bucket, real signed URLs and lifecycle rules;
* Gemini, YouTube and their quotas.

Treat those as the first things to smoke-test after you deploy, and record the
results in `docs/BUILD_LOG.md`.

## Running a test instance on one machine

```bash
cp .env.example .env.live         # or write the four lines you need
#   PUBLIC_URL=https://<your-host>/
#   ADMIN_EMAIL=you@example.com
#   ADMIN_PASSWORD=<pick one>
#   PROVIDER_MODE=offline
npm --prefix frontend run build
bash scripts/serve-live.sh
```

`serve-live.sh` starts the API on `API_PORT` (12001), the dashboard on `WEB_PORT`
(12000) and the worker beside them, then waits. The worker is what makes an episode
finish while your browser is closed, so do not stop the script after submitting a
topic. Only `WEB_PORT` needs to be reachable from outside: the dashboard proxies
every API call through `/api/bff/*` and every file through `/api/media/*`, both
server-side, so the backend port and its token never reach the browser.

Two caveats on a shared or ephemeral host:

* Local storage lives under `backend/var/live`. If the host is rebuilt, the media
  and the database go with it. Use R2 (`STORAGE_BACKEND=r2`) for anything you care
  about keeping for the full seven days.
* `PROVIDER_MODE=offline` needs `ffmpeg`, `ffprobe`, `espeak-ng`, `node` and `npx`
  on the host. `scripts/preflight.py` checks them and tells you what is missing.
