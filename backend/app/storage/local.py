"""Filesystem storage adapter for local development and CI."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..security import make_signed_media_url
from .base import ObjectInfo, StorageAdapter, StorageError


class LocalStorage(StorageAdapter):
    name = "local"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        cleaned = key.lstrip("/")
        if ".." in Path(cleaned).parts:
            raise StorageError(f"Invalid storage key: {key}")
        return self.root / cleaned

    def upload_file(self, key: str, path: str, content_type: str | None = None) -> ObjectInfo:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        return self.stat(key) or ObjectInfo(key=key, size=0)

    def upload_bytes(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return ObjectInfo(key=key, size=len(data), modified_at=datetime.now(timezone.utc), content_type=content_type)

    def download_bytes(self, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise StorageError(f"Object not found: {key}")
        return path.read_bytes()

    def download_to_file(self, key: str, path: str) -> str:
        source = self._path(key)
        if not source.exists():
            raise StorageError(f"Object not found: {key}")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
        return path

    def delete(self, key: str) -> bool:
        path = self._path(key)
        if path.exists():
            path.unlink()
            return True
        return False

    def list(self, prefix: str = "") -> list[ObjectInfo]:
        base = self._path(prefix) if prefix else self.root
        results: list[ObjectInfo] = []
        if not base.exists():
            return results
        candidates = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()]
        for path in candidates:
            rel = path.relative_to(self.root).as_posix()
            results.append(
                ObjectInfo(
                    key=rel,
                    size=path.stat().st_size,
                    modified_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc),
                )
            )
        return results

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def stat(self, key: str) -> ObjectInfo | None:
        path = self._path(key)
        if not path.exists():
            return None
        stat = path.stat()
        return ObjectInfo(
            key=key,
            size=stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, timezone.utc),
        )

    def signed_url(self, key: str, expires_in: int = 900) -> str:
        # Local development still goes through the same signed endpoint the
        # browser uses in production, so the code path is identical.
        return make_signed_media_url(key, ttl_seconds=expires_in)

    def local_path(self, key: str) -> Path:
        return self._path(key)
