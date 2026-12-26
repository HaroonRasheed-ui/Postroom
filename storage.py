"""Persistent per-tenant media storage abstraction (local disk or S3/R2/MinIO)."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol


def build_media_key(company_id: int, kind: str, ext: str) -> str:
    """Build a deterministic per-company storage key: companies/{company_id}/{kind}/{yyyy}/{mm}/{uuid}.{ext}."""
    now = datetime.now(timezone.utc)
    clean_ext = ext.lstrip(".").lower() or "bin"
    clean_kind = "".join(c for c in (kind or "media").lower() if c.isalnum() or c in ("_", "-")) or "media"
    return f"companies/{int(company_id)}/{clean_kind}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}.{clean_ext}"


class StorageBackend(Protocol):
    def put(self, key: str, data: bytes | Path, content_type: str = "application/octet-stream") -> dict[str, Any]: ...
    def get_url(self, key: str, expires: int = 3600) -> str: ...
    def delete(self, key: str) -> bool: ...
    def exists(self, key: str) -> bool: ...
    def read_bytes(self, key: str) -> bytes | None: ...


class LocalStorageBackend:
    """Persistent local filesystem storage under MEDIA_ROOT (default ./data/media)."""

    def __init__(self, root: str | Path | None = None) -> None:
        raw = root or os.getenv("MEDIA_ROOT", "./data/media").strip() or "./data/media"
        self.root = Path(raw).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        clean = key.lstrip("/").replace("..", "")
        target = (self.root / clean).resolve()
        if not str(target).startswith(str(self.root)):
            raise ValueError("Invalid storage key path.")
        return target

    def put(self, key: str, data: bytes | Path, content_type: str = "application/octet-stream") -> dict[str, Any]:
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, Path):
            shutil.copyfile(data, dest)
            raw = dest.read_bytes()
        else:
            raw = bytes(data)
            dest.write_bytes(raw)
        return {
            "key": key,
            "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "content_type": content_type,
        }

    def get_url(self, key: str, expires: int = 3600) -> str:
        from video.social.service import signed_public_media_key_url

        signed = signed_public_media_key_url(key, ttl_seconds=expires)
        return signed or f"/api/media/local/{key}"

    def delete(self, key: str) -> bool:
        p = self._resolve(key)
        if p.is_file():
            p.unlink()
            return True
        return False

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    def read_bytes(self, key: str) -> bytes | None:
        p = self._resolve(key)
        return p.read_bytes() if p.is_file() else None

    def local_path(self, key: str) -> Path | None:
        p = self._resolve(key)
        return p if p.is_file() else None


class S3StorageBackend:
    """S3-compatible object storage (AWS S3, Cloudflare R2, MinIO)."""

    def __init__(
        self,
        *,
        endpoint_url: str | None = None,
        bucket: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        public_base_url: str | None = None,
        client: Any = None,
    ) -> None:
        self.endpoint_url = (endpoint_url if endpoint_url is not None else os.getenv("S3_ENDPOINT_URL", "")).strip() or None
        self.bucket = (bucket if bucket is not None else os.getenv("S3_BUCKET", "")).strip()
        self.access_key = (access_key if access_key is not None else os.getenv("S3_ACCESS_KEY", "")).strip()
        self.secret_key = (secret_key if secret_key is not None else os.getenv("S3_SECRET_KEY", "")).strip()
        self.public_base_url = (public_base_url if public_base_url is not None else os.getenv("S3_PUBLIC_BASE_URL", "")).strip().rstrip("/")
        if client is not None:
            self._client = client
        else:
            import boto3

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=self.access_key or None,
                aws_secret_access_key=self.secret_key or None,
            )

    def put(self, key: str, data: bytes | Path, content_type: str = "application/octet-stream") -> dict[str, Any]:
        raw = data.read_bytes() if isinstance(data, Path) else bytes(data)
        self._client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=raw,
            ContentType=content_type,
        )
        return {
            "key": key,
            "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "content_type": content_type,
        }

    def get_url(self, key: str, expires: int = 3600) -> str:
        if self.public_base_url:
            return f"{self.public_base_url}/{key.lstrip('/')}"
        return str(
            self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=int(expires),
            )
        )

    def delete(self, key: str) -> bool:
        self._client.delete_object(Bucket=self.bucket, Key=key)
        return True

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:  # noqa: BLE001
            return False

    def read_bytes(self, key: str) -> bytes | None:
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except Exception:  # noqa: BLE001
            return None


def get_storage() -> StorageBackend:
    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    if backend == "s3":
        return S3StorageBackend()
    return LocalStorageBackend()
