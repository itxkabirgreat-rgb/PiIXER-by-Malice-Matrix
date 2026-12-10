"""Public attendee event resolution endpoint (Phase 1 stub for QR validation)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.photo import Photo
from app.schemas.events import EventPublicResponse
from app.services.qr.service import resolve_public_event_by_token

router = APIRouter(prefix="/api/public", tags=["public"])


@router.get("/events/{token}", response_model=EventPublicResponse)
async def resolve_public_event(
    token: str,
    db: AsyncSession = Depends(get_db),
) -> EventPublicResponse:
    event = await resolve_public_event_by_token(db, token)
    photo_count = int(
        (
            await db.execute(
                select(func.count(Photo.id)).where(
                    Photo.event_id == event.id,
                    Photo.upload_status.in_(["uploaded", "verified"]),
                )
            )
        ).scalar_one()
        or 0
    )
    return EventPublicResponse(
        name=event.name,
        description=event.description,
        event_date=event.event_date,
        location=event.location,
        status=event.status,
        photo_count=photo_count,
        phase2_ready=False,
    )
