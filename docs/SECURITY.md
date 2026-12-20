# Security

## 1. Authentication

Two independent credentials, for two different callers.

**Humans (dashboard).** Password login at `POST /api/auth/login`, verified against
`ADMIN_PASSWORD` or a PBKDF2 hash in `ADMIN_PASSWORD_HASH` (preferred in
production). On success the API issues a random token; only its SHA-256 hash is
stored in `sessions`, so a database leak does not hand over live sessions. The
frontend keeps the token in an `httpOnly`, `sameSite=lax`, `secure`-in-production
cookie and never in `localStorage`.

**Services (Next.js BFF).** The BFF calls the API with `X-API-Token`, compared in
constant time against `BACKEND_API_TOKEN`. It exists so the token stays on the
server: the browser talks only to the Next.js origin.

Guard rails:

* login attempts are limited per IP within a rolling window;
* session tokens expire after `SESSION_TTL_HOURS`;
* logout deletes the server-side session, not just the cookie;
* protected routes depend on `require_auth`; there is no anonymous read path to
  episode data;
* `GET /api/health` is the only unauthenticated endpoint, and it exposes nothing
  but liveness.

## 2. Secret management

* All secrets come from the environment. Nothing is hardcoded, and `.env` is
  git-ignored.
* `.env.example` contains placeholders only.
* Provider keys and storage credentials are read server-side and are never sent to
  the browser. `/api/config` reports *whether* Gemini and YouTube are configured,
  never the values.
* Error messages returned to the client are provider-agnostic summaries; full
  detail goes to the job event log.

### Credentials entered in the dashboard

An API key or password can be set from **Storage & system** instead of the
environment. Those values are stored in `var/secrets/credentials.json`:

* the directory is `0700` and the file `0600`, owned by the application user;
* the file is replaced atomically, so a crash mid-write cannot truncate it;
* the values are deliberately kept out of SQLite, so a copied or attached database
  — the file most likely to end up in a bug report or a backup — cannot leak them;
* no endpoint returns them. `GET /api/admin/providers` reports only whether a key is
  set, where it came from (`environment` or `dashboard`) and a four-character
  fingerprint;
* every write is recorded in the `admin_audit` table with the actor and a summary
  that never includes the secret.

Limits to be honest about: the file is protected by filesystem permissions, not
encrypted at rest. Anyone who can read the application user's files can read the
key. On a shared host, use the deployment's own secret store (or an encrypted
volume) rather than the dashboard field, and keep the file out of backups you
share. Rotating a key is one paste: the old value is overwritten, not archived.

The dashboard password is stored as a PBKDF2-SHA256 hash, never the password
itself, and changing it invalidates every other session row in `sessions`.

## 3. Storage permissions

* The bucket is private. There are no public objects and no public bucket policy.
* The browser receives short-lived signed URLs (`MEDIA_URL_TTL_SECONDS`, default
  15 minutes) or streams through the authenticated `/api/media/{key}` route.
* Signed URLs are scoped to one key: changing the key invalidates the signature.
* The R2 token should be scoped to the single bucket with object read/write only —
  no account-level permissions.
* Local development storage lives under `backend/var/storage`, outside any web
  root, and every key is resolved inside that root; `..` traversal is rejected.

## 4. API security

* Every request body is validated with Pydantic: length limits on topics, notes and
  instructions; enum patterns on review actions; numeric bounds on duration.
* Episode creation is rate limited per IP.
* Duplicate active episodes for the same topic are rejected with `409`, so a
  double-tap on a phone does not start two renders.
* Capacity is checked before a job is accepted; when the quota is reached the API
  returns `507` rather than filling the free tier.
* Uploads are not accepted from the browser at all. Media is produced server-side.
* CORS is restricted to the configured dashboard origins.
* Provider failures map to `503`/`502` with a reason; stack traces never reach the
  client.

## 5. Cleanup safety

* Cleanup only deletes rows it has marked, and never touches objects belonging to
  an episode that is still producing or awaiting approval.
* Deletions are retried with a capped attempt count; failures are stored with the
  provider message and surfaced on the admin page.
* `Delete now` refuses while a job is running for that episode.
* Cleanup is idempotent: re-running it cannot delete someone else's file, because
  every key is scoped to an episode prefix.

## 6. Threats considered

| Threat | Mitigation |
| --- | --- |
| Leaked dashboard password | Hash storage, attempt limiting, session expiry, single admin identity |
| Token theft via XSS | Token in an httpOnly cookie; no token in JS-readable storage |
| API token leaking to the browser | BFF proxy; token never serialised into a page |
| Public bucket enumeration | Private bucket, signed URLs, no listing endpoint for anonymous callers |
| Path traversal in local storage | Keys resolved inside the storage root; `..` rejected; tested |
| SSRF through provider URLs | Base URLs come from configuration, not from user input |
| Cost blow-up from a stuck loop | Attempt caps on images and corrections, job attempt cap, capacity guard |
| Malicious content in generated text | Rendered as text, never as HTML; no `dangerouslySetInnerHTML` |
| Cleanup deleting live work | Active-episode protection, dry-run mode, per-episode keys |
| Secrets in logs | Providers log status codes and messages, not headers |

## 7. Deployment security

* TLS everywhere; cookies are `secure` when `APP_ENV=production`.
* The API and worker run as an unprivileged user with only the data directory
  writable.
* SQLite and the local storage directory live on a persistent disk with restrictive
  permissions.
* Secrets are set through the platform's secret store, never in a Dockerfile or a
  committed file.
* Dependencies are pinned in `requirements.txt` and `package-lock.json`; run
  `pip audit` / `npm audit` before a release.
* Rotate `BACKEND_API_TOKEN`, the admin password and R2 keys if a host is
  compromised, then restart both processes.

## 8. Reporting

This is a single-operator studio, not a multi-tenant service. If you deploy it for
others, add per-user accounts, per-user storage prefixes and an audit trail before
you do — the current session model assumes one trusted operator.
