"""Photo upload, retrieval, deduplication, presigned completion, and deletion service."""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AppError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StorageError,
    ValidationAppError,
)
from app.core.logging import get_logger, log_event
from app.models.deletion import StorageDeletionTask
from app.models.event import Event
from app.models.job import ProcessingJob, build_job_idempotency_key
from app.models.photo import Photo, UploadBatch, UploadBatchItem
from app.models.user import User
from app.repositories.audit import record_audit_log
from app.schemas.photos import (
    BatchUploadItemResponse,
    BatchUploadResponse,
    CompletePresignedUploadRequest,
    PhotoResponse,
    PresignUploadRequest,
    PresignUploadResponse,
    UploadBatchSummaryResponse,
)
from app.services.events.service import get_owned_event
from app.services.jobs.pipeline import enqueue_photo_processing
from app.services.photos.validator import (
    ALLOWED_CONTENT_TYPES,
    ALLOWED_EXTENSIONS,
    sanitize_original_filename,
    validate_and_prepare_image,
)
from app.services.storage.base import StorageBackend
from app.services.storage.factory import StorageRegistry
from app.services.storage.keys import (
    build_original_key,
    build_thumbnail_key,
    extract_event_id_from_key,
)

logger = get_logger(__name__)


@dataclass(slots=True)
class IncomingPhotoInput:
    filename: str | None
    content_type: str | None
    data: bytes


def build_photo_response(photo: Photo) -> PhotoResponse:
    return PhotoResponse(
        id=photo.id,
        event_id=photo.event_id,
        upload_batch_id=photo.upload_batch_id,
        storage_provider=photo.storage_provider,
        storage_key=photo.storage_key,
        thumbnail_storage_key=photo.thumbnail_storage_key,
        original_filename=photo.original_filename,
        file_hash=photo.file_hash,
        mime_type=photo.mime_type,
        file_size=photo.file_size,
        width=photo.width,
        height=photo.height,
        upload_status=photo.upload_status,
        processing_status=photo.processing_status,
        faces_count=photo.faces_count,
        processed_at=photo.processed_at,
        capture_timestamp=photo.capture_timestamp,
        created_at=photo.created_at,
        download_url=f"/api/photos/{photo.id}?variant=original",
        thumbnail_url=f"/api/photos/{photo.id}?variant=thumbnail"
        if photo.thumbnail_storage_key
        else None,
    )


async def _cleanup_orphan_objects(
    db: AsyncSession,
    backend: StorageBackend,
    *,
    event_id: uuid.UUID,
    photo_id: uuid.UUID,
    keys: list[str],
) -> None:
    """Attempt immediate rollback cleanup of newly uploaded objects; record failures for retry."""
    for key in keys:
        try:
            backend.delete(key)
        except Exception as exc:
            log_event(
                logger,
                logging.ERROR,
                "Orphan storage cleanup failed; queueing deletion task",
                event_id=str(event_id),
                photo_id=str(photo_id),
                storage_provider=backend.provider_name,
                storage_key=key,
                error=exc.__class__.__name__,
            )
            try:
                task = StorageDeletionTask(
                    event_id=event_id,
                    photo_id=photo_id,
                    storage_provider=backend.provider_name,
                    storage_key=key,
                    status="failed",
                    attempts=1,
                    last_error=f"{exc.__class__.__name__}: {exc}",
                )
                db.add(task)
                await db.commit()
            except Exception:
                await db.rollback()


