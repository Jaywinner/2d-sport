"""FastAPI application: dashboard API, media delivery, admin operations."""

from __future__ import annotations

import json
import mimetypes
import re
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import assets, jobs, quota, retention
from .db import connect, init_db
from .providers import provider_status
from .providers.base import ProviderError, ProviderUnavailable
from .pipeline.illustrations import manual_review
from .pipeline.content import update_scene_qa_status
from .security import (
    SlidingWindowLimiter,
    hash_token,
    iso,
    login_rate_limited,
    new_session_token,
    parse_iso,
    password_matches_settings,
    record_login_attempt,
    session_expiry,
    utcnow,
    verify_media_signature,
)
from .settings import get_settings
from .storage import LocalStorage, StorageError, get_storage

settings = get_settings()
init_db()

from contextlib import asynccontextmanager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

_episode_limiter = SlidingWindowLimiter(limit=30, window_seconds=3600)
_login_limiter = SlidingWindowLimiter(limit=20, window_seconds=900)


# --------------------------------------------------------------------------- auth

class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=512)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _session_user(request: Request) -> dict[str, Any] | None:
    token = request.headers.get("authorization", "")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        token = request.cookies.get("fss_session", "")
    if not token:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE token_hash=?", (hash_token(token),)
        ).fetchone()
        if row is None:
            return None
        expires = parse_iso(row["expires_at"])
        if expires is None or expires <= utcnow():
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (hash_token(token),))
            return None
        conn.execute(
            "UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (iso(), hash_token(token))
        )
        return {"email": row["email"], "token_hash": row["token_hash"]}


def require_auth(request: Request) -> dict[str, Any]:
    api_token = request.headers.get("x-api-token")
    if settings.api_token and api_token and api_token == settings.api_token:
        return {"email": "service", "service": True}
    user = _session_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request) -> JSONResponse:
    ip = _client_ip(request)
    if not _login_limiter.allow(ip):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
    if not (settings.admin_password or settings.admin_password_hash):
        raise HTTPException(
            status_code=503,
            detail="Dashboard login is not configured. Set ADMIN_PASSWORD or ADMIN_PASSWORD_HASH.",
        )
    with connect() as conn:
        if login_rate_limited(conn, ip):
            raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.")
        success = password_matches_settings(payload.password)
        record_login_attempt(conn, ip, success)
        if not success:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        token = new_session_token()
        conn.execute(
            "INSERT INTO sessions(token_hash, email, created_at, expires_at, last_seen_at) "
            "VALUES(?,?,?,?,?)",
            (hash_token(token), settings.admin_email, iso(), iso(session_expiry()), iso()),
        )
    response = JSONResponse({"token": token, "email": settings.admin_email, "expires_at": iso(session_expiry())})
    response.set_cookie(
        "fss_session",
        token,
        httponly=True,
        samesite="lax",
        secure=settings.env == "production",
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )
    return response


@app.post("/api/auth/logout")
def logout(request: Request) -> dict[str, str]:
    user = _session_user(request)
    if user:
        with connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (user["token_hash"],))
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie("fss_session", path="/")
    return response


@app.get("/api/auth/session")
def session_info(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"email": user["email"], "service": bool(user.get("service"))}


# ------------------------------------------------------------------------ config

@app.get("/api/health")
def health() -> dict[str, Any]:
    ok, detail = get_storage().health()
    return {
        "status": "ok",
        "storage": {"backend": settings.storage_backend, "ok": ok, "detail": detail},
        "provider_mode": settings.provider_mode,
        "warnings": settings.validate(),
    }


