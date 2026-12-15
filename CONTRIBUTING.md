# Contributing

This is a small, opinionated codebase. The rules below exist because the product
promises things that are easy to break: inspected artwork, a QA gate that cannot
be skipped, a retention clock that only starts when QA passes, and no silent
spend.

## Layout

```
backend/     FastAPI app, worker, pipeline, providers, storage, tests
frontend/    Next.js dashboard (App Router) + BFF route handlers
remotion/    Composition, scene components, art direction tokens
docker/      Dockerfile, compose file
scripts/     Operational helpers
docs/        Architecture, QA, art direction, security, deployment, build log
```

## Getting set up

```bash
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cd ../frontend && npm install
cd ../remotion && npm install
cp .env.example .env    # offline mode works with no keys
```

Run the pieces separately while developing:

```bash
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
cd backend && .venv/bin/python -m app.worker
cd frontend && npm run dev            # proxies to BACKEND_URL
```

## Conventions

* **Python**: 3.11+, type hints on public functions, `from __future__ import annotations`,
  no bare `except:`. Errors that a human must see become `ProviderError` /
  `ProviderUnavailable` with the provider's message intact.
* **TypeScript**: strict, no `any` in new code, server components by default.
* **Naming**: pipeline stages are the `JobStatus` enum values; do not invent new
  strings for the same state.
* **Comments** explain why, not what. Do not narrate a diff in the source.
* **Commits**: imperative subject, one logical change, body explains the reason
  when the change is not obvious.

## Non-negotiables

1. Every generated illustration passes inspection before it can reach a render.
2. Every render passes video QA before it can be approved.
3. Approval is human. Nothing publishes itself, and uploads default to private.
4. The retention clock starts when QA passes, never when a topic is submitted.
5. No Supabase, no silent paid tier, no credentials in the browser or in git.
6. Do not weaken a threshold to make a test pass. Fix the cause or mark the
   episode blocked.
7. Offline providers must stay honest: they are labelled dry runs in the UI and
   in the database, and they must still exercise the real pipeline code paths.

## Tests

```bash
cd backend && . .venv/bin/activate
python -m pytest                                        # fast suite
RUN_E2E=1 python -m pytest tests/test_pipeline_e2e.py   # real Remotion render + QA
cd ../frontend && npm run build
cd ../remotion && npx tsc --noEmit
```

Tests use the real code paths. Do not mock the pipeline stages; use the offline
providers, which are part of the product.

## Adding a provider

1. Implement the interface in `backend/app/providers/base.py`.
2. Register it in `backend/app/providers/__init__.py` behind the mode switch.
3. Map provider failures to `ProviderUnavailable` with quota/auth detail so the
   job pauses instead of guessing.
4. Add a test that the pipeline still passes with the new provider in offline
   conditions, and document quota and pricing in `docs/DEPLOYMENT.md`.

## Review checklist

* Does the change keep the QA gates intact?
* Are new settings in `.env.example` and `docs/DEPLOYMENT.md`?
* Do new storage objects get an `expires_at` and a `kind`?
* Does the UI still work at 390 px wide?
* Is anything in the diff a secret, a generated video, or a large binary?
