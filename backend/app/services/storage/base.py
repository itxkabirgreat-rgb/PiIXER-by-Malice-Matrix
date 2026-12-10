"""Common storage abstraction interface and DTOs."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class StoredObjectMetadata:
    key: str
    size_bytes: int
    content_type: str
    etag: str | None = None
    last_modified: datetime | None = None
    custom_metadata: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class StorageHealthStatus:
    provider: str
    configured: bool
    available: bool
    healthy: bool
    message: str
    missing_config: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PresignedUploadTarget:
    url: str
    method: str
    headers: dict[str, str]
    key: str
    expires_in_seconds: int


@dataclass(slots=True)
class DownloadAccessDescriptor:
    mode: str  # "proxy" or "presigned"
    url: str | None
    key: str
    expires_in_seconds: int | None = None


@dataclass(slots=True)
class StorageUsageStats:
    provider: str
    object_count: int
    total_bytes: int


class StorageBackend(ABC):
    """Abstract interface implemented by LocalStorageBackend and S3CompatibleStorageBackend."""

    provider_name: str

    @abstractmethod
    def health_check(self) -> StorageHealthStatus:
        """Verify storage backend availability and permissions."""

    @abstractmethod
    def save(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> StoredObjectMetadata:
        """Persist bytes safely under validated object key."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Retrieve raw object bytes for validated key."""

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete object for validated key. Returns True if removed, False if absent."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return True iff object exists at validated key."""

    @abstractmethod
    def get_metadata(self, key: str) -> StoredObjectMetadata:
        """Retrieve object size, content type, and metadata."""

    @abstractmethod
    def generate_upload_url(
        self,
        key: str,
        *,
        content_type: str,
        content_length: int,
        expires_in: int | None = None,
    ) -> PresignedUploadTarget | None:
        """Generate a short-lived single-object presigned PUT upload target if supported."""

    @abstractmethod
    def generate_download_url(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> str | None:
        """Generate a short-lived presigned GET download URL if supported."""

    @abstractmethod
    def generate_download_access(
        self,
        key: str,
        *,
        expires_in: int | None = None,
        filename: str | None = None,
    ) -> DownloadAccessDescriptor:
        """Return descriptor explaining how caller retrieves this object safely."""

    @abstractmethod
    def calculate_usage(self, prefix: str = "") -> StorageUsageStats:
        """Count stored objects and total bytes under optional prefix."""
