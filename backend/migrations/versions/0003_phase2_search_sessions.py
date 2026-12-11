"""Phase 2 Part 3: Add search_sessions and search_session_matches tables.

Revision ID: 0003_phase2_search_sessions
Revises: 0002_phase2_faces_and_jobs
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_phase2_search_sessions"
down_revision: str | None = "0002_phase2_faces_and_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "search_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_access_token_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("session_token_hash", sa.String(length=64), nullable=False),
        sa.Column("consent_accepted", sa.Boolean(), nullable=False),
        sa.Column("consent_version", sa.String(length=64), nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="consented", nullable=False),
        sa.Column("result_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("threshold_used", sa.Float(), nullable=True),
        sa.Column("model_family", sa.String(length=64), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("preprocessing_version", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("temp_cleaned_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('consented', 'processing', 'completed', 'failed', 'expired', 'revoked')",
            name=op.f("ck_search_sessions_valid_search_session_status"),
        ),
        sa.CheckConstraint(
            "result_count >= 0",
            name=op.f("ck_search_sessions_non_negative_search_result_count"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f("ck_search_sessions_search_session_expiry_after_creation"),
        ),
        sa.ForeignKeyConstraint(
            ["event_access_token_id"],
            ["event_access_tokens.id"],
            name=op.f("fk_search_sessions_event_access_token_id_event_access_tokens"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_search_sessions_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_sessions")),
    )
    op.create_index(
        op.f("ix_search_sessions_event_access_token_id"),
        "search_sessions",
        ["event_access_token_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_sessions_event_id"),
        "search_sessions",
        ["event_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_sessions_expires_at"),
        "search_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_sessions_session_token_hash"),
        "search_sessions",
        ["session_token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_search_sessions_status"),
        "search_sessions",
        ["status"],
        unique=False,
    )

    op.create_table(
        "search_session_matches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("search_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("photo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=False),
        sa.Column("matched_face_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "rank >= 0",
            name=op.f("ck_search_session_matches_non_negative_match_rank"),
        ),
        sa.CheckConstraint(
            "matched_face_count >= 1",
            name=op.f("ck_search_session_matches_positive_matched_face_count"),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_search_session_matches_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["photo_id"],
            ["photos.id"],
            name=op.f("fk_search_session_matches_photo_id_photos"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["search_session_id"],
            ["search_sessions.id"],
            name=op.f("fk_search_session_matches_search_session_id_search_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_session_matches")),
        sa.UniqueConstraint(
            "search_session_id",
            "photo_id",
            name="uq_search_match_session_photo",
        ),
    )
    op.create_index(
        op.f("ix_search_session_matches_event_id"),
        "search_session_matches",
        ["event_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_session_matches_photo_id"),
        "search_session_matches",
        ["photo_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_search_session_matches_search_session_id"),
        "search_session_matches",
        ["search_session_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_search_session_matches_search_session_id"),
        table_name="search_session_matches",
    )
    op.drop_index(
        op.f("ix_search_session_matches_photo_id"),
        table_name="search_session_matches",
    )
    op.drop_index(
        op.f("ix_search_session_matches_event_id"),
        table_name="search_session_matches",
    )
    op.drop_table("search_session_matches")

    op.drop_index(op.f("ix_search_sessions_status"), table_name="search_sessions")
    op.drop_index(
        op.f("ix_search_sessions_session_token_hash"),
        table_name="search_sessions",
    )
    op.drop_index(op.f("ix_search_sessions_expires_at"), table_name="search_sessions")
    op.drop_index(op.f("ix_search_sessions_event_id"), table_name="search_sessions")
    op.drop_index(
        op.f("ix_search_sessions_event_access_token_id"),
        table_name="search_sessions",
    )
    op.drop_table("search_sessions")
