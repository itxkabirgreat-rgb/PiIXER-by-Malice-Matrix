"""Processing job ORM model scaffolded for Phase 2 AI indexing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.photo import Photo

PROCESSING_STATUSES: tuple[str, ...] = (
    "PENDING",
    "QUEUED",
    "PROCESSING",
    "COMPLETED",
    "COMPLETED_NO_FACES",
    "PARTIALLY_COMPLETED",
    "FAILED",
    "RETRYING",
    "CANCELLED",
)


def build_job_idempotency_key(job_type: str, photo_id: uuid.UUID) -> str:
    """Build deterministic idempotency key for a photo background job."""
    return f"{job_type}:{photo_id}"


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'PENDING', 'QUEUED', 'PROCESSING', 'COMPLETED', "
            "'COMPLETED_NO_FACES', 'PARTIALLY_COMPLETED', 'FAILED', 'RETRYING', 'CANCELLED'"
            ")",
            name="valid_processing_job_status",
        ),
        CheckConstraint("max_attempts >= 1", name="positive_max_attempts"),
        CheckConstraint("attempts >= 0", name="non_negative_attempts"),
        UniqueConstraint("idempotency_key", name="uq_processing_jobs_idempotency_key"),
        UniqueConstraint("photo_id", "job_type", name="uq_processing_jobs_photo_job_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    job_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="face_index", server_default="face_index"
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="QUEUED", server_default="QUEUED", index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    celery_task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    worker_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retryable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    faces_detected_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    faces_rejected_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    photo: Mapped[Photo] = relationship("Photo", back_populates="processing_jobs")
