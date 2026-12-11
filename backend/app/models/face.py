"""Detected face and pgvector embedding ORM model (Phase 2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.event import Event
    from app.models.photo import Photo


class Face(Base):
    __tablename__ = "faces"
    __table_args__ = (
        CheckConstraint("bbox_width > 0 AND bbox_height > 0", name="positive_face_bbox"),
        CheckConstraint(
            "detection_score >= 0.0 AND detection_score <= 1.0",
            name="valid_face_detection_score",
        ),
        CheckConstraint("embedding_dimension > 0", name="positive_embedding_dimension"),
        CheckConstraint("face_index >= 0", name="non_negative_face_index"),
        UniqueConstraint("photo_id", "face_key", name="uq_faces_photo_face_key"),
        UniqueConstraint("photo_id", "face_index", name="uq_faces_photo_face_index"),
        Index(
            "ix_faces_event_model_compat",
            "event_id",
            "model_family",
            "model_version",
            "model_checksum",
            "preprocessing_version",
            "embedding_dimension",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    face_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    face_key: Mapped[str] = mapped_column(String(64), nullable=False)

    bbox_x: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_width: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_height: Mapped[float] = mapped_column(Float, nullable=False)
    landmarks: Mapped[dict[str, list[float]]] = mapped_column(JSONB, nullable=False)
    detection_score: Mapped[float] = mapped_column(Float, nullable=False)
    quality_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    embedding: Mapped[list[float]] = mapped_column(Vector(128), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(
        Integer, nullable=False, default=128, server_default="128"
    )
    detection_model: Mapped[str] = mapped_column(String(64), nullable=False)
    detection_model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_family: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    preprocessing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    normalization: Mapped[str] = mapped_column(
        String(32), nullable=False, default="l2", server_default="l2"
    )

    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    event: Mapped[Event] = relationship("Event")
    photo: Mapped[Photo] = relationship("Photo", back_populates="faces")
