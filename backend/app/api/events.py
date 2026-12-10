"""Organizer Event CRUD endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_storage_registry
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.logging import event_id_ctx
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.events import (
    EventCreateRequest,
    EventListResponse,
    EventResponse,
    EventUpdateRequest,
)
from app.services.events.service import (
    build_event_response,
    create_event,
    delete_event_safely,
    get_owned_event,
    list_organizer_events,
    update_event,
)
from app.services.storage.factory import StorageRegistry

router = APIRouter(prefix="/api/events", tags=["events"])


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
async def create_event_endpoint(
    payload: EventCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> EventResponse:
    return await create_event(db, user, payload, registry=registry, settings=settings)


@router.get("", response_model=EventListResponse)
async def list_events_endpoint(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EventListResponse:
    items, total = await list_organizer_events(
        db,
        user,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    return EventListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/{event_id}", response_model=EventResponse)
async def get_event_endpoint(
    event_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EventResponse:
    event_id_ctx.set(str(event_id))
    event = await get_owned_event(db, event_id, user)
    return await build_event_response(db, event, settings=settings)


@router.patch("/{event_id}", response_model=EventResponse)
async def update_event_endpoint(
    event_id: uuid.UUID,
    payload: EventUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> EventResponse:
    event_id_ctx.set(str(event_id))
    return await update_event(db, event_id, user, payload, registry=registry, settings=settings)


@router.delete("/{event_id}", response_model=MessageResponse)
async def delete_event_endpoint(
    event_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
) -> MessageResponse:
    event_id_ctx.set(str(event_id))
    result = await delete_event_safely(db, event_id, user, registry=registry)
    return MessageResponse(
        message=f"Event deleted cleanly ({result['deleted_objects']} storage objects removed)"
    )
