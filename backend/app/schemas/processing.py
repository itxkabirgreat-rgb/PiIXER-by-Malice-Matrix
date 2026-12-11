"""Pydantic schemas for job status, progress, retries, and face stats (no raw vectors)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class WorkerVisionStatusResponse(BaseModel):
    """Sanitized process-local vision readiness metadata."""

    healthy: bool
    degraded: bool
    reason: str | None
    device_mode: str
    detector_model_key: str | None
    recognizer_model_key: str | None
    embedding_dimension: int | None


class EventProcessingProgressResponse(BaseModel):
    """Real database-backed counts for event photo processing (zero fabricated percentages)."""

    event_id: uuid.UUID
    total_photos: int
    pending: int
    queued: int
    processing: int
    retrying: int
    completed: int
    completed_no_faces: int
    partially_completed: int
    failed: int
    total_detected_faces: int
    total_rejected_faces: int
    worker_vision_health: WorkerVisionStatusResponse


class ProcessingJobResponse(BaseModel):
    """Organizer-visible processing job record without sensitive internals or stack traces."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    photo_id: uuid.UUID
    event_id: uuid.UUID
    job_type: str
    idempotency_key: str
    status: str
    attempts: int
    max_attempts: int
    retryable: bool | None
    error_code: str | None
    last_error: str | None
    faces_detected_count: int
    faces_rejected_count: int
    queued_at: datetime
    started_at: datetime | None
    heartbeat_at: datetime | None
    next_retry_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime


class ProcessingJobListResponse(BaseModel):
    items: list[ProcessingJobResponse]
    total: int
    limit: int
    offset: int


class FaceDetectionSummaryResponse(BaseModel):
    """Non-biometric face bounding box and quality metadata (strictly omits raw embeddings)."""

    id: uuid.UUID
    face_index: int
    bbox: dict[str, float]
    landmarks: dict[str, list[float]]
    detection_score: float
    quality_metadata: dict[str, Any]
    detection_model: str
    detection_model_version: str
    model_family: str
    model_version: str
    embedding_dimension: int
    preprocessing_version: str
    normalization: str
    detected_at: datetime


class PhotoProcessingStatusResponse(BaseModel):
    """Detailed DB-backed status of one photo, its job, and detected face metadata."""

    photo_id: uuid.UUID
    event_id: uuid.UUID
    upload_status: str
    processing_status: str
    faces_count: int
    error_code: str | None
    error_message: str | None
    processed_at: datetime | None
    job: ProcessingJobResponse | None
    faces: list[FaceDetectionSummaryResponse]


class RetryPhotoResponse(BaseModel):
    photo_id: uuid.UUID
    job_id: uuid.UUID
    status: str
    broker_enqueued: bool


class RetryEventJobsResponse(BaseModel):
    event_id: uuid.UUID
    requeued_count: int
    broker_enqueued_count: int


class ModelProvenanceCountResponse(BaseModel):
    model_family: str
    model_version: str
    model_checksum: str
    embedding_dimension: int
    preprocessing_version: str
    face_count: int


class EventFaceStatisticsResponse(BaseModel):
    """Aggregate face statistics for an owned event without exposing raw embeddings."""

    event_id: uuid.UUID
    total_photos: int
    photos_with_faces: int
    photos_without_faces: int
    photos_partially_completed: int
    photos_failed: int
    total_faces: int
    avg_faces_per_face_photo: float | None
    max_faces_in_photo: int
    models_in_use: list[ModelProvenanceCountResponse]