@app.get("/api/config")
def config(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {
        "app": settings.app_name,
        "env": settings.env,
        "providers": provider_status(),
        "storage": {"backend": settings.storage_backend, "quota_bytes": settings.r2.quota_bytes},
        "retention_days": settings.retention_days,
        "failed_retention_hours": settings.failed_retention_hours,
        "quality": {
            "image_score_threshold": settings.image_score_threshold,
            "max_image_attempts": settings.max_image_attempts,
            "max_video_corrections": settings.max_video_corrections,
        },
        "video": {
            "width": settings.video_width,
            "height": settings.video_height,
            "fps": settings.video_fps,
        },
        "warnings": settings.validate(),
        "youtube": {
            "configured": bool(settings.youtube_client_secret_path),
            "default_privacy": settings.youtube_default_privacy,
        },
    }


# ---------------------------------------------------------------------- episodes

class EpisodeRequest(BaseModel):
    topic: str = Field(min_length=4, max_length=300)
    description: str | None = Field(default=None, max_length=4000)
    audience: str | None = Field(default=None, max_length=300)
    tone: str | None = Field(default=None, max_length=300)
    target_duration_sec: int = Field(default=600, ge=30, le=1500)
    extra_instructions: str | None = Field(default=None, max_length=4000)
    is_pilot: bool = False


class ReviewRequest(BaseModel):
    action: str = Field(pattern="^(approve|reject|regenerate)$")
    note: str | None = Field(default=None, max_length=2000)
    allow_override: bool = False


class ApprovalRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


def _maybe_json(value: Any) -> Any:
    """Parse a JSON column, tolerating rows written by older builds.

    An unparsable value used to take the whole episode page down with a 500; a
    single malformed log row must never hide a finished video from its owner.
    """
    if not value:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {"raw": str(value)}


def _episode_or_404(conn, episode_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Episode not found")
    return dict(row)


def _episode_summary(row: dict[str, Any], conn) -> dict[str, Any]:
    remaining = None
    if row.get("expires_at"):
        expiry = parse_iso(row["expires_at"])
        if expiry:
            remaining = max(0, int((expiry - utcnow()).total_seconds()))
    return {
        "id": row["id"],
        "title": row["title"],
        "topic": row["topic"],
        "status": row["status"],
        "stage_detail": row["stage_detail"],
        "progress": row["progress"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
        "expires_at": row["expires_at"],
        "remaining_seconds": remaining,
        "qa_verdict": row["qa_verdict"],
        "qa_score": row["qa_score"],
        "approval_status": row["approval_status"],
        "video_key": row["video_key"],
        "video_size": row["video_size"],
        "video_duration_sec": row["video_duration_sec"],
        "storage_bytes": assets.episode_bytes(conn, row["id"]),
        "deleted_at": row["deleted_at"],
        "provider_mode": row["provider_mode"],
        "providers": _episode_providers(row, conn),
        "is_pilot": bool(row["is_pilot"]),
        "error": row["error"],
    }


def _episode_providers(row: dict[str, Any], conn) -> dict[str, Any]:
    """Which vendor actually produced this episode's assets.

    ``provider_mode`` alone is no longer the whole story: narration can come from
    Gemini while illustrations come from Cloudflare Workers AI, so the UI reads the
    providers recorded against the stored assets.
    """

    def distinct(table: str) -> list[str]:
        try:
            rows = conn.execute(
                f"SELECT DISTINCT provider FROM {table} WHERE episode_id=? AND provider IS NOT NULL",
                (row["id"],),
            ).fetchall()
        except Exception:  # pragma: no cover - older database without the column
            return []
        return sorted({r["provider"] for r in rows if r["provider"]})

    images = distinct("illustrations")
    narration = distinct("narration_segments")
    simulated = row["provider_mode"] != "gemini" or any(
        name.startswith("offline") for name in images + narration
    )
    return {
        "mode": row["provider_mode"],
        "images": images,
        "narration": narration,
        "simulated": simulated,
    }


@app.post("/api/episodes", status_code=201)
def create_episode(
    payload: EpisodeRequest, request: Request, user: dict[str, Any] = Depends(require_auth)
) -> dict[str, Any]:
    if not _episode_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Episode creation rate limit reached")
    with connect() as conn:
        duplicate = conn.execute(
            "SELECT id FROM episodes WHERE topic=? AND status NOT IN ('COMPLETED','FAILED','APPROVED') "
            "AND deleted_at IS NULL",
            (payload.topic.strip(),),
        ).fetchone()
        if duplicate:
            raise HTTPException(
                status_code=409,
                detail=f"An episode for this topic is already active ({duplicate['id']}).",
            )
        ok, reason = assets.has_capacity(conn, required_bytes=80 * 1024 * 1024)
        if not ok:
            raise HTTPException(status_code=507, detail=reason)
        episode_id = jobs.create_episode(
            conn,
            topic=payload.topic.strip(),
            description=payload.description,
            audience=payload.audience,
            tone=payload.tone,
            target_duration_sec=payload.target_duration_sec,
            extra_instructions=payload.extra_instructions,
            provider_mode=settings.provider_mode,
            is_pilot=payload.is_pilot,
        )
    return {"id": episode_id, "status": "QUEUED"}


@app.get("/api/episodes")
def list_episodes(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM episodes ORDER BY created_at DESC LIMIT 200").fetchall()
        return {"episodes": [_episode_summary(dict(row), conn) for row in rows]}


@app.get("/api/episodes/{episode_id}")
def episode_detail(episode_id: str, user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
        sources = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM sources WHERE episode_id=? ORDER BY id", (episode_id,)
            ).fetchall()
        ]
        research = conn.execute(
            "SELECT payload FROM research WHERE episode_id=?", (episode_id,)
        ).fetchone()
        script = conn.execute(
            "SELECT payload FROM scripts WHERE episode_id=?", (episode_id,)
        ).fetchone()
        storyboard = conn.execute(
            "SELECT payload FROM storyboards WHERE episode_id=?", (episode_id,)
        ).fetchone()
        illustrations = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM illustrations WHERE episode_id=? ORDER BY scene_id, attempt",
                (episode_id,),
            ).fetchall()
        ]
        for illustration in illustrations:
            illustration["url"] = (
                assets.signed_url(illustration["storage_key"])
                if illustration["storage_key"]
                else None
            )
            illustration["critical_defects"] = json.loads(illustration["critical_defects"] or "[]")
            illustration["breakdown"] = json.loads(illustration["breakdown"] or "null")
        narration = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM narration_segments WHERE episode_id=? ORDER BY scene_id",
                (episode_id,),
            ).fetchall()
        ]
        for segment in narration:
            segment["url"] = assets.signed_url(segment["storage_key"]) if segment["storage_key"] else None
            segment["qa"] = _maybe_json(segment["qa"])
        qa_reports = [
            {
                **{k: row[k] for k in row.keys() if k != "payload"},
                "payload": _maybe_json(row["payload"]),
            }
            for row in conn.execute(
                "SELECT * FROM qa_reports WHERE episode_id=? ORDER BY created_at", (episode_id,)
            ).fetchall()
        ]
        events = [
            {**dict(row), "data": _maybe_json(row["data"])}
            for row in conn.execute(
                "SELECT * FROM job_events WHERE episode_id=? ORDER BY id DESC LIMIT 200",
                (episode_id,),
            ).fetchall()
        ]
        objects = assets.probe_assets(conn, episode_id)
        for obj in objects:
            obj["url"] = assets.signed_url(obj["key"]) if not obj["deleted_at"] else None
        summary = _episode_summary(episode, conn)
        return {
            "episode": summary,
            "research": json.loads(research["payload"]) if research else None,
            "script": json.loads(script["payload"]) if script else None,
            "storyboard": json.loads(storyboard["payload"]) if storyboard else None,
            "sources": sources,
            "illustrations": illustrations,
            "narration": narration,
            "qa_reports": qa_reports,
            "jobs": jobs.episode_jobs(conn, episode_id),
            "events": events,
            "objects": objects,
            "video_url": assets.signed_url(episode["video_key"]) if episode["video_key"] else None,
        }


