"""Public attendee event resolution, consent, selfie search, and temporary media endpoints."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_storage_registry, verify_request_origin
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import ValidationAppError
from app.core.logging import event_id_ctx
from app.models.photo import Photo
from app.schemas.events import EventPublicResponse
from app.schemas.search import (
    ConsentRequest,
    ConsentResponse,
    SearchResultsResponse,
    SearchSessionStatusResponse,
)
from app.services.qr.service import resolve_public_event_by_token
from app.services.search import (
    authorize_search_photo_fetch,
    build_consent_notice,
    enforce_public_rate_limit,
    execute_event_selfie_search,
    get_search_session_results,
    get_search_session_status,
    record_public_consent,
)
from app.services.storage.factory import StorageRegistry

router = APIRouter(prefix="/api/public", tags=["public"])


@router.get("/events/{token}", response_model=EventPublicResponse)
async def resolve_public_event(
    token: str,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EventPublicResponse:
    """Resolve attendee QR token and return safe event info plus biometric consent notice."""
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
        public_slug=event.public_slug,
        phase2_ready=True,
        consent_notice=build_consent_notice(settings),
    )


@router.post("/events/{event_slug}/consent", response_model=ConsentResponse)
async def record_public_consent_endpoint(
    event_slug: str,
    payload: ConsentRequest,
    request: Request,
    response: Response,
    x_event_token: str | None = Header(default=None, alias="X-Event-Token"),
    event_token_query: str | None = Query(default=None, alias="event_token"),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ConsentResponse:
    """Record explicit attendee consent and issue a short-lived temporary search session."""
    verify_request_origin(request, settings)
    await enforce_public_rate_limit(
        request,
        scope="consent",
        settings=settings,
    )
    raw_token = x_event_token or payload.event_token or event_token_query
    res = await record_public_consent(
        db,
        event_identifier=event_slug,
        accepted=payload.accepted,
        consent_version=payload.consent_version,
        raw_access_token=raw_token,
        settings=settings,
    )
    response.headers["Cache-Control"] = "no-store"
    return res


@router.post("/events/{event_slug}/search", response_model=SearchResultsResponse)
async def search_event_by_selfie_endpoint(
    event_slug: str,
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    consent_accepted: bool | None = Form(default=None),
    consent_version: str | None = Form(default=None),
    event_token_form: str | None = Form(default=None, alias="event_token"),
    search_token_form: str | None = Form(default=None, alias="search_token"),
    threshold: float | None = Form(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    x_event_token: str | None = Header(default=None, alias="X-Event-Token"),
    x_search_token: str | None = Header(default=None, alias="X-Search-Token"),
    event_token_query: str | None = Query(default=None, alias="event_token"),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SearchResultsResponse:
    """Execute consented, strictly event-scoped selfie search using transient memory only."""
    verify_request_origin(request, settings)
    await enforce_public_rate_limit(
        request,
        scope="search",
        settings=settings,
    )

    max_bytes = settings.search_selfie_max_file_bytes
    selfie_bytes = await file.read(max_bytes + 1)
    if len(selfie_bytes) > max_bytes:
        raise ValidationAppError(
            f"Selfie exceeds maximum allowed size of {max_bytes} bytes",
            error_code="image_too_large",
            status_code=413,
        )

    raw_access_tok = x_event_token or event_token_form or event_token_query
    raw_search_tok = x_search_token or search_token_form
    res = await execute_event_selfie_search(
        db,
        event_identifier=event_slug,
        selfie_bytes=selfie_bytes,
        raw_access_token=raw_access_tok,
        raw_search_token=raw_search_tok,
        consent_accepted=consent_accepted,
        consent_version=consent_version,
        requested_threshold=threshold,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    event_id_ctx.set(res.event_slug)
    response.headers["Cache-Control"] = "no-store"
    return res


@router.get("/search/{search_id}/status", response_model=SearchSessionStatusResponse)
async def get_public_search_status_endpoint(
    search_id: uuid.UUID,
    request: Request,
    response: Response,
    x_search_token: str | None = Header(default=None, alias="X-Search-Token"),
    search_token_query: str | None = Query(default=None, alias="search_token"),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SearchSessionStatusResponse:
    """Return temporary search session state without exposing embeddings or private inventory."""
    await enforce_public_rate_limit(
        request,
        scope="search_status",
        event_id=search_id,
        settings=settings,
    )
    raw_tok = x_search_token or search_token_query
    res = await get_search_session_status(
        db,
        search_id=search_id,
        raw_search_token=raw_tok,
    )
    response.headers["Cache-Control"] = "no-store"
    return res


@router.get("/search/{search_id}/results", response_model=SearchResultsResponse)
async def get_public_search_results_endpoint(
    search_id: uuid.UUID,
    request: Request,
    response: Response,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    x_search_token: str | None = Header(default=None, alias="X-Search-Token"),
    search_token_query: str | None = Query(default=None, alias="search_token"),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SearchResultsResponse:
    """Return paginated matched photos with fresh expiring signed thumbnail URLs."""
    await enforce_public_rate_limit(
        request,
        scope="search_results",
        event_id=search_id,
        settings=settings,
    )
    raw_tok = x_search_token or search_token_query
    res = await get_search_session_results(
        db,
        search_id=search_id,
        raw_search_token=raw_tok,
        limit=limit,
        offset=offset,
        settings=settings,
    )
    response.headers["Cache-Control"] = "no-store"
    return res


@router.get("/search/{search_id}/photos/{photo_id}")
async def fetch_authorized_search_photo_endpoint(
    search_id: uuid.UUID,
    photo_id: uuid.UUID,
    request: Request,
    variant: Literal["thumbnail", "original"] = Query(default="thumbnail"),
    exp: int = Query(...),
    sig: str = Query(..., min_length=32, max_length=128),
    download: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Stream matched thumbnail or original photo strictly for an active signed SearchSession."""
    await enforce_public_rate_limit(
        request,
        scope="search_media",
        event_id=search_id,
        settings=settings,
    )
    content, mime_type, filename = await authorize_search_photo_fetch(
        db,
        search_id=search_id,
        photo_id=photo_id,
        variant=variant,
        expires_ts=exp,
        signature=sig,
        registry=registry,
        settings=settings,
    )
    safe_name = filename.replace('"', "").replace("\n", "").replace("\r", "")
    disposition = "attachment" if download else "inline"
    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
