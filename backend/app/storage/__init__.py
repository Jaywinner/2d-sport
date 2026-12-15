"""Storage factory. The rest of the app imports ``get_storage()`` only."""

from __future__ import annotations

from functools import lru_cache

from ..settings import get_settings
from .base import ObjectInfo, StorageAdapter, StorageError
from .local import LocalStorage
from .r2 import R2Storage

__all__ = ["ObjectInfo", "StorageAdapter", "StorageError", "LocalStorage", "R2Storage", "get_storage"]


@lru_cache(maxsize=1)
def get_storage() -> StorageAdapter:
    settings = get_settings()
    if settings.storage_backend == "r2":
        return R2Storage(settings.r2)
    return LocalStorage(settings.storage_dir)


def reset_storage_cache() -> None:
    get_storage.cache_clear()