async def _check_duplicate_hash(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    file_hash: str,
) -> Photo | None:
    stmt = select(Photo).where(
        Photo.event_id == event_id,
        Photo.file_hash == file_hash,
        Photo.upload_status.in_(["uploaded", "verified"]),
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _process_single_photo_bytes(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    batch_id: uuid.UUID | None,
    raw_bytes: bytes,
    filename: str | None,
    content_type: str | None,
    backend: StorageBackend,
    settings: Settings,
) -> BatchUploadItemResponse:
    safe_display_name = (filename or "unnamed")[:255]
    try:
        validated = validate_and_prepare_image(
            raw_bytes,
            filename=filename,
            content_type=content_type,
            settings=settings,
        )
        safe_display_name = validated.sanitized_filename
    except ValidationAppError as exc:
        if batch_id is not None:
            item = UploadBatchItem(
                batch_id=batch_id,
                event_id=event_id,
                original_filename=safe_display_name or "unnamed",
                file_hash=hashlib.sha256(raw_bytes).hexdigest() if raw_bytes else None,
                file_size=len(raw_bytes),
                status="failed",
                error_code=exc.error_code,
                error_message=exc.message,
            )
            db.add(item)
            await db.commit()
            item_id = item.id
        else:
            item_id = None
        return BatchUploadItemResponse(
            id=item_id,
            original_filename=safe_display_name or "unnamed",
            status="failed",
            file_size=len(raw_bytes),
            error_code=exc.error_code,
            error_message=exc.message,
        )

    existing = await _check_duplicate_hash(db, event_id=event_id, file_hash=validated.file_hash)
    if existing is not None:
        if batch_id is not None:
            item = UploadBatchItem(
                batch_id=batch_id,
                event_id=event_id,
                photo_id=existing.id,
                original_filename=validated.sanitized_filename,
                file_hash=validated.file_hash,
                file_size=validated.file_size,
                status="duplicate",
                error_code="duplicate_photo",
                error_message="Exact photo hash already exists in this event",
            )
            db.add(item)
            await db.commit()
            item_id = item.id
        else:
            item_id = None
        return BatchUploadItemResponse(
            id=item_id,
            original_filename=validated.sanitized_filename,
            status="duplicate",
            file_hash=validated.file_hash,
            file_size=validated.file_size,
            photo_id=existing.id,
            error_code="duplicate_photo",
            error_message="Exact photo hash already exists in this event",
        )

    photo_id = uuid.uuid4()
    original_key = build_original_key(event_id, photo_id, validated.storage_ext)
    thumb_key = build_thumbnail_key(event_id, photo_id)
    written_keys: list[str] = []

    try:
        # 4. Store original object
        backend.save(
            original_key,
            raw_bytes,
            content_type=validated.mime_type,
            metadata={
                "event_id": str(event_id),
                "photo_id": str(photo_id),
                "sha256": validated.file_hash,
            },
        )
        written_keys.append(original_key)

        # 5. Verify stored original object exists and matches byte length
        if not backend.exists(original_key):
            raise StorageError(
                "Uploaded object failed post-write existence verification",
                error_code="storage_verification_failed",
            )
        meta = backend.get_metadata(original_key)
        if meta.size_bytes != validated.file_size:
            raise StorageError(
                "Uploaded object size mismatch during verification",
                error_code="storage_verification_failed",
            )

        # 6-8. Store and verify thumbnail
        backend.save(
            thumb_key,
            validated.oriented_thumbnail_bytes,
            content_type="image/webp",
            metadata={"event_id": str(event_id), "photo_id": str(photo_id), "variant": "thumbnail"},
        )
        written_keys.append(thumb_key)
        if not backend.exists(thumb_key):
            raise StorageError(
                "Thumbnail failed post-write verification",
                error_code="thumbnail_verification_failed",
            )

        # 9. Commit DB records inside transaction
        photo = Photo(
            id=photo_id,
            event_id=event_id,
            upload_batch_id=batch_id,
            storage_provider=backend.provider_name,
            storage_key=original_key,
            original_filename=validated.sanitized_filename,
            file_hash=validated.file_hash,
            mime_type=validated.mime_type,
            file_size=validated.file_size,
            width=validated.width,
            height=validated.height,
            thumbnail_storage_key=thumb_key,
            upload_status="verified",
            processing_status="QUEUED",
            capture_timestamp=validated.capture_timestamp,
        )
        db.add(photo)
        await db.flush()

        job = ProcessingJob(
            photo_id=photo.id,
            event_id=event_id,
            job_type="face_index",
            idempotency_key=build_job_idempotency_key("face_index", photo.id),
            status="QUEUED",
            attempts=0,
            max_attempts=settings.processing_job_max_attempts,
        )
        db.add(job)

        await db.execute(
            update(Event).where(Event.id == event_id).values(storage_locked=True)
        )

        batch_item_id: uuid.UUID | None = None
        if batch_id is not None:
            batch_item = UploadBatchItem(
                batch_id=batch_id,
                event_id=event_id,
                photo_id=photo.id,
                original_filename=validated.sanitized_filename,
                file_hash=validated.file_hash,
                file_size=validated.file_size,
                status="uploaded",
            )
            db.add(batch_item)
            await db.flush()
            batch_item_id = batch_item.id

        await db.commit()
        await db.refresh(photo)
        if settings.celery_auto_enqueue_on_upload:
            enqueue_photo_processing(photo.id, settings=settings)
        log_event(
            logger,
            logging.INFO,
            "Photo uploaded and queued for Phase 2",
            event_id=str(event_id),
            photo_id=str(photo.id),
            storage_provider=backend.provider_name,
            upload_status=photo.upload_status,
        )
        return BatchUploadItemResponse(
            id=batch_item_id,
            original_filename=validated.sanitized_filename,
            status="uploaded",
            file_hash=validated.file_hash,
            file_size=validated.file_size,
            photo_id=photo.id,
            photo=build_photo_response(photo),
        )
    except IntegrityError:
        await db.rollback()
        await _cleanup_orphan_objects(
            db, backend, event_id=event_id, photo_id=photo_id, keys=written_keys
        )
        existing_race = await _check_duplicate_hash(
            db, event_id=event_id, file_hash=validated.file_hash
        )
        if batch_id is not None:
            item = UploadBatchItem(
                batch_id=batch_id,
                event_id=event_id,
                photo_id=existing_race.id if existing_race else None,
                original_filename=validated.sanitized_filename,
                file_hash=validated.file_hash,
                file_size=validated.file_size,
                status="duplicate",
                error_code="duplicate_photo",
                error_message="Exact photo hash already exists in this event",
            )
            db.add(item)
            await db.commit()
            item_id = item.id
        else:
            item_id = None
        return BatchUploadItemResponse(
            id=item_id,
            original_filename=validated.sanitized_filename,
            status="duplicate",
            file_hash=validated.file_hash,
            file_size=validated.file_size,
            photo_id=existing_race.id if existing_race else None,
            error_code="duplicate_photo",
            error_message="Exact photo hash already exists in this event",
        )
    except (StorageError, AppError) as exc:
        await db.rollback()
        await _cleanup_orphan_objects(
            db, backend, event_id=event_id, photo_id=photo_id, keys=written_keys
        )
        if batch_id is not None:
            try:
                item = UploadBatchItem(
                    batch_id=batch_id,
                    event_id=event_id,
                    original_filename=validated.sanitized_filename,
                    file_hash=validated.file_hash,
                    file_size=validated.file_size,
                    status="failed",
                    error_code=exc.error_code,
                    error_message=exc.message,
                )
                db.add(item)
                await db.commit()
                item_id = item.id
            except SQLAlchemyError:
                await db.rollback()
                item_id = None
        else:
            item_id = None
        return BatchUploadItemResponse(
            id=item_id,
            original_filename=validated.sanitized_filename,
            status="failed",
            file_hash=validated.file_hash,
            file_size=validated.file_size,
            error_code=exc.error_code,
            error_message=exc.message,
        )
    except SQLAlchemyError as exc:
        await db.rollback()
        await _cleanup_orphan_objects(
            db, backend, event_id=event_id, photo_id=photo_id, keys=written_keys
        )
        log_event(
            logger,
            logging.ERROR,
            "Database failure during photo upload; rolled back and cleaned storage",
            event_id=str(event_id),
            error=exc.__class__.__name__,
        )
        return BatchUploadItemResponse(
            id=None,
            original_filename=validated.sanitized_filename,
            status="failed",
            file_hash=validated.file_hash,
            file_size=validated.file_size,
            error_code="database_error",
            error_message="Database error occurred while persisting photo record",
        )


async def upload_photos_batch(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    user: User,
    files: list[UploadFile],
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> BatchUploadResponse:
    """Validate and process a bulk photo upload for an owned event."""
    cfg = settings or get_settings()
    event = await get_owned_event(db, event_id, user)
    if event.status in {"deleting", "delete_failed"}:
        raise ConflictError(
            "Cannot upload photos to an event being deleted",
            error_code="event_deleting",
        )

    if not files:
        raise ValidationAppError("At least one image file is required", error_code="no_files")
    if len(files) > cfg.max_upload_batch_files:
        raise ValidationAppError(
            f"Batch exceeds maximum file count of {cfg.max_upload_batch_files}",
            error_code="batch_too_many_files",
        )

    backend = registry.get_backend(event.storage_provider)
    health = backend.health_check()
    if not health.configured or not health.healthy:
        raise StorageError(
            f"Event storage provider '{event.storage_provider}' is unavailable: {health.message}",
            error_code="storage_provider_unavailable",
            status_code=503,
        )

    incoming: list[IncomingPhotoInput] = []
    total_batch_bytes = 0
    for upload in files:
        try:
            data = await upload.read()
        except Exception as exc:
            raise ValidationAppError(
                "Upload stream interrupted before completion",
                error_code="interrupted_upload",
                status_code=400,
            ) from exc
        total_batch_bytes += len(data)
        if total_batch_bytes > cfg.max_upload_batch_bytes:
            raise ValidationAppError(
                f"Batch exceeds total size limit of {cfg.max_upload_batch_bytes} bytes",
                error_code="batch_too_large",
                status_code=413,
            )
        incoming.append(
            IncomingPhotoInput(
                filename=upload.filename,
                content_type=upload.content_type,
                data=data,
            )
        )

    owned_event_id = event.id
    storage_provider = event.storage_provider
    user_id = user.id

    batch = UploadBatch(
        event_id=owned_event_id,
        organizer_id=user_id,
        storage_provider=storage_provider,
        total_files=len(incoming),
        total_bytes=total_batch_bytes,
        status="in_progress",
    )
    db.add(batch)
    await db.commit()
    batch_id = batch.id
    total_files = len(incoming)

    results: list[BatchUploadItemResponse] = []
    completed = 0
    duplicates = 0
    failed = 0

    for item_input in incoming:
        res = await _process_single_photo_bytes(
            db,
            event_id=owned_event_id,
            batch_id=batch_id,
            raw_bytes=item_input.data,
            filename=item_input.filename,
            content_type=item_input.content_type,
            backend=backend,
            settings=cfg,
        )
        results.append(res)
        if res.status == "uploaded":
            completed += 1
        elif res.status == "duplicate":
            duplicates += 1
        else:
            failed += 1

    if failed == 0:
        batch_status = "completed"
    elif completed > 0 or duplicates > 0:
        batch_status = "partial_failure"
    else:
        batch_status = "failed"

    await db.execute(
        update(UploadBatch)
        .where(UploadBatch.id == batch_id)
        .values(
            completed_files=completed,
            duplicate_files=duplicates,
            failed_files=failed,
            status=batch_status,
        )
    )

    await record_audit_log(
        db,
        actor_id=user_id,
        event_id=owned_event_id,
        action="photo_batch_uploaded",
        metadata={
            "batch_id": str(batch_id),
            "storage_provider": storage_provider,
            "total_files": total_files,
            "completed_files": completed,
            "duplicate_files": duplicates,
            "failed_files": failed,
        },
    )
    await db.commit()

    return BatchUploadResponse(
        batch_id=batch_id,
        event_id=owned_event_id,
        storage_provider=storage_provider,
        status=batch_status,
        total_files=total_files,
        completed_files=completed,
        duplicate_files=duplicates,
        failed_files=failed,
        total_bytes=total_batch_bytes,
        items=results,
    )


async def presign_cloud_photo_upload(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    user: User,
    payload: PresignUploadRequest,
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> PresignUploadResponse:
    """Issue a restricted single-object presigned PUT URL for cloud-backed events."""
    cfg = settings or get_settings()
    event = await get_owned_event(db, event_id, user)
    if event.storage_provider != "s3":
        raise ValidationAppError(
            "Presigned direct upload is only supported for S3/R2 cloud storage events",
            error_code="presign_unsupported_for_local",
            status_code=400,
        )

    safe_name = sanitize_original_filename(payload.filename)
    import os

    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationAppError("Unsupported file extension", error_code="unsupported_extension")

    cleaned_ct = payload.content_type.split(";")[0].strip().lower()
    if cleaned_ct not in ALLOWED_CONTENT_TYPES:
        raise ValidationAppError("Unsupported Content-Type", error_code="invalid_mime_type")

    if payload.file_size > cfg.max_upload_file_bytes:
        raise ValidationAppError(
            f"File exceeds maximum size of {cfg.max_upload_file_bytes} bytes",
            error_code="file_too_large",
            status_code=413,
        )

    normalized_hash = payload.file_hash.lower()
    existing = await _check_duplicate_hash(db, event_id=event.id, file_hash=normalized_hash)
    if existing is not None:
        raise ConflictError(
            "Exact photo hash already exists in this event",
            error_code="duplicate_photo",
            details={"photo_id": str(existing.id)},
        )

    backend = registry.get_backend("s3")
    health = backend.health_check()
    if not health.configured or not health.healthy:
        raise StorageError(
            f"Cloud storage unavailable: {health.message}",
            error_code="storage_provider_unavailable",
        )

    photo_id = uuid.uuid4()
    storage_key = build_original_key(event.id, photo_id, ext.lstrip("."))
    target = backend.generate_upload_url(
        storage_key,
        content_type=cleaned_ct,
        content_length=payload.file_size,
    )
    if target is None:
        raise StorageError("Presigned upload URL unsupported", error_code="presign_failed")

    return PresignUploadResponse(
        photo_id=photo_id,
        storage_key=target.key,
        upload_url=target.url,
        method=target.method,
        headers=target.headers,
        expires_in_seconds=target.expires_in_seconds,
    )


async def complete_cloud_photo_upload(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    user: User,
    payload: CompletePresignedUploadRequest,
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> PhotoResponse:
    """Verify presigned S3 upload object, validate content/hash, create thumbnail & DB row."""
    cfg = settings or get_settings()
    event = await get_owned_event(db, event_id, user)
    if event.storage_provider != "s3":
        raise ValidationAppError(
            "Event does not use cloud S3 storage",
            error_code="invalid_provider",
        )

    key_event_id = extract_event_id_from_key(payload.storage_key)
    if key_event_id != event.id:
        raise AuthorizationError(
            "Storage key does not belong to this event",
            error_code="cross_event_key",
        )

    backend = registry.get_backend("s3")
    if not backend.exists(payload.storage_key):
        raise StorageError(
            "Uploaded cloud object was not found for verification",
            error_code="cloud_upload_verification_failed",
            status_code=400,
        )

    raw_bytes = backend.get(payload.storage_key)
    validated = validate_and_prepare_image(
        raw_bytes,
        filename=payload.original_filename,
        content_type=None,
        settings=cfg,
    )
    if validated.file_hash != payload.file_hash.lower():
        await _cleanup_orphan_objects(
            db, backend, event_id=event.id, photo_id=payload.photo_id, keys=[payload.storage_key]
        )
        raise ValidationAppError(
            "Uploaded object SHA-256 mismatch during cloud verification",
            error_code="cloud_hash_mismatch",
            status_code=400,
        )

    existing = await _check_duplicate_hash(db, event_id=event.id, file_hash=validated.file_hash)
    if existing is not None:
        await _cleanup_orphan_objects(
            db, backend, event_id=event.id, photo_id=payload.photo_id, keys=[payload.storage_key]
        )
        raise ConflictError(
            "Duplicate photo already exists in this event",
            error_code="duplicate_photo",
        )

    thumb_key = build_thumbnail_key(event.id, payload.photo_id)
    backend.save(
        thumb_key,
        validated.oriented_thumbnail_bytes,
        content_type="image/webp",
        metadata={
            "event_id": str(event.id),
            "photo_id": str(payload.photo_id),
            "variant": "thumbnail",
        },
    )
    if not backend.exists(thumb_key):
        raise StorageError(
            "Thumbnail verification failed",
            error_code="thumbnail_verification_failed",
        )

    try:
        photo = Photo(
            id=payload.photo_id,
            event_id=event.id,
            upload_batch_id=payload.batch_id,
            storage_provider="s3",
            storage_key=payload.storage_key,
            original_filename=validated.sanitized_filename,
            file_hash=validated.file_hash,
            mime_type=validated.mime_type,
            file_size=validated.file_size,
            width=validated.width,
            height=validated.height,
            thumbnail_storage_key=thumb_key,
            upload_status="verified",
            processing_status="QUEUED",
            capture_timestamp=validated.capture_timestamp,
        )
        db.add(photo)
        await db.flush()
        db.add(
            ProcessingJob(
                photo_id=photo.id,
                event_id=event.id,
                job_type="face_index",
                idempotency_key=build_job_idempotency_key("face_index", photo.id),
                status="QUEUED",
                attempts=0,
                max_attempts=cfg.processing_job_max_attempts,
            )
        )
        event.storage_locked = True
        await record_audit_log(
            db,
            actor_id=user.id,
            event_id=event.id,
            action="cloud_photo_verified",
            metadata={"photo_id": str(photo.id), "storage_provider": "s3"},
        )
        await db.commit()
        await db.refresh(photo)
        if cfg.celery_auto_enqueue_on_upload:
            enqueue_photo_processing(photo.id, settings=cfg)
        return build_photo_response(photo)
    except Exception:
        await db.rollback()
        await _cleanup_orphan_objects(
            db,
            backend,
            event_id=event.id,
            photo_id=payload.photo_id,
            keys=[payload.storage_key, thumb_key],
        )
        raise


async def list_event_photos(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    user: User,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PhotoResponse], int]:
    """List paginated photos for an owned event."""
    await get_owned_event(db, event_id, user)
    total_stmt = select(func.count(Photo.id)).where(
        Photo.event_id == event_id,
        Photo.upload_status.in_(["uploaded", "verified"]),
    )
    total = int((await db.execute(total_stmt)).scalar_one() or 0)

    stmt = (
        select(Photo)
        .where(Photo.event_id == event_id, Photo.upload_status.in_(["uploaded", "verified"]))
        .order_by(Photo.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [build_photo_response(row) for row in rows], total


async def get_owned_photo(
    db: AsyncSession,
    *,
    photo_id: uuid.UUID,
    user: User,
) -> Photo:
    stmt = (
        select(Photo)
        .options(selectinload(Photo.event))
        .where(Photo.id == photo_id)
    )
    photo = (await db.execute(stmt)).scalar_one_or_none()
    if photo is None:
        raise NotFoundError("Photo not found", error_code="photo_not_found")
    if photo.event is None or photo.event.organizer_id != user.id:
        raise AuthorizationError(
            "You do not have permission to access this photo",
            error_code="photo_forbidden",
        )
    return photo


async def fetch_photo_bytes(
    db: AsyncSession,
    *,
    photo_id: uuid.UUID,
    user: User,
    variant: str,
    registry: StorageRegistry,
) -> tuple[bytes, str, str]:
    """Retrieve original or thumbnail bytes from the photo's recorded storage provider."""
    photo = await get_owned_photo(db, photo_id=photo_id, user=user)
    backend = registry.get_backend(photo.storage_provider)

    if variant == "thumbnail":
        if not photo.thumbnail_storage_key:
            raise NotFoundError("Thumbnail not available", error_code="thumbnail_not_found")
        key_event_id = extract_event_id_from_key(photo.thumbnail_storage_key)
        if key_event_id != photo.event_id:
            raise AuthorizationError("Cross-event key access blocked", error_code="cross_event_key")
        return backend.get(photo.thumbnail_storage_key), "image/webp", f"thumb_{photo.id}.webp"

    key_event_id = extract_event_id_from_key(photo.storage_key)
    if key_event_id != photo.event_id:
        raise AuthorizationError("Cross-event key access blocked", error_code="cross_event_key")
    return backend.get(photo.storage_key), photo.mime_type, photo.original_filename


async def delete_photo_safely(
    db: AsyncSession,
    *,
    photo_id: uuid.UUID,
    user: User,
    registry: StorageRegistry,
) -> dict[str, Any]:
    photo = await get_owned_photo(db, photo_id=photo_id, user=user)
    backend = registry.get_backend(photo.storage_provider)

    keys = [photo.storage_key]
    if photo.thumbnail_storage_key:
        keys.append(photo.thumbnail_storage_key)

    tasks: list[StorageDeletionTask] = []
    for key in keys:
        t = StorageDeletionTask(
            event_id=photo.event_id,
            photo_id=photo.id,
            storage_provider=photo.storage_provider,
            storage_key=key,
            status="pending",
            attempts=0,
        )
        db.add(t)
        tasks.append(t)
    photo.upload_status = "deleting"
    await db.commit()

    failed = 0
    for t in tasks:
        t.attempts += 1
        try:
            backend.delete(t.storage_key)
            t.status = "completed"
            t.last_error = None
        except Exception as exc:
            t.status = "failed"
            t.last_error = f"{exc.__class__.__name__}: {exc}"
            failed += 1

    if failed > 0:
        photo.upload_status = "delete_failed"
        await db.commit()
        raise StorageError(
            "Photo storage deletion failed; record retained for retry",
            error_code="photo_delete_storage_failed",
        )

    await record_audit_log(
        db,
        actor_id=user.id,
        event_id=photo.event_id,
        action="photo_deleted",
        metadata={"deleted_photo_id": str(photo.id), "storage_provider": photo.storage_provider},
    )
    await db.delete(photo)
    await db.commit()
    return {"status": "deleted", "photo_id": str(photo_id)}


async def list_upload_batches(
    db: AsyncSession,
    *,
    user: User,
    event_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[UploadBatchSummaryResponse], int]:
    """List upload batch history for the organizer (optionally scoped to one event)."""
    filters = [UploadBatch.organizer_id == user.id]
    if event_id is not None:
        await get_owned_event(db, event_id, user)
        filters.append(UploadBatch.event_id == event_id)

    total = int(
        (await db.execute(select(func.count(UploadBatch.id)).where(*filters))).scalar_one() or 0
    )
    stmt = (
        select(UploadBatch)
        .options(selectinload(UploadBatch.event), selectinload(UploadBatch.items))
        .where(*filters)
        .order_by(UploadBatch.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    batches = (await db.execute(stmt)).scalars().all()
    summaries: list[UploadBatchSummaryResponse] = []
    for b in batches:
        items = [
            BatchUploadItemResponse(
                id=i.id,
                original_filename=i.original_filename,
                status=i.status,  # type: ignore[arg-type]
                file_hash=i.file_hash,
                file_size=i.file_size,
                photo_id=i.photo_id,
                error_code=i.error_code,
                error_message=i.error_message,
            )
            for i in b.items
        ]
        summaries.append(
            UploadBatchSummaryResponse(
                id=b.id,
                event_id=b.event_id,
                event_name=b.event.name if b.event else None,
                storage_provider=b.storage_provider,
                status=b.status,
                total_files=b.total_files,
                completed_files=b.completed_files,
                duplicate_files=b.duplicate_files,
                failed_files=b.failed_files,
                total_bytes=b.total_bytes,
                created_at=b.created_at,
                updated_at=b.updated_at,
                items=items,
            )
        )
    return summaries, total
