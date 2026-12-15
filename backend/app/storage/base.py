"""Provider-independent object storage contract.

Application code only ever talks to this interface, so swapping Cloudflare R2 for
another S3-compatible provider (Backblaze B2, MinIO, Wasabi) or for local disk in
development is a configuration change.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from datetime import datetime


class StorageError(RuntimeError):
    """Raised when the storage provider rejects or fails an operation."""


@dataclass
class ObjectInfo:
    key: str
    size: int
    modified_at: datetime | None = None
    content_type: str | None = None
    exists: bool = True


class StorageAdapter(abc.ABC):
    """Object storage operations required by the production pipeline."""

    name: str = "abstract"

    @abc.abstractmethod
    def upload_file(self, key: str, path: str, content_type: str | None = None) -> ObjectInfo: ...

    @abc.abstractmethod
    def upload_bytes(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo: ...

    @abc.abstractmethod
    def download_bytes(self, key: str) -> bytes: ...

    @abc.abstractmethod
    def download_to_file(self, key: str, path: str) -> str: ...

    @abc.abstractmethod
    def delete(self, key: str) -> bool:
        """Delete an object. Returns True if it existed, False if already absent.

        Must be idempotent: calling it twice must not raise.
        """

    @abc.abstractmethod
    def list(self, prefix: str = "") -> list[ObjectInfo]: ...

    @abc.abstractmethod
    def exists(self, key: str) -> bool: ...

    @abc.abstractmethod
    def stat(self, key: str) -> ObjectInfo | None: ...

    @abc.abstractmethod
    def signed_url(self, key: str, expires_in: int = 900) -> str: ...

    def health(self) -> tuple[bool, str]:
        """Cheap liveness probe used by the admin screen."""
        try:
            self.list("")
            return True, f"{self.name} reachable"
        except Exception as exc:  # pragma: no cover - depends on provider
            return False, f"{self.name} error: {exc}"
