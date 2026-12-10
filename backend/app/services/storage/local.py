"""Local filesystem storage backend with path traversal and symlink protection."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.core.exceptions import NotFoundError, StorageError
from app.services.storage.base import (
    DownloadAccessDescriptor,
    PresignedUploadTarget,
    StorageBackend,
    StorageHealthStatus,
    StorageUsageStats,
    StoredObjectMetadata,
)
from app.services.storage.keys import validate_storage_key


class LocalStorageBackend(StorageBackend):
    """Cross-platform local filesystem backend rooted at GRABPIC_LOCAL_STORAGE_PATH."""

    provider_name = "local"

    def __init__(self, root_path: Path | str) -> None:
        raw = Path(root_path).expanduser()
        self.root_path = raw.resolve(strict=False)
        self.meta_root = (self.root_path / ".meta").resolve(strict=False)

    def _ensure_root_ready(self) -> None:
        try:
            if self.root_path.exists():
                if self.root_path.is_symlink() or not self.root_path.is_dir():
                    raise StorageError(
                        "Local storage root is not a valid directory",
                        error_code="local_storage_invalid_root",
                        status_code=503,
                    )
            else:
                self.root_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(
                f"Local storage path unavailable: {exc.__class__.__name__}",
                error_code="local_storage_unavailable",
                status_code=503,
            ) from exc

    def _assert_no_symlinks_on_path(self, relative_parts: list[str], base: Path) -> None:
        current = base
        for part in relative_parts:
            current = current / part
            if current.is_symlink():
                raise StorageError(
                    "Symlink escape attempt blocked",
                    error_code="symlink_escape_blocked",
                    status_code=400,
                )

    def _resolve_object_path(self, key: str) -> Path:
        validated = validate_storage_key(key)
        parts = validated.split("/")
        self._assert_no_symlinks_on_path(parts, self.root_path)
        target = (self.root_path / validated).resolve(strict=False)
        if not target.is_relative_to(self.root_path) or target == self.root_path:
            raise StorageError(
                "Resolved object path escapes storage root",
                error_code="path_traversal_blocked",
                status_code=400,
            )
        return target

    def _resolve_meta_path(self, key: str) -> Path:
        validated = validate_storage_key(key)
        parts = validated.split("/")
        self._assert_no_symlinks_on_path(parts[:-1], self.meta_root)
        target = (self.meta_root / f"{validated}.json").resolve(strict=False)
        if not target.is_relative_to(self.meta_root):
            raise StorageError(
                "Resolved metadata path escapes storage root",
                error_code="path_traversal_blocked",
                status_code=400,
            )
        return target

    def _atomic_write_bytes(self, dest: Path, payload: bytes) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", dir=str(dest.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, dest)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def health_check(self) -> StorageHealthStatus:
        try:
            self._ensure_root_ready()
            probe_dir = self.root_path / ".health"
            probe_dir.mkdir(parents=True, exist_ok=True)
            probe_file = probe_dir / f"probe_{uuid.uuid4().hex}.tmp"
            probe_file.write_bytes(b"ok")
            probe_file.unlink(missing_ok=True)
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=True,
                healthy=True,
                message="Local storage directory is writable",
                details={"root_path": str(self.root_path)},
            )
        except StorageError as exc:
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=False,
                healthy=False,
                message=exc.message,
                details={"root_path": str(self.root_path)},
            )
        except OSError as exc:
            return StorageHealthStatus(
                provider=self.provider_name,
                configured=True,
                available=False,
                healthy=False,
                message=f"Local storage write check failed ({exc.__class__.__name__})",
                details={"root_path": str(self.root_path)},
            )

    def save(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredObjectMetadata:
        self._ensure_root_ready()
        target = self._resolve_object_path(key)
        meta_path = self._resolve_meta_path(key)

        etag = hashlib.md5(data, usedforsecurity=False).hexdigest()
        now = datetime.now(UTC)
        clean_meta = {str(k): str(v) for k, v in (metadata or {}).items()}
        meta_payload = {
            "key": key,
            "size_bytes": len(data),
            "content_type": content_type,
            "etag": etag,
            "last_modified": now.isoformat(),
            "custom_metadata": clean_meta,
        }

        try:
            self._atomic_write_bytes(target, data)
            self._atomic_write_bytes(meta_path, json.dumps(meta_payload).encode("utf-8"))
        except StorageError:
            raise
        except OSError as exc:
            raise StorageError(
                f"Failed to save object to local storage ({exc.__class__.__name__})",
                error_code="local_storage_write_failed",
                status_code=503,
            ) from exc

        return StoredObjectMetadata(
            key=key,
            size_bytes=len(data),
            content_type=content_type,
            etag=etag,
            last_modified=now,
            custom_metadata=clean_meta,
        )

    def get(self, key: str) -> bytes:
        target = self._resolve_object_path(key)
        if not target.exists() or not target.is_file():
            raise NotFoundError("Stored object not found", error_code="object_not_found")
        try:
            return target.read_bytes()
        except OSError as exc:
            raise StorageError(
                f"Failed to read object from local storage ({exc.__class__.__name__})",
                error_code="local_storage_read_failed",
                status_code=503,
            ) from exc

    def delete(self, key: str) -> bool:
        target = self._resolve_object_path(key)
        meta_path = self._resolve_meta_path(key)
        existed = target.exists() and target.is_file()
        try:
            if existed:
                target.unlink()
            if meta_path.exists() and meta_path.is_file():
                meta_path.unlink()
        except OSError as exc:
            raise StorageError(
                f"Failed to delete object from local storage ({exc.__class__.__name__})",
                error_code="local_storage_delete_failed",
                status_code=503,
            ) from exc
        return existed

    def exists(self, key: str) -> bool:
        target = self._resolve_object_path(key)
        return target.exists() and target.is_file() and not target.is_symlink()

    def get_metadata(self, key: str) -> StoredObjectMetadata:
        target = self._resolve_object_path(key)
        if not target.exists() or not target.is_file():
            raise NotFoundError("Stored object not found", error_code="object_not_found")

        stat = target.stat()
        meta_path = self._resolve_meta_path(key)
        if meta_path.exists() and meta_path.is_file():
            try:
                raw = json.loads(meta_path.read_text(encoding="utf-8"))
                return StoredObjectMetadata(
                    key=key,
                    size_bytes=stat.st_size,
                    content_type=raw.get("content_type", "application/octet-stream"),
                    etag=raw.get("etag"),
                    last_modified=datetime.fromisoformat(raw["last_modified"])
                    if raw.get("last_modified")
                    else datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                    custom_metadata=raw.get("custom_metadata", {}),
                )
            except (OSError, ValueError, TypeError):
                raw = {}
                if False:
                    raise

        return StoredObjectMetadata(
            key=key,
            size_bytes=stat.st_size,
            content_type="application/octet-stream",
            etag=None,
            last_modified=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            custom_metadata={},
        )

    def generate_upload_url(
        self,
        key: str,
        *,
        content_type: str,
        content_length: int,
        expires_in: int | None = None,
    ) -> PresignedUploadTarget | None:
        validate_storage_key(key)
        return None

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> str | None:
        validate_storage_key(key)
        return None

    def generate_download_access(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> DownloadAccessDescriptor:
        validate_storage_key(key)
        return DownloadAccessDescriptor(
            mode="proxy",
            url=None,
            key=key,
            expires_in_seconds=expires_in,
        )

    def calculate_usage(self, prefix: str = "") -> StorageUsageStats:
        if not self.root_path.exists():
            return StorageUsageStats(provider=self.provider_name, object_count=0, total_bytes=0)

        events_dir = self.root_path / "events"
        if prefix:
            validated_prefix = validate_storage_key(prefix.rstrip("/"))
            if "/" in validated_prefix:
                scan_root = self._resolve_object_path(validated_prefix)
            else:
                scan_root = self.root_path / validated_prefix
        else:
            scan_root = events_dir

        if not scan_root.exists():
            return StorageUsageStats(provider=self.provider_name, object_count=0, total_bytes=0)

        count = 0
        total_bytes = 0
        for item in scan_root.rglob("*"):
            if item.is_symlink() or not item.is_file():
                continue
            if item.name.startswith(".tmp_"):
                continue
            resolved = item.resolve(strict=False)
            if not resolved.is_relative_to(self.root_path):
                continue
            count += 1
            total_bytes += item.stat().st_size

        return StorageUsageStats(
            provider=self.provider_name,
            object_count=count,
            total_bytes=total_bytes,
        )
