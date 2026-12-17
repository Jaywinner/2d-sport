# Daily AI budget

Free tiers are metered per day, not per minute. This document records what the
limits actually are, what one episode costs, and how the studio keeps an episode
inside them.

## Measured limits

These are the limits the project hit in testing, not marketing claims. Re-check
them before relying on them; free tiers change.

| Capability | Model used | Free allowance | Notes |
|---|---|---:|---|
| Text (research, script, storyboard) | `gemini-2.5-flash-lite` | ~20 requests/day | `gemini-2.5-flash` answers ~20/day too, so the lite model carries the work |
| Vision (image QA, video QA) | `gemini-2.5-flash-lite` | shares the text allowance | Every inspected image is one request |
| Narration | `gemini-2.5-flash-tts` | **10 requests/day** | Per model, so switching TTS model starts a fresh counter |
| Illustrations | Cloudflare `flux-1-schnell` | Workers AI daily Neurons, plus a per-minute request limit | A burst is throttled; the daily allowance stops the job |

Gemini image models are **not** available on the free tier, which is why
illustrations come from Cloudflare Workers AI.

## What one episode costs

Measured on the pilot, 8 scenes, one 45-second cut:

| Stage | Calls | Why |
|---|---:|---|
| Research | 1 | one structured reply |
| Script | 1 | one structured reply |
| Storyboard | 1 | one structured reply |
| Illustrations | 8 | one per scene |
| Image QA | 8 | one per illustration, plus one per regeneration |
| Narration | 1–3 | scenes are grouped into takes |
| Video QA | 1–4 | one contact sheet, plus frame checks |

A clean episode therefore needs about **3 text, 8 vision, 8 image and 1 TTS
call**. A bad afternoon — one scene rejected three times, video QA sending two
scenes back — can double the vision and image counts. That is what exhausted the
allowances during development: not one episode, but six of them in a day.

## How the studio stays inside the budget

1. **The ledger refuses the call, not the vendor.** `app/quota.py` counts every
   metered call in `ai_spend` per UTC day. `Ledger.check()` raises
   `BudgetExhausted` *before* the request leaves the machine, so a cap costs
   nothing and the failure arrives while the episode can still be resumed.
2. **The episode waits instead of dying.** The worker catches that error, parks
   the job with `run_after` set to the next reset, and sets the episode back to
   `QUEUED` with a note saying when it resumes. `claim_next_job` skips jobs whose
   `run_after` is still in the future. Nothing is lost; the run continues that
   night.
3. **Finished work is never paid for twice.** `app/providers/budgeted.py` wraps
   all four providers with a content-addressed cache. The key is a digest of the
   provider, model, prompt, schema and — for images and audio — the bytes
   themselves. A resumed episode replays research, script, storyboard,
   illustrations and narration from cache, so it only spends on what is genuinely
   new. Cached media lives in object storage under the episode, never in SQLite,
   so it expires with the episode.
4. **Narration is batched.** Ten TTS requests a day cannot cover eight scenes, so
   consecutive scenes are synthesised as one take and cut apart at the pauses the
   reader leaves between paragraphs.
5. **Caps are configurable.** `QUOTA_TEXT_PER_DAY`, `QUOTA_VISION_PER_DAY`,
   `QUOTA_IMAGE_PER_DAY` and `QUOTA_TTS_PER_DAY` set the caps; `0` disables the
   local cap for that capability. Defaults are 20 / 24 / 16 / 3, which is one
   episode with room for a few regenerations and no room for six runs.

## Operating rules that follow from this

- **One production run per day.** The workflow runs at 09:00 UTC, after both
  counters reset. Running it repeatedly is what exhausts the allowance.
- **Test offline.** `PROVIDER_MODE=offline` exercises the whole pipeline — render,
  QA, storage, retention — at no cost. Do that while iterating, and spend the
  live allowance only on a run you intend to keep.
- **Watch the budget card.** Storage & system shows today's spend per capability
  and when the counters reset. It is the honest answer to "why did this stop?".
- **A cap is not a failure.** An episode deferred to tomorrow is the system
  working as designed; a `BLOCKED` episode with a quota error means the vendor
  refused despite the ledger, which is the case worth investigating.

## One limitation worth knowing: the workflow cannot resume

The deferral above needs a persistent database and a worker that is still running.
A GitHub Actions run has neither: it starts with an empty database, so its ledger
begins at zero and its cache begins empty, and when the run ends the episode ends
with it. A quota stop there is a failed run, not a deferred one.

That is why the workflow runs **once a day at 09:00 UTC**, after the counters
reset, and why it is not worth re-dispatching it in the afternoon. The caps in the
workflow still protect a single run from spending its whole allowance on retries,
but they cannot protect one run from another. Only the persistent deployment
(docs/DEPLOYMENT.md) gets the wait-and-continue behaviour.
