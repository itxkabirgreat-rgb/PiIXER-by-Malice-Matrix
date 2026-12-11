"""Search session, explicit consent, and deduplicated photo match ORM models (Phase 2 Part 3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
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
    from app.models.event import Event, EventAccessToken
    from app.models.photo import Photo


class SearchSession(Base):
    """Short-lived attendee selfie search & consent session (stores zero embeddings or selfies)."""

    __tablename__ = "search_sessions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('consented', 'processing', 'completed', 'failed', 'expired', 'revoked')",
            name="valid_search_session_status",
        ),
        CheckConstraint("result_count >= 0", name="non_negative_search_result_count"),
        CheckConstraint(
            "expires_at > created_at",
            name="search_session_expiry_after_creation",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_access_token_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("event_access_tokens.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    session_token_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    consent_accepted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    consent_version: Mapped[str] = mapped_column(String(64), nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="consented", server_default="consented", index=True
    )
    result_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    threshold_used: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_family: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preprocessing_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    temp_cleaned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    event: Mapped[Event] = relationship("Event")
    access_token: Mapped[EventAccessToken | None] = relationship("EventAccessToken")
    matches: Mapped[list[SearchSessionMatch]] = relationship(
        "SearchSessionMatch", back_populates="search_session", cascade="all, delete-orphan"
    )


class SearchSessionMatch(Base):
    """Deduplicated per-photo match pointer linked to an active SearchSession."""

    __tablename__ = "search_session_matches"
    __table_args__ = (
        CheckConstraint("rank >= 0", name="non_negative_match_rank"),
        CheckConstraint("matched_face_count >= 1", name="positive_matched_face_count"),
        UniqueConstraint("search_session_id", "photo_id", name="uq_search_match_session_photo"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    search_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("search_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    match_score: Mapped[float] = mapped_column(Float, nullable=False)
    matched_face_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    search_session: Mapped[SearchSession] = relationship(
        "SearchSession", back_populates="matches"
    )
    photo: Mapped[Photo] = relationship("Photo")
