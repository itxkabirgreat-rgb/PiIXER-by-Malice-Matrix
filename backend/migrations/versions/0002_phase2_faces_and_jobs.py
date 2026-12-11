"""Phase 2 Part 2: faces table with pgvector embeddings and extended processing_jobs.

Revision ID: 0002_phase2_faces_and_jobs
Revises: 0001_initial_phase1_schema
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2_faces_and_jobs"
down_revision: str | None = "0001_initial_phase1_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 1. Faces table storing individual detected face metadata + 128-d pgvector embeddings
    op.create_table(
        "faces",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("photo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("face_index", sa.Integer(), server_default="0", nullable=False),
        sa.Column("face_key", sa.String(length=64), nullable=False),
        sa.Column("bbox_x", sa.Float(), nullable=False),
        sa.Column("bbox_y", sa.Float(), nullable=False),
        sa.Column("bbox_width", sa.Float(), nullable=False),
        sa.Column("bbox_height", sa.Float(), nullable=False),
        sa.Column("landmarks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("detection_score", sa.Float(), nullable=False),
        sa.Column("quality_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("embedding", Vector(128), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), server_default="128", nullable=False),
        sa.Column("detection_model", sa.String(length=64), nullable=False),
        sa.Column("detection_model_version", sa.String(length=64), nullable=False),
        sa.Column("model_family", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("model_checksum", sa.String(length=64), nullable=False),
        sa.Column("preprocessing_version", sa.String(length=64), nullable=False),
        sa.Column("normalization", sa.String(length=32), server_default="l2", nullable=False),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "bbox_width > 0 AND bbox_height > 0",
            name=op.f("ck_faces_positive_face_bbox"),
        ),
        sa.CheckConstraint(
            "detection_score >= 0.0 AND detection_score <= 1.0",
            name=op.f("ck_faces_valid_face_detection_score"),
        ),
        sa.CheckConstraint(
            "embedding_dimension > 0",
            name=op.f("ck_faces_positive_embedding_dimension"),
        ),
        sa.CheckConstraint(
            "face_index >= 0",
            name=op.f("ck_faces_non_negative_face_index"),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("fk_faces_event_id_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["photo_id"],
            ["photos.id"],
            name=op.f("fk_faces_photo_id_photos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_faces")),
        sa.UniqueConstraint("photo_id", "face_key", name="uq_faces_photo_face_key"),
        sa.UniqueConstraint("photo_id", "face_index", name="uq_faces_photo_face_index"),
    )
    op.create_index(op.f("ix_faces_event_id"), "faces", ["event_id"], unique=False)
    op.create_index(op.f("ix_faces_photo_id"), "faces", ["photo_id"], unique=False)
    op.create_index(
        "ix_faces_event_model_compat",
        "faces",
        [
            "event_id",
            "model_family",
            "model_version",
            "model_checksum",
            "preprocessing_version",
            "embedding_dimension",
        ],
        unique=False,
    )

    # 2. Extend photos with Phase 2 statuses and face count / error tracking
    op.drop_constraint(
        op.f("ck_photos_valid_photo_processing_status"),
        "photos",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_photos_valid_photo_processing_status"),
        "photos",
        "processing_status IN ("
        "'PENDING', 'QUEUED', 'PROCESSING', 'COMPLETED', "
        "'COMPLETED_NO_FACES', 'PARTIALLY_COMPLETED', 'FAILED', 'RETRYING'"
        ")",
    )
    op.add_column(
        "photos",
        sa.Column("faces_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "photos",
        sa.Column("processing_error_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "photos",
        sa.Column("processing_error_message", sa.Text(), nullable=True),
    )
    op.add_column(
        "photos",
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 3. Extend processing_jobs for idempotency, retries, heartbeats, and full state machine
    op.drop_constraint(
        op.f("ck_processing_jobs_valid_processing_job_status"),
        "processing_jobs",
        type_="check",
    )
    op.execute(
        "UPDATE processing_jobs SET status = 'PROCESSING' WHERE status = 'RUNNING';"
        "UPDATE processing_jobs SET status = 'COMPLETED' WHERE status = 'SUCCEEDED';"
    )
    op.create_check_constraint(
        op.f("ck_processing_jobs_valid_processing_job_status"),
        "processing_jobs",
        "status IN ("
        "'PENDING', 'QUEUED', 'PROCESSING', 'COMPLETED', "
        "'COMPLETED_NO_FACES', 'PARTIALLY_COMPLETED', 'FAILED', 'RETRYING', 'CANCELLED'"
        ")",
    )
    op.add_column(
        "processing_jobs",
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
    )
    op.execute(
        "UPDATE processing_jobs "
        "SET idempotency_key = job_type || ':' || photo_id::text "
        "WHERE idempotency_key IS NULL"
    )
    op.alter_column("processing_jobs", "idempotency_key", nullable=False)
    op.add_column(
        "processing_jobs",
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("celery_task_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("worker_name", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("retryable", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("error_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.execute(
        "UPDATE processing_jobs SET last_error = error_message "
        "WHERE error_message IS NOT NULL AND last_error IS NULL"
    )
    op.add_column(
        "processing_jobs",
        sa.Column("faces_detected_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("faces_rejected_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "processing_jobs",
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_check_constraint(
        op.f("ck_processing_jobs_positive_max_attempts"),
        "processing_jobs",
        "max_attempts >= 1",
    )
    op.create_check_constraint(
        op.f("ck_processing_jobs_non_negative_attempts"),
        "processing_jobs",
        "attempts >= 0",
    )
    op.create_unique_constraint(
        "uq_processing_jobs_idempotency_key",
        "processing_jobs",
        ["idempotency_key"],
    )
    op.create_unique_constraint(
        "uq_processing_jobs_photo_job_type",
        "processing_jobs",
        ["photo_id", "job_type"],
    )
    op.create_index(
        op.f("ix_processing_jobs_celery_task_id"),
        "processing_jobs",
        ["celery_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_jobs_heartbeat_at"),
        "processing_jobs",
        ["heartbeat_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_processing_jobs_next_retry_at"),
        "processing_jobs",
        ["next_retry_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_processing_jobs_next_retry_at"), table_name="processing_jobs")
    op.drop_index(op.f("ix_processing_jobs_heartbeat_at"), table_name="processing_jobs")
    op.drop_index(op.f("ix_processing_jobs_celery_task_id"), table_name="processing_jobs")
    op.drop_constraint("uq_processing_jobs_photo_job_type", "processing_jobs", type_="unique")
    op.drop_constraint("uq_processing_jobs_idempotency_key", "processing_jobs", type_="unique")
    op.drop_constraint(
        op.f("ck_processing_jobs_non_negative_attempts"),
        "processing_jobs",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_processing_jobs_positive_max_attempts"),
        "processing_jobs",
        type_="check",
    )
    op.drop_column("processing_jobs", "next_retry_at")
    op.drop_column("processing_jobs", "heartbeat_at")
    op.drop_column("processing_jobs", "faces_rejected_count")
    op.drop_column("processing_jobs", "faces_detected_count")
    op.drop_column("processing_jobs", "last_error")
    op.drop_column("processing_jobs", "error_code")
    op.drop_column("processing_jobs", "retryable")
    op.drop_column("processing_jobs", "worker_name")
    op.drop_column("processing_jobs", "celery_task_id")
    op.drop_column("processing_jobs", "max_attempts")
    op.drop_column("processing_jobs", "idempotency_key")
    op.drop_constraint(
        op.f("ck_processing_jobs_valid_processing_job_status"),
        "processing_jobs",
        type_="check",
    )
    op.execute(
        "UPDATE processing_jobs SET status = 'RUNNING' WHERE status = 'PROCESSING';"
        "UPDATE processing_jobs SET status = 'QUEUED' WHERE status IN ('PENDING', 'RETRYING');"
        "UPDATE processing_jobs SET status = 'SUCCEEDED' "
        "WHERE status IN ('COMPLETED', 'COMPLETED_NO_FACES', 'PARTIALLY_COMPLETED');"
    )
    op.create_check_constraint(
        op.f("ck_processing_jobs_valid_processing_job_status"),
        "processing_jobs",
        "status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')",
    )

    op.drop_column("photos", "processed_at")
    op.drop_column("photos", "processing_error_message")
    op.drop_column("photos", "processing_error_code")
    op.drop_column("photos", "faces_count")
    op.drop_constraint(
        op.f("ck_photos_valid_photo_processing_status"),
        "photos",
        type_="check",
    )
    op.execute(
        "UPDATE photos SET processing_status = 'QUEUED' WHERE processing_status = 'RETRYING';"
        "UPDATE photos SET processing_status = 'COMPLETED' "
        "WHERE processing_status IN ('COMPLETED_NO_FACES', 'PARTIALLY_COMPLETED');"
    )
    op.create_check_constraint(
        op.f("ck_photos_valid_photo_processing_status"),
        "photos",
        "processing_status IN ('PENDING', 'QUEUED', 'PROCESSING', 'COMPLETED', 'FAILED')",
    )

    op.drop_index("ix_faces_event_model_compat", table_name="faces")
    op.drop_index(op.f("ix_faces_photo_id"), table_name="faces")
    op.drop_index(op.f("ix_faces_event_id"), table_name="faces")
    op.drop_table("faces")
