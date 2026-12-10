"""Bulk photo upload, presigned cloud upload, retrieval, and deletion routes."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_storage_registry
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.logging import event_id_ctx
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.photos import (
    BatchUploadResponse,
    CompletePresignedUploadRequest,
    PhotoListResponse,
    PhotoResponse,
    PresignUploadRequest,
    PresignUploadResponse,
    UploadBatchListResponse,
)
from app.services.photos.service import (
    complete_cloud_photo_upload,
    delete_photo_safely,
    fetch_photo_bytes,
    get_owned_photo,
    list_event_photos,
    list_upload_batches,
    presign_cloud_photo_upload,
    upload_photos_batch,
)
from app.services.storage.factory import StorageRegistry

router = APIRouter(tags=["photos"])


@router.post("/api/events/{event_id}/photos", response_model=BatchUploadResponse)
async def upload_event_photos_endpoint(
    event_id: uuid.UUID,
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> BatchUploadResponse:
    event_id_ctx.set(str(event_id))
    return await upload_photos_batch(
        db,
        event_id=event_id,
        user=user,
        files=files,
        registry=registry,
        settings=settings,
    )


@router.post("/api/events/{event_id}/photos/presign", response_model=PresignUploadResponse)
async def presign_event_photo_endpoint(
    event_id: uuid.UUID,
    payload: PresignUploadRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> PresignUploadResponse:
    event_id_ctx.set(str(event_id))
    return await presign_cloud_photo_upload(
        db,
        event_id=event_id,
        user=user,
        payload=payload,
        registry=registry,
        settings=settings,
    )


@router.post("/api/events/{event_id}/photos/complete", response_model=PhotoResponse)
async def complete_presigned_photo_endpoint(
    event_id: uuid.UUID,
    payload: CompletePresignedUploadRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
    settings: Settings = Depends(get_settings),
) -> PhotoResponse:
    event_id_ctx.set(str(event_id))
    return await complete_cloud_photo_upload(
        db,
        event_id=event_id,
        user=user,
        payload=payload,
        registry=registry,
        settings=settings,
    )


@router.get("/api/events/{event_id}/photos", response_model=PhotoListResponse)
async def list_event_photos_endpoint(
    event_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PhotoListResponse:
    event_id_ctx.set(str(event_id))
    items, total = await list_event_photos(
        db,
        event_id=event_id,
        user=user,
        limit=limit,
        offset=offset,
    )
    return PhotoListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/api/photos/{photo_id}")
async def get_photo_endpoint(
    photo_id: uuid.UUID,
    variant: Literal["original", "thumbnail"] = Query(default="original"),
    mode: Literal["stream", "redirect"] = Query(default="stream"),
    download: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
) -> Response:
    if mode == "redirect":
        photo = await get_owned_photo(db, photo_id=photo_id, user=user)
        backend = registry.get_backend(photo.storage_provider)
        key = photo.thumbnail_storage_key if variant == "thumbnail" else photo.storage_key
        if key:
            signed_url = backend.generate_download_url(key, filename=photo.original_filename)
            if signed_url:
                return RedirectResponse(url=signed_url, status_code=307)

    raw_bytes, mime_type, filename = await fetch_photo_bytes(
        db,
        photo_id=photo_id,
        user=user,
        variant=variant,
        registry=registry,
    )
    safe_name = filename.replace('"', "").replace("\n", "").replace("\r", "")
    disposition = "attachment" if download else "inline"
    return Response(
        content=raw_bytes,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            "Cache-Control": "private, max-age=60",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/api/photos/{photo_id}", response_model=MessageResponse)
async def delete_photo_endpoint(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    registry: StorageRegistry = Depends(get_storage_registry),
) -> MessageResponse:
    await delete_photo_safely(db, photo_id=photo_id, user=user, registry=registry)
    return MessageResponse(message="Photo deleted successfully")


@router.get("/api/uploads/batches", response_model=UploadBatchListResponse)
async def list_upload_batches_endpoint(
    event_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UploadBatchListResponse:
    items, total = await list_upload_batches(
        db,
        user=user,
        event_id=event_id,
        limit=limit,
        offset=offset,
    )
    return UploadBatchListResponse(items=items, total=total, limit=limit, offset=offset)
