"""Event CRUD, authorization enforcement, provider locking, and safe deletion."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StorageError,
    ValidationAppError,
)
from app.models.deletion import StorageDeletionTask
from app.models.event import Event
from app.models.job import ProcessingJob
from app.models.photo import Photo
from app.models.user import User
from app.repositories.audit import record_audit_log
from app.schemas.events import EventCreateRequest, EventResponse, EventUpdateRequest
from app.services.qr.service import (
    build_public_event_url,
    decrypt_event_token,
    issue_event_access_token,
)
from app.services.storage.factory import StorageRegistry


def _generate_public_slug(name: str) -> str:
    prefix = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-")
    while "--" in prefix:
        prefix = prefix.replace("--", "-")
    prefix = (prefix[:36] or "event").strip("-")
    suffix = secrets.token_hex(6)
    return f"{prefix}-{suffix}"


async def get_owned_event(
    db: AsyncSession,
    event_id: uuid.UUID,
    user: User,
) -> Event:
    """Load event and verify ownership at the service layer."""
    stmt = select(Event).where(Event.id == event_id)
    event = (await db.execute(stmt)).scalar_one_or_none()
    if event is None:
        raise NotFoundError("Event not found", error_code="event_not_found")
    if event.organizer_id != user.id:
        raise AuthorizationError(
            "You do not have permission to access this event",
            error_code="event_forbidden",
        )
    return event


async def build_event_response(
    db: AsyncSession,
    event: Event,
    *,
    settings: Settings | None = None,
) -> EventResponse:
    """Enrich Event ORM instance with photo counts, byte usage, and public URL."""
    cfg = settings or get_settings()
    stats_stmt = select(
        func.count(Photo.id),
        func.coalesce(func.sum(Photo.file_size), 0),
    ).where(Photo.event_id == event.id, Photo.upload_status.in_(["uploaded", "verified"]))
    photo_count, storage_bytes = (await db.execute(stats_stmt)).one()

    queued_stmt = select(func.count(ProcessingJob.id)).where(
        ProcessingJob.event_id == event.id,
        ProcessingJob.status.in_(["PENDING", "QUEUED", "PROCESSING", "RETRYING"]),
    )
    queued_count = (await db.execute(queued_stmt)).scalar_one()

    public_url: str | None = None
    if event.status in {"active", "draft"}:
        from app.models.event import EventAccessToken

        tok_stmt = (
            select(EventAccessToken)
            .where(
                EventAccessToken.event_id == event.id,
                EventAccessToken.status == "active",
                EventAccessToken.revoked_at.is_(None),
            )
            .order_by(EventAccessToken.created_at.desc())
            .limit(1)
        )
        tok = (await db.execute(tok_stmt)).scalar_one_or_none()
        if tok is not None:
            try:
                raw_token = decrypt_event_token(tok.token_ciphertext, cfg)
                public_url, _, _ = build_public_event_url(raw_token, cfg)
            except Exception:
                public_url = None

    return EventResponse(
        id=event.id,
        organizer_id=event.organizer_id,
        name=event.name,
        description=event.description,
        event_date=event.event_date,
        location=event.location,
        public_slug=event.public_slug,
        public_url=public_url,
        status=event.status,
        storage_provider=event.storage_provider,
        storage_locked=event.storage_locked,
        photo_count=int(photo_count or 0),
        storage_bytes=int(storage_bytes or 0),
        queued_jobs_count=int(queued_count or 0),
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


async def create_event(
    db: AsyncSession,
    user: User,
    payload: EventCreateRequest,
    *,
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> EventResponse:
    """Create a new event, validate selected storage provider, and issue initial QR token."""
    cfg = settings or get_settings()
    health = registry.check_health(payload.storage_provider)
    if not health.configured or not health.healthy:
        raise ValidationAppError(
            f"Selected storage provider '{payload.storage_provider}' is unavailable: "
            f"{health.message}",
            error_code="storage_provider_unavailable",
            status_code=400,
            details={"missing_config": health.missing_config, "provider": payload.storage_provider},
        )

    event_date = payload.event_date
    if event_date.tzinfo is None:
        event_date = event_date.replace(tzinfo=UTC)

    event = Event(
        organizer_id=user.id,
        name=payload.name,
        description=payload.description,
        event_date=event_date,
        location=payload.location,
        public_slug=_generate_public_slug(payload.name),
        status=payload.status,
        storage_provider=payload.storage_provider,
        storage_locked=False,
    )
    db.add(event)
    await db.flush()

    await issue_event_access_token(db, event, settings=cfg, revoke_existing=False)
    await record_audit_log(
        db,
        actor_id=user.id,
        event_id=event.id,
        action="event_created",
        metadata={"storage_provider": event.storage_provider, "status": event.status},
    )
    await db.commit()
    await db.refresh(event)
    return await build_event_response(db, event, settings=cfg)


async def list_organizer_events(
    db: AsyncSession,
    user: User,
    *,
    limit: int = 20,
    offset: int = 0,
    settings: Settings | None = None,
) -> tuple[list[EventResponse], int]:
    """List paginated events owned by organizer."""
    total_stmt = select(func.count(Event.id)).where(Event.organizer_id == user.id)
    total = int((await db.execute(total_stmt)).scalar_one() or 0)

    stmt = (
        select(Event)
        .where(Event.organizer_id == user.id)
        .order_by(Event.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await db.execute(stmt)).scalars().all()
    items = [await build_event_response(db, row, settings=settings) for row in rows]
    return items, total


async def update_event(
    db: AsyncSession,
    event_id: uuid.UUID,
    user: User,
    payload: EventUpdateRequest,
    *,
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> EventResponse:
    """Update owned event while preventing silent storage provider switching after uploads."""
    event = await get_owned_event(db, event_id, user)
    if event.status in {"deleting", "delete_failed"}:
        raise ConflictError(
            "Cannot modify an event pending deletion cleanup",
            error_code="event_deleting",
        )

    if payload.storage_provider is not None and payload.storage_provider != event.storage_provider:
        photo_exists_stmt = select(func.count(Photo.id)).where(Photo.event_id == event.id)
        existing_photos = int((await db.execute(photo_exists_stmt)).scalar_one() or 0)
        if event.storage_locked or existing_photos > 0:
            raise ConflictError(
                "Storage provider is locked after photos have been uploaded to this event",
                error_code="storage_provider_locked",
            )
        health = registry.check_health(payload.storage_provider)
        if not health.configured or not health.healthy:
            raise ValidationAppError(
                f"Target storage provider '{payload.storage_provider}' is unavailable: "
                f"{health.message}",
                error_code="storage_provider_unavailable",
                status_code=400,
            )
        event.storage_provider = payload.storage_provider

    if payload.name is not None:
        event.name = payload.name
    if "description" in payload.model_fields_set:
        event.description = payload.description
    if payload.event_date is not None:
        dt = payload.event_date
        event.event_date = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    if "location" in payload.model_fields_set:
        event.location = payload.location
    if payload.status is not None:
        event.status = payload.status

    await record_audit_log(
        db,
        actor_id=user.id,
        event_id=event.id,
        action="event_updated",
        metadata={"status": event.status, "storage_provider": event.storage_provider},
    )
    await db.commit()
    await db.refresh(event)
    return await build_event_response(db, event, settings=settings)


async def delete_event_safely(
    db: AsyncSession,
    event_id: uuid.UUID,
    user: User,
    *,
    registry: StorageRegistry,
) -> dict[str, int | str]:
    """Delete an event safely: persist deletion tasks, clean storage, then delete DB row."""
    event = await get_owned_event(db, event_id, user)
    event.status = "deleting"

    photos_stmt = select(Photo).where(Photo.event_id == event.id)
    photos = (await db.execute(photos_stmt)).scalars().all()

    existing_tasks_stmt = select(StorageDeletionTask).where(
        StorageDeletionTask.event_id == event.id,
        StorageDeletionTask.status != "completed",
    )
    existing_tasks = (await db.execute(existing_tasks_stmt)).scalars().all()
    existing_keys = {(t.storage_provider, t.storage_key): t for t in existing_tasks}

    tasks_to_run: list[StorageDeletionTask] = list(existing_tasks)
    for photo in photos:
        keys = [photo.storage_key]
        if photo.thumbnail_storage_key:
            keys.append(photo.thumbnail_storage_key)
        for key in keys:
            pair = (photo.storage_provider, key)
            if pair not in existing_keys:
                task = StorageDeletionTask(
                    event_id=event.id,
                    photo_id=photo.id,
                    storage_provider=photo.storage_provider,
                    storage_key=key,
                    status="pending",
                    attempts=0,
                )
                db.add(task)
                tasks_to_run.append(task)
                existing_keys[pair] = task

    await db.commit()

    failed_count = 0
    deleted_count = 0
    for task in tasks_to_run:
        task.attempts += 1
        try:
            backend = registry.get_backend(task.storage_provider)
            backend.delete(task.storage_key)
            task.status = "completed"
            task.last_error = None
            deleted_count += 1
        except Exception as exc:
            task.status = "failed"
            task.last_error = f"{exc.__class__.__name__}: {exc}"
            failed_count += 1

    if failed_count > 0:
        event.status = "delete_failed"
        await record_audit_log(
            db,
            actor_id=user.id,
            event_id=event.id,
            action="event_delete_partial_failure",
            metadata={"deleted_objects": deleted_count, "failed_objects": failed_count},
        )
        await db.commit()
        raise StorageError(
            "Storage cleanup failed for one or more objects; deletion paused for safe retry",
            error_code="event_delete_storage_failed",
            status_code=503,
            details={"failed_objects": failed_count, "deleted_objects": deleted_count},
        )

    await record_audit_log(
        db,
        actor_id=user.id,
        event_id=None,
        action="event_deleted",
        metadata={"deleted_event_id": str(event.id), "deleted_objects": deleted_count},
    )
    await db.delete(event)
    await db.commit()
    return {"deleted_objects": deleted_count, "status": "deleted"}
