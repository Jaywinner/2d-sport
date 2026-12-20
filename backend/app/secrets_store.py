"""Credentials entered in the dashboard, kept out of the database.

A key typed into the settings screen has to survive a restart, but it must not end
up in a file anyone copies around. So it lives in one JSON file beside the
database, in a 0700 directory, written 0600 and replaced atomically. Nothing here
is ever returned by an API response, written to a log, or included in an error
message: callers get :func:`hint` when they need to show that a key is set.

This protects against a copied database, a database dump in a bug report, or a
backup that includes SQLite files. It does not protect against an attacker who can
read the application user's files, and it is not encryption at rest; that needs a
KMS, which is out of scope for a free-first deployment. ``docs/SECURITY.md`` says
so in the same words.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .settings import get_settings

FILE_NAME = "credentials.json"


def secrets_dir() -> Path:
    return get_settings().database_path.parent / "secrets"


def secrets_path() -> Path:
    return secrets_dir() / FILE_NAME


def _read() -> dict[str, str]:
    path = secrets_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # A corrupt file must not take the dashboard down with it. The values are
        # unreadable anyway, so behave as if nothing was stored and let the
        # operator paste the key again.
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v}


def _write(data: dict[str, str]) -> None:
    directory = secrets_dir()
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    handle, temp_name = tempfile.mkstemp(dir=directory, prefix=".credentials-", suffix=".tmp")
    try:
        os.fchmod(handle, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
        os.replace(temp_name, secrets_path())
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    os.chmod(secrets_path(), 0o600)


def get(name: str) -> str | None:
    return _read().get(name)


def set(name: str, value: str) -> None:
    value = (value or "").strip()
    if not value:
        clear(name)
        return
    data = _read()
    data[name] = value
    _write(data)


def clear(name: str) -> bool:
    data = _read()
    if name not in data:
        return False
    data.pop(name, None)
    _write(data)
    return True


def hint(value: str | None) -> str | None:
    """A fingerprint safe to show: enough to recognise a key, not enough to use it."""
    if not value:
        return None
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}…{value[-4:]}"


def describe() -> dict[str, Any]:
    """What the dashboard may know about the stored secrets."""
    data = _read()
    return {
        "path": str(secrets_path()),
        "exists": secrets_path().exists(),
        "names": sorted(data),
        "gemini_api_key": hint(data.get("gemini_api_key")),
    }
