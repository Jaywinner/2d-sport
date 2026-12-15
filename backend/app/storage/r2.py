"""Cloudflare R2 adapter (S3-compatible API).

R2 is used because its free allowance includes 10 GB-month of storage and
zero-cost egress, which suits a temporary-media workspace. The same adapter works
against any S3-compatible endpoint; only the endpoint URL and bucket change.
"""

from __future__ import annotations

import mimetypes
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ..settings import R2Config
from .base import ObjectInfo, StorageAdapter, StorageError


class R2Storage(StorageAdapter):
    name = "r2"

    def __init__(self, config: R2Config) -> None:
        if not config.configured:
            raise StorageError(
                "Cloudflare R2 is selected but R2_ACCOUNT_ID/R2_ACCESS_KEY_ID/"
                "R2_SECRET_ACCESS_KEY/R2_BUCKET are incomplete."
            )
        self.config = config
        endpoint = config.endpoint or f"https://{config.account_id}.r2.cloudflarestorage.com"
        self.bucket = config.bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=config.access_key_id,
            aws_secret_access_key=config.secret_access_key,
            region_name="auto",
            config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
        )

    def _guard(self, operation: str, exc: Exception) -> StorageError:
        return StorageError(f"R2 {operation} failed: {exc}")

    def upload_file(self, key: str, path: str, content_type: str | None = None) -> ObjectInfo:
        ctype = content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        try:
            self.client.upload_file(path, self.bucket, key, ExtraArgs={"ContentType": ctype})
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("upload", exc) from exc
        return self.stat(key) or ObjectInfo(key=key, size=0)

    def upload_bytes(self, key: str, data: bytes, content_type: str | None = None) -> ObjectInfo:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType=content_type or "application/octet-stream",
            )
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("upload", exc) from exc
        return ObjectInfo(
            key=key, size=len(data), modified_at=datetime.now(timezone.utc), content_type=content_type
        )

    def download_bytes(self, key: str) -> bytes:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            return response["Body"].read()
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("download", exc) from exc

    def download_to_file(self, key: str, path: str) -> str:
        try:
            self.client.download_file(self.bucket, key, path)
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("download", exc) from exc
        return path

    def delete(self, key: str) -> bool:
        existed = self.exists(key)
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("delete", exc) from exc
        return existed

    def list(self, prefix: str = "") -> list[ObjectInfo]:
        results: list[ObjectInfo] = []
        paginator = self.client.get_paginator("list_objects_v2")
        try:
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    results.append(
                        ObjectInfo(
                            key=item["Key"],
                            size=item.get("Size", 0),
                            modified_at=item.get("LastModified"),
                        )
                    )
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("list", exc) from exc
        return results

    def exists(self, key: str) -> bool:
        return self.stat(key) is not None

    def stat(self, key: str) -> ObjectInfo | None:
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise self._guard("stat", exc) from exc
        except BotoCoreError as exc:
            raise self._guard("stat", exc) from exc
        return ObjectInfo(
            key=key,
            size=response.get("ContentLength", 0),
            modified_at=response.get("LastModified"),
            content_type=response.get("ContentType"),
        )

    def signed_url(self, key: str, expires_in: int = 900) -> str:
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except (BotoCoreError, ClientError) as exc:
            raise self._guard("sign", exc) from exc
