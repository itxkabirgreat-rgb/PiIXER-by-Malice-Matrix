"""Dynamic QR metadata, PNG/SVG download, and token rotation endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.logging import event_id_ctx
from app.models.user import User
from app.schemas.qr import QRMetadataResponse, QRRegenerateRequest
from app.services.events.service import get_owned_event
from app.services.qr.service import (
    get_active_event_token_info,
    render_qr_png,
    render_qr_svg,
    rotate_event_qr_token,
)

router = APIRouter(prefix="/api/events", tags=["qr"])


@router.get("/{event_id}/qr", response_model=QRMetadataResponse)
async def get_event_qr_endpoint(
    event_id: uuid.UUID,
    format: Literal["json", "png", "svg"] = Query(default="json"),
    download: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response | QRMetadataResponse:
    event_id_ctx.set(str(event_id))
    event = await get_owned_event(db, event_id, user)
    _, public_url, base_url, is_local, token_row = await get_active_event_token_info(
        db, event, settings=settings
    )

    if format == "png":
        png_bytes = render_qr_png(public_url)
        disp = "attachment" if download else "inline"
        return Response(
            content=png_bytes,
            media_type="image/png",
            headers={
                "Content-Disposition": f'{disp}; filename="grabpic-{event.public_slug}-qr.png"',
                "Cache-Control": "no-store",
            },
        )

    if format == "svg":
        svg_bytes = render_qr_svg(public_url)
        disp = "attachment" if download else "inline"
        return Response(
            content=svg_bytes,
            media_type="image/svg+xml",
            headers={
                "Content-Disposition": f'{disp}; filename="grabpic-{event.public_slug}-qr.svg"',
                "Cache-Control": "no-store",
            },
        )

    return QRMetadataResponse(
        event_id=event.id,
        public_url=public_url,
        public_slug=event.public_slug,
        status=event.status,
        base_url=base_url,
        is_localhost_url=is_local,
        token_created_at=token_row.created_at,
        png_download_path=f"/api/events/{event.id}/qr?format=png&download=true",
        svg_download_path=f"/api/events/{event.id}/qr?format=svg&download=true",
    )


@router.post("/{event_id}/qr/regenerate", response_model=QRMetadataResponse)
async def regenerate_event_qr_endpoint(
    event_id: uuid.UUID,
    payload: QRRegenerateRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> QRMetadataResponse:
    event_id_ctx.set(str(event_id))
    event = await get_owned_event(db, event_id, user)
    rotate = True if payload is None else payload.rotate_token

    _, public_url, base_url, is_local, token_row = await rotate_event_qr_token(
        db,
        event,
        actor_id=user.id,
        rotate_token=rotate,
        settings=settings,
    )
    await db.commit()
    await db.refresh(token_row)

    return QRMetadataResponse(
        event_id=event.id,
        public_url=public_url,
        public_slug=event.public_slug,
        status=event.status,
        base_url=base_url,
        is_localhost_url=is_local,
        token_created_at=token_row.created_at,
        png_download_path=f"/api/events/{event.id}/qr?format=png&download=true",
        svg_download_path=f"/api/events/{event.id}/qr?format=svg&download=true",
    )
