"""Storage key generation and path traversal validation helpers."""

from __future__ import annotations

import re
import uuid

from app.core.exceptions import StorageError

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_storage_key(key: str) -> str:
    """Validate an object storage key to prevent path traversal and unsafe characters."""
    if not key or not isinstance(key, str):
        raise StorageError(
            "Storage key must be a non-empty string",
            error_code="invalid_key",
            status_code=400,
        )
    if "\x00" in key or "\\" in key:
        raise StorageError(
            "Storage key contains illegal characters",
            error_code="invalid_key",
            status_code=400,
        )
    if key.startswith("/") or (len(key) >= 2 and key[1] == ":"):
        raise StorageError(
            "Absolute storage keys are forbidden",
            error_code="invalid_key",
            status_code=400,
        )

    segments = key.split("/")
    for seg in segments:
        if not seg or seg in {".", ".."} or not _SEGMENT_RE.match(seg):
            raise StorageError(
                "Storage key contains invalid path segment",
                error_code="invalid_key",
                status_code=400,
            )

    if segments[0] == ".meta":
        raise StorageError("Reserved storage prefix", error_code="invalid_key", status_code=400)

    return key


def build_original_key(event_id: uuid.UUID, photo_id: uuid.UUID, extension: str) -> str:
    """Construct canonical object key for an original photograph."""
    clean_ext = extension.lower().lstrip(".")
    if clean_ext not in {"jpg", "jpeg", "png", "webp"}:
        raise StorageError("Unsupported image extension", error_code="invalid_key", status_code=400)
    key = f"events/{event_id}/originals/{photo_id}.{clean_ext}"
    return validate_storage_key(key)


def build_thumbnail_key(event_id: uuid.UUID, photo_id: uuid.UUID) -> str:
    """Construct canonical object key for a photograph thumbnail."""
    key = f"events/{event_id}/thumbnails/{photo_id}.webp"
    return validate_storage_key(key)


def extract_event_id_from_key(key: str) -> uuid.UUID | None:
    """Extract owning event UUID from canonical events/<event_id>/... key if present."""
    validated = validate_storage_key(key)
    parts = validated.split("/")
    if len(parts) >= 3 and parts[0] == "events":
        try:
            return uuid.UUID(parts[1])
        except ValueError:
            return None
    return None
