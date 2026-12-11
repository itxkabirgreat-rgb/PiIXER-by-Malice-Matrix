"""Organizer endpoints for photo processing progress, jobs, face stats, and manual retry."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.logging import event_id_ctx
from app.models.face import Face
from app.models.job import ProcessingJob
from app.models.photo import Photo
from app.models.user import User
from app.repositories.faces import get_event_processing_progress_async
from app.schemas.processing import (
    EventFaceStatisticsResponse,
    EventProcessingProgressResponse,
    FaceDetectionSummaryResponse,
    ModelProvenanceCountResponse,
    PhotoProcessingStatusResponse,
    ProcessingJobListResponse,
    ProcessingJobResponse,
    RetryEventJobsResponse,
    RetryPhotoResponse,
    WorkerVisionStatusResponse,
)
from app.services.events.service import get_owned_event
from app.services.jobs.pipeline import (
    list_event_processing_jobs_async,
    manual_retry_event_failed_async,
    manual_retry_photo_async,
)
from app.services.photos.service import get_owned_photo
from app.services.vision import get_vision_model_manager

router = APIRouter(tags=["processing"])


@router.get(
    "/api/events/{event_id}/processing-status",
    response_model=EventProcessingProgressResponse,
)
async def get_event_processing_status_endpoint(
    event_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EventProcessingProgressResponse:
    """Return real DB-backed event processing counts without fabricated progress percentages."""
    event_id_ctx.set(str(event_id))
    await get_owned_event(db, event_id, user)
    counts = await get_event_processing_progress_async(db, event_id=event_id)
    health = get_vision_model_manager(settings).get_health()
    return EventProcessingProgressResponse(
        event_id=event_id,
        **counts,
        worker_vision_health=WorkerVisionStatusResponse(
            healthy=health.healthy,
            degraded=health.degraded,
            reason=health.reason,
            device_mode=health.device_mode,
            detector_model_key=health.detector_model_key,
            recognizer_model_key=health.recognizer_model_key,
            embedding_dimension=health.embedding_dimension,
        ),
    )


@router.get(
    "/api/events/{event_id}/processing-jobs",
    response_model=ProcessingJobListResponse,
)
async def list_event_processing_jobs_endpoint(
    event_id: uuid.UUID,
    status: (
        Literal[
            "PENDING",
            "QUEUED",
            "PROCESSING",
            "COMPLETED",
            "COMPLETED_NO_FACES",
            "PARTIALLY_COMPLETED",
            "FAILED",
            "RETRYING",
            "CANCELLED",
        ]
        | None
    ) = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProcessingJobListResponse:
    """List paginated background processing jobs for an owned event."""
    event_id_ctx.set(str(event_id))
    await get_owned_event(db, event_id, user)
    rows, total = await list_event_processing_jobs_async(
        db,
        event_id=event_id,
        status_filter=status,
        limit=limit,
        offset=offset,
    )
    items = [ProcessingJobResponse.model_validate(row) for row in rows]
    return ProcessingJobListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/api/photos/{photo_id}/processing-status",
    response_model=PhotoProcessingStatusResponse,
)
async def get_photo_processing_status_endpoint(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PhotoProcessingStatusResponse:
    """Return processing status, job details, and safe non-vector face metadata for one photo."""
    photo = await get_owned_photo(db, photo_id=photo_id, user=user)
    event_id_ctx.set(str(photo.event_id))

    job = (
        await db.execute(
            select(ProcessingJob)
            .where(ProcessingJob.photo_id == photo.id, ProcessingJob.job_type == "face_index")
            .limit(1)
        )
    ).scalar_one_or_none()

    face_rows = (
        await db.execute(
            select(
                Face.id,
                Face.face_index,
                Face.bbox_x,
                Face.bbox_y,
                Face.bbox_width,
                Face.bbox_height,
                Face.landmarks,
                Face.detection_score,
                Face.quality_metadata,
                Face.detection_model,
                Face.detection_model_version,
                Face.model_family,
                Face.model_version,
                Face.embedding_dimension,
                Face.preprocessing_version,
                Face.normalization,
                Face.detected_at,
            )
            .where(Face.photo_id == photo.id)
            .order_by(Face.face_index.asc())
        )
    ).all()

    faces = [
        FaceDetectionSummaryResponse(
            id=row.id,
            face_index=row.face_index,
            bbox={
                "x": round(float(row.bbox_x), 3),
                "y": round(float(row.bbox_y), 3),
                "width": round(float(row.bbox_width), 3),
                "height": round(float(row.bbox_height), 3),
            },
            landmarks=row.landmarks,
            detection_score=float(row.detection_score),
            quality_metadata=row.quality_metadata,
            detection_model=row.detection_model,
            detection_model_version=row.detection_model_version,
            model_family=row.model_family,
            model_version=row.model_version,
            embedding_dimension=int(row.embedding_dimension),
            preprocessing_version=row.preprocessing_version,
            normalization=row.normalization,
            detected_at=row.detected_at,
        )
        for row in face_rows
    ]

    return PhotoProcessingStatusResponse(
        photo_id=photo.id,
        event_id=photo.event_id,
        upload_status=photo.upload_status,
        processing_status=photo.processing_status,
        faces_count=photo.faces_count,
        error_code=photo.processing_error_code,
        error_message=photo.processing_error_message,
        processed_at=photo.processed_at,
        job=ProcessingJobResponse.model_validate(job) if job else None,
        faces=faces,
    )


@router.post("/api/photos/{photo_id}/retry", response_model=RetryPhotoResponse)
async def retry_photo_processing_endpoint(
    photo_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RetryPhotoResponse:
    """Manually reset and re-enqueue processing for an owned photo."""
    photo = await get_owned_photo(db, photo_id=photo_id, user=user)
    event_id_ctx.set(str(photo.event_id))
    job, broker_ok = await manual_retry_photo_async(
        db,
        photo=photo,
        actor_id=user.id,
        settings=settings,
    )
    return RetryPhotoResponse(
        photo_id=photo.id,
        job_id=job.id,
        status=job.status,
        broker_enqueued=broker_ok,
    )


@router.post(
    "/api/events/{event_id}/processing-jobs/retry-failed",
    response_model=RetryEventJobsResponse,
)
async def retry_failed_event_jobs_endpoint(
    event_id: uuid.UUID,
    include_no_faces: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RetryEventJobsResponse:
    """Manually re-queue failed/retrying photos across an owned event."""
    event_id_ctx.set(str(event_id))
    await get_owned_event(db, event_id, user)
    requeued, broker_ok = await manual_retry_event_failed_async(
        db,
        event_id=event_id,
        actor_id=user.id,
        include_no_faces=include_no_faces,
        settings=settings,
    )
    return RetryEventJobsResponse(
        event_id=event_id,
        requeued_count=requeued,
        broker_enqueued_count=broker_ok,
    )


@router.get(
    "/api/events/{event_id}/face-statistics",
    response_model=EventFaceStatisticsResponse,
)
async def get_event_face_statistics_endpoint(
    event_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> EventFaceStatisticsResponse:
    """Return aggregate detected-face statistics & model provenance (never exposes embeddings)."""
    event_id_ctx.set(str(event_id))
    await get_owned_event(db, event_id, user)

    counts = await get_event_processing_progress_async(db, event_id=event_id)
    photos_with_faces = int(
        (
            await db.execute(
                select(func.count(Photo.id)).where(
                    Photo.event_id == event_id,
                    Photo.upload_status.in_(["uploaded", "verified"]),
                    Photo.faces_count > 0,
                )
            )
        ).scalar_one()
        or 0
    )
    max_faces_in_photo = int(
        (
            await db.execute(
                select(func.coalesce(func.max(Photo.faces_count), 0)).where(
                    Photo.event_id == event_id,
                    Photo.upload_status.in_(["uploaded", "verified"]),
                )
            )
        ).scalar_one()
        or 0
    )
    total_faces = counts["total_detected_faces"]
    avg_faces = (total_faces / photos_with_faces) if photos_with_faces > 0 else None

    model_rows = (
        await db.execute(
            select(
                Face.model_family,
                Face.model_version,
                Face.model_checksum,
                Face.embedding_dimension,
                Face.preprocessing_version,
                func.count(Face.id),
            )
            .where(Face.event_id == event_id)
            .group_by(
                Face.model_family,
                Face.model_version,
                Face.model_checksum,
                Face.embedding_dimension,
                Face.preprocessing_version,
            )
        )
    ).all()

    models = [
        ModelProvenanceCountResponse(
            model_family=fam,
            model_version=ver,
            model_checksum=sha,
            embedding_dimension=int(dim),
            preprocessing_version=pre,
            face_count=int(cnt),
        )
        for fam, ver, sha, dim, pre, cnt in model_rows
    ]

    return EventFaceStatisticsResponse(
        event_id=event_id,
        total_photos=counts["total_photos"],
        photos_with_faces=photos_with_faces,
        photos_without_faces=counts["completed_no_faces"],
        photos_partially_completed=counts["partially_completed"],
        photos_failed=counts["failed"],
        total_faces=total_faces,
        avg_faces_per_face_photo=round(avg_faces, 2) if avg_faces is not None else None,
        max_faces_in_photo=max_faces_in_photo,
        models_in_use=models,
    )