@app.post("/api/episodes/{episode_id}/approve")
def approve_episode(
    episode_id: str,
    payload: ApprovalRequest,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
        if episode["status"] not in {"AWAITING_APPROVAL", "APPROVED"}:
            raise HTTPException(
                status_code=409,
                detail=f"Episode is {episode['status']}; only QA-passed episodes can be approved.",
            )
        if episode["qa_verdict"] not in {"PASS", "PASS_WITH_WARNINGS"}:
            raise HTTPException(status_code=409, detail="Episode has not passed video QA.")
        conn.execute(
            "UPDATE episodes SET status='APPROVED', approval_status='APPROVED', approved_at=?, "
            "approved_by=?, stage_detail=?, updated_at=? WHERE id=?",
            (
                iso(),
                user["email"],
                "Approved" + (f": {payload.note}" if payload.note else ""),
                iso(),
                episode_id,
            ),
        )
        conn.execute(
            "INSERT INTO job_events(episode_id, level, message, created_at) VALUES(?,?,?,?)",
            (episode_id, "info", f"Human approval recorded by {user['email']}", iso()),
        )
    return {"status": "APPROVED", "approved_by": user["email"]}


@app.post("/api/episodes/{episode_id}/reject")
def reject_episode(
    episode_id: str,
    payload: ApprovalRequest,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    with connect() as conn:
        _episode_or_404(conn, episode_id)
        conn.execute(
            "UPDATE episodes SET approval_status='REJECTED', status='BLOCKED', "
            "stage_detail=?, updated_at=? WHERE id=?",
            (f"Rejected by {user['email']}" + (f": {payload.note}" if payload.note else ""), iso(), episode_id),
        )
        conn.execute(
            "INSERT INTO job_events(episode_id, level, message, created_at) VALUES(?,?,?,?)",
            (episode_id, "warn", f"Episode rejected by {user['email']}", iso()),
        )
    return {"status": "REJECTED"}


@app.post("/api/episodes/{episode_id}/retry")
def retry_episode(episode_id: str, user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
        if episode["status"] not in {"FAILED", "BLOCKED", "QUEUED"}:
            raise HTTPException(status_code=409, detail=f"Episode is {episode['status']}; nothing to retry.")
        job_id = jobs.enqueue_job(conn, episode_id, reason="manual retry")
        if job_id is None:
            raise HTTPException(status_code=409, detail="A job is already active for this episode.")
    return {"status": "QUEUED", "job_id": job_id}


@app.post("/api/episodes/{episode_id}/delete-now")
def delete_episode_media(episode_id: str, user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
        active = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE episode_id=? AND status IN ('QUEUED','RUNNING')",
            (episode_id,),
        ).fetchone()["n"]
        if active:
            raise HTTPException(
                status_code=409,
                detail="A job is running for this episode. Wait for it to finish or fail before deleting.",
            )
        storage = get_storage()
        deleted, failures = 0, []
        rows = conn.execute(
            "SELECT key FROM storage_objects WHERE episode_id=? AND deleted_at IS NULL",
            (episode_id,),
        ).fetchall()
        for row in rows:
            try:
                storage.delete(row["key"])
                conn.execute(
                    "UPDATE storage_objects SET deleted_at=? WHERE key=?", (iso(), row["key"])
                )
                deleted += 1
            except (StorageError, Exception) as exc:  # noqa: BLE001
                conn.execute(
                    "UPDATE storage_objects SET delete_attempts=delete_attempts+1, last_error=? "
                    "WHERE key=?",
                    (str(exc)[:400], row["key"]),
                )
                failures.append(row["key"])
        conn.execute(
            "UPDATE episodes SET video_key=NULL, video_size=NULL, deleted_at=?, storage_bytes=0, "
            "stage_detail=?, updated_at=? WHERE id=?",
            (iso(), f"Media deleted by {user['email']}", iso(), episode_id),
        )
        # Rows stay for the QA and review history, but the files are gone, so
        # nothing should keep handing out a key that cannot be opened.
        conn.execute("UPDATE illustrations SET storage_key=NULL WHERE episode_id=?", (episode_id,))
        conn.execute(
            "UPDATE narration_segments SET storage_key=NULL WHERE episode_id=?", (episode_id,)
        )
        conn.execute(
            "INSERT INTO job_events(episode_id, level, message, created_at) VALUES(?,?,?,?)",
            (episode_id, "warn", f"Media deleted on request by {user['email']}", iso()),
        )
    return {"deleted": deleted, "failed": failures}


@app.post("/api/episodes/{episode_id}/illustrations/{illustration_id}/review")
def review_illustration(
    episode_id: str,
    illustration_id: str,
    payload: ReviewRequest,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    with connect() as conn:
        _episode_or_404(conn, episode_id)
        try:
            result = manual_review(
                conn,
                episode_id=episode_id,
                illustration_id=illustration_id,
                action=payload.action,
                reviewer=user["email"],
                note=payload.note,
                allow_override=payload.allow_override,
                settings=settings,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.action == "approve":
            row = conn.execute(
                "SELECT scene_id FROM illustrations WHERE id=?", (illustration_id,)
            ).fetchone()
            update_scene_qa_status_conn(conn, episode_id, row["scene_id"], "MANUAL_APPROVED")
        conn.execute(
            "INSERT INTO job_events(episode_id, level, message, created_at) VALUES(?,?,?,?)",
            (
                episode_id,
                "info",
                f"Illustration {illustration_id} {payload.action}d by {user['email']}"
                + (" (critical-defect override)" if payload.allow_override else ""),
                iso(),
            ),
        )
        if payload.action in {"approve", "regenerate"}:
            jobs.enqueue_job(conn, episode_id, reason="illustration review")
    return result


def update_scene_qa_status_conn(conn, episode_id: str, scene_id: str, status: str) -> None:
    row = conn.execute(
        "SELECT payload FROM storyboards WHERE episode_id=?", (episode_id,)
    ).fetchone()
    if not row:
        return
    payload = json.loads(row["payload"])
    for scene in payload.get("scenes", []):
        if scene.get("scene_id") == scene_id:
            scene["image_qa_status"] = status
    conn.execute(
        "UPDATE storyboards SET payload=? WHERE episode_id=?", (json.dumps(payload), episode_id)
    )


@app.get("/api/episodes/{episode_id}/download")
def download_video(episode_id: str, request: Request, user: dict[str, Any] = Depends(require_auth)):
    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
    if not episode["video_key"]:
        raise HTTPException(status_code=404, detail="No rendered video is available for this episode.")
    filename = _safe_filename(f"{episode['title']}.mp4")
    return _serve_object(episode["video_key"], request, download_name=filename)


@app.get("/api/episodes/{episode_id}/assets/{asset_kind}/download")
def download_asset(
    episode_id: str,
    asset_kind: str,
    request: Request,
    user: dict[str, Any] = Depends(require_auth),
):
    with connect() as conn:
        _episode_or_404(conn, episode_id)
        row = conn.execute(
            "SELECT key FROM storage_objects WHERE episode_id=? AND kind=? AND deleted_at IS NULL "
            "ORDER BY created_at DESC LIMIT 1",
            (episode_id, asset_kind),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"No {asset_kind} asset stored for this episode")
    return _serve_object(row["key"], request, download_name=Path(row["key"]).name)


@app.get("/api/episodes/{episode_id}/bundle")
def download_bundle(episode_id: str, request: Request, user: dict[str, Any] = Depends(require_auth)):
    """Zip the episode's reviewable assets (script, storyboard, illustrations, audio, QA)."""
    import io
    import zipfile

    with connect() as conn:
        episode = _episode_or_404(conn, episode_id)
        rows = conn.execute(
            "SELECT key, kind FROM storage_objects WHERE episode_id=? AND deleted_at IS NULL "
            "AND kind IN ('illustration','narration','qa','manifest','audio','video')",
            (episode_id,),
        ).fetchall()
        payloads = {
            "research.json": conn.execute(
                "SELECT payload FROM research WHERE episode_id=?", (episode_id,)
            ).fetchone(),
            "script.json": conn.execute(
                "SELECT payload FROM scripts WHERE episode_id=?", (episode_id,)
            ).fetchone(),
            "storyboard.json": conn.execute(
                "SELECT payload FROM storyboards WHERE episode_id=?", (episode_id,)
            ).fetchone(),
        }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", _bundle_readme(episode))
        for name, row in payloads.items():
            if row:
                archive.writestr(name, row["payload"])
        storage = get_storage()
        for row in rows:
            try:
                data = storage.download_bytes(row["key"])
            except StorageError:
                continue
            archive.writestr(f"{row['kind']}/{Path(row['key']).name}", data)
    buffer.seek(0)
    filename = _safe_filename(f"{episode['title']}-assets.zip")
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/episodes/{episode_id}/events")
def episode_events(episode_id: str, user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        _episode_or_404(conn, episode_id)
        rows = conn.execute(
            "SELECT * FROM job_events WHERE episode_id=? ORDER BY id DESC LIMIT 300", (episode_id,)
        ).fetchall()
    return {
        "events": [
            {**dict(row), "data": json.loads(row["data"]) if row["data"] else None} for row in rows
        ]
    }


# --------------------------------------------------------------------- dashboard

@app.get("/api/dashboard")
def dashboard(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        totals = {
            "episodes": conn.execute("SELECT COUNT(*) AS n FROM episodes").fetchone()["n"],
            "active": conn.execute(
                "SELECT COUNT(*) AS n FROM episodes WHERE status IN "
                "('QUEUED','RESEARCHING','SCRIPTING','STORYBOARDING','GENERATING_IMAGES',"
                "'INSPECTING_IMAGES','GENERATING_NARRATION','RENDERING','INSPECTING_VIDEO')"
            ).fetchone()["n"],
            "awaiting_approval": conn.execute(
                "SELECT COUNT(*) AS n FROM episodes WHERE status='AWAITING_APPROVAL'"
            ).fetchone()["n"],
            "approved": conn.execute(
                "SELECT COUNT(*) AS n FROM episodes WHERE status IN ('APPROVED','COMPLETED')"
            ).fetchone()["n"],
            "failed": conn.execute(
                "SELECT COUNT(*) AS n FROM episodes WHERE status IN ('FAILED','BLOCKED')"
            ).fetchone()["n"],
        }
        recent = [
            _episode_summary(dict(row), conn)
            for row in conn.execute(
                "SELECT * FROM episodes ORDER BY created_at DESC LIMIT 6"
            ).fetchall()
        ]
        activity = [
            {**dict(row), "data": json.loads(row["data"]) if row["data"] else None}
            for row in conn.execute(
                "SELECT * FROM job_events ORDER BY id DESC LIMIT 25"
            ).fetchall()
        ]
        storage = assets.storage_usage(conn)
    return {
        "totals": totals,
        "recent": recent,
        "activity": activity,
        "storage": storage,
        "providers": provider_status(),
        "warnings": settings.validate(),
    }


@app.get("/api/admin/cleanup")
def cleanup_status(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        return retention.cleanup_status(conn)


@app.post("/api/admin/cleanup")
def run_cleanup(
    dry_run: bool = Query(default=False), user: dict[str, Any] = Depends(require_auth)
) -> dict[str, Any]:
    with connect() as conn:
        result = retention.run_cleanup(conn, dry_run=dry_run)
        conn.execute(
            "INSERT INTO job_events(level, message, data, created_at) VALUES(?,?,?,?)",
            (
                "info",
                f"Manual cleanup run by {user['email']}",
                json.dumps(result),
                iso(),
            ),
        )
    return result


@app.get("/api/admin/storage")
def storage_detail(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    with connect() as conn:
        usage = assets.storage_usage(conn)
        objects = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM storage_objects ORDER BY created_at DESC LIMIT 300"
            ).fetchall()
        ]
    return {"usage": usage, "objects": objects}


@app.get("/api/admin/quota")
def quota_detail(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    """Today's AI spend against the studio's own caps, and when they reset."""
    settings = get_settings()
    with connect() as conn:
        ledger = quota.Ledger(conn, settings.ai_caps())
        usage = [
            {"kind": item.kind, "spent": item.spent, "cap": item.cap, "remaining": item.remaining}
            for item in ledger.usage()
        ]
        recent = [
            dict(row)
            for row in conn.execute(
                "SELECT day, kind, provider, model, units, episode_id, created_at "
                "FROM ai_spend ORDER BY id DESC LIMIT 60"
            ).fetchall()
        ]
    return {
        "day": quota.Ledger.day(),
        "usage": usage,
        "reset_at": iso(quota.next_reset()),
        "recent": recent,
    }


# ------------------------------------------------------------------------- media

_MEDIA_KEY = re.compile(r"^[A-Za-z0-9._\-/]+$")


@app.get("/api/media/{key:path}")
def serve_media(key: str, request: Request, exp: str | None = None, sig: str | None = None):
    if not _MEDIA_KEY.match(key) or ".." in key:
        raise HTTPException(status_code=400, detail="Invalid media key")
    authorised = verify_media_signature(key, exp, sig) or _has_service_auth(request)
    if not authorised:
        raise HTTPException(status_code=403, detail="Signed URL required")
    return _serve_object(key, request)


def _has_service_auth(request: Request) -> bool:
    api_token = request.headers.get("x-api-token")
    if settings.api_token and api_token and api_token == settings.api_token:
        return True
    return _session_user(request) is not None


def _serve_object(key: str, request: Request, download_name: str | None = None):
    storage = get_storage()
    if isinstance(storage, LocalStorage):
        path = storage.local_path(key)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Object not found")
        media_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        headers = {}
        if download_name:
            headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
        return FileResponse(str(path), media_type=media_type, headers=headers)
    # R2: redirect to a short-lived presigned URL (never expose credentials).
    try:
        url = storage.signed_url(key, expires_in=settings.media_url_ttl_seconds)
    except StorageError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if download_name:
        url = f"{url}&response-content-disposition=attachment%3B%20filename%3D%22{download_name}%22"
    return RedirectResponse(url, status_code=307)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "", name).strip() or "episode"
    return cleaned[:120]


def _bundle_readme(episode: dict[str, Any]) -> str:
    return (
        f"{episode['title']}\n"
        f"Episode ID: {episode['id']}\n"
        f"QA verdict: {episode.get('qa_verdict')} ({episode.get('qa_score')})\n"
        f"QA passed at: {episode.get('qa_passed_at')}\n"
        f"Temporary media expires: {episode.get('expires_at')}\n\n"
        "This bundle contains the research, script, storyboard, approved illustrations,\n"
        "narration and QA reports for the episode. Download it before the expiry date;\n"
        "the studio deletes temporary media after the retention window.\n"
    )


@app.exception_handler(ProviderUnavailable)
def provider_unavailable_handler(_request: Request, exc: ProviderUnavailable) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": f"Provider unavailable ({exc.reason}): {exc}"},
    )


@app.exception_handler(ProviderError)
def provider_error_handler(_request: Request, exc: ProviderError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": f"Provider error: {exc}"})
