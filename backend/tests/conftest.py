"""Shared fixtures.

The application reads all configuration from the environment at import time, so
the environment is prepared before any application module is imported.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "studio.db"))
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("ADMIN_EMAIL", "studio@localhost")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-password")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("BACKEND_API_TOKEN", "service-token")
    monkeypatch.setenv("PROVIDER_MODE", "offline")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("RETENTION_DAYS", "7")
    monkeypatch.setenv("FAILED_RETENTION_HOURS", "48")

    from app.settings import reset_settings_cache
    from app import storage

    reset_settings_cache()
    storage.reset_storage_cache()
    yield
    reset_settings_cache()
    storage.reset_storage_cache()


@pytest.fixture()
def db(env):
    from app.db import connect, init_db

    init_db()
    with connect() as conn:
        yield conn


@pytest.fixture()
def episode_id(db):
    from app import jobs

    return jobs.create_episode(
        db,
        topic="Why does everyone want to play like Pep Guardiola?",
        description="test",
        audience="football fans",
        tone="informative",
        target_duration_sec=45,
        extra_instructions=None,
        provider_mode="offline",
        is_pilot=True,
    )


@pytest.fixture()
def client(env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
