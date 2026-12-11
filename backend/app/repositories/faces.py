"""Repository for validated Face persistence, exact pgvector search, and DB progress stats."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models.face import Face
from app.models.job import ProcessingJob
from app.models.photo import Photo
from app.services.vision.exceptions import FaceEmbeddingError
from app.services.vision.face_detector import BoundingBox, DetectedFace
from app.services.vision.face_embedder import (
    FaceEmbeddingResult,
    check_embedding_compatibility,
    validate_embedding_vector,
)


@dataclass(slots=True)
class FaceRecordInput:
    """Validated detected face paired with its verified L2-normalized embedding."""

    detected: DetectedFace
    embedding: FaceEmbeddingResult


@dataclass(frozen=True, slots=True)
class FaceVectorMatch:
    """Event-scoped similarity match metadata (never includes raw embedding vectors)."""

    face_id: uuid.UUID
    photo_id: uuid.UUID
    event_id: uuid.UUID
    bbox: dict[str, float]
    detection_score: float
    cosine_distance: float
    similarity: float
    model_family: str
    model_version: str


@dataclass(frozen=True, slots=True)
class EventIndexCompatibility:
    """Summary verifying whether stored embeddings for an event match an expected model."""

    compatible: bool
    total_faces: int
    compatible_faces: int
    incompatible_faces: int
    incompatible_reasons: list[str]


def build_face_key(
    photo_id: uuid.UUID,
    *,
    face_index: int,
    bbox: BoundingBox,
    model_checksum: str,
    preprocessing_version: str,
) -> str:
    """Create deterministic per-face digest preventing duplicate inserts across retries."""
    payload = (
        f"{photo_id}:{face_index}:"
        f"{bbox.x:.1f}:{bbox.y:.1f}:{bbox.width:.1f}:{bbox.height:.1f}:"
        f"{model_checksum}:{preprocessing_version}"
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _prepare_face_models(
    *,
    photo: Photo,
    face_inputs: list[FaceRecordInput],
    expected_dimension: int,
) -> list[Face]:
    """Validate embeddings and build deterministic Face ORM rows before DB write."""
    models: list[Face] = []
    for idx, item in enumerate(face_inputs):
        det = item.detected
        emb = item.embedding
        if emb.dimension != expected_dimension:
            raise FaceEmbeddingError(
                f"Embedding dimension {emb.dimension} does not match configured vector width "
                f"{expected_dimension}",
                error_code="embedding_dimension_mismatch",
                details={"expected": expected_dimension, "actual": emb.dimension},
            )
        validated = validate_embedding_vector(
            emb.vector,
            expected_dimension=expected_dimension,
        )
        face_key = build_face_key(
            photo.id,
            face_index=idx,
            bbox=det.bbox,
            model_checksum=emb.model_checksum,
            preprocessing_version=emb.preprocessing_version,
        )
        models.append(
            Face(
                id=det.face_id,
                event_id=photo.event_id,
                photo_id=photo.id,
                face_index=idx,
                face_key=face_key,
                bbox_x=float(det.bbox.x),
                bbox_y=float(det.bbox.y),
                bbox_width=float(det.bbox.width),
                bbox_height=float(det.bbox.height),
                landmarks=det.landmarks.to_dict(),
                detection_score=float(det.score),
                quality_metadata=det.quality.to_dict(),
                embedding=validated.tolist(),
                embedding_dimension=expected_dimension,
                detection_model=det.detection_model,
                detection_model_version=det.detection_model_version,
                model_family=emb.model_family,
                model_version=emb.model_version,
                model_checksum=emb.model_checksum,
                preprocessing_version=emb.preprocessing_version,
                normalization=emb.normalization,
                detected_at=det.detected_at,
            )
        )
    return models


def persist_photo_faces_sync(
    session: Session,
    *,
    photo: Photo,
    face_inputs: list[FaceRecordInput],
    expected_dimension: int = 128,
) -> list[Face]:
    """Atomically replace and persist verified Face rows for one photo inside a transaction."""
    prepared = _prepare_face_models(
        photo=photo,
        face_inputs=face_inputs,
        expected_dimension=expected_dimension,
    )
    session.execute(delete(Face).where(Face.photo_id == photo.id))
    for face_obj in prepared:
        session.add(face_obj)
    session.flush()
    return prepared


async def persist_photo_faces_async(
    session: AsyncSession,
    *,
    photo: Photo,
    face_inputs: list[FaceRecordInput],
    expected_dimension: int = 128,
) -> list[Face]:
    """Async counterpart to `persist_photo_faces_sync` for transactional persistence tests."""
    prepared = _prepare_face_models(
        photo=photo,
        face_inputs=face_inputs,
        expected_dimension=expected_dimension,
    )
    await session.execute(delete(Face).where(Face.photo_id == photo.id))
    for face_obj in prepared:
        session.add(face_obj)
    await session.flush()
    return prepared


def _build_compatibility_group_stmt(event_id: uuid.UUID) -> Select[Any]:
    return (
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


def _evaluate_compatibility_groups(
    rows: list[Any],
    *,
    model_family: str,
    model_version: str,
    model_checksum: str,
    embedding_dimension: int,
    preprocessing_version: str,
) -> EventIndexCompatibility:
    total_faces = 0
    compatible_faces = 0
    incompatible_faces = 0
    reasons: list[str] = []

    for fam, ver, sha, dim, pre, count in rows:
        cnt = int(count)
        total_faces += cnt
        ok, reason = check_embedding_compatibility(
            query_family=model_family,
            query_version=model_version,
            query_checksum=model_checksum,
            query_dimension=embedding_dimension,
            query_preprocessing=preprocessing_version,
            index_family=fam,
            index_version=ver,
            index_checksum=sha,
            index_dimension=int(dim),
            index_preprocessing=pre,
        )
        if ok:
            compatible_faces += cnt
        else:
            incompatible_faces += cnt
            if reason and reason not in reasons:
                reasons.append(reason)

    return EventIndexCompatibility(
        compatible=(incompatible_faces == 0),
        total_faces=total_faces,
        compatible_faces=compatible_faces,
        incompatible_faces=incompatible_faces,
        incompatible_reasons=reasons,
    )


def check_event_embedding_compatibility_sync(
    session: Session,
    *,
    event_id: uuid.UUID,
    model_family: str,
    model_version: str,
    model_checksum: str,
    embedding_dimension: int,
    preprocessing_version: str,
) -> EventIndexCompatibility:
    rows = list(session.execute(_build_compatibility_group_stmt(event_id)).all())
    return _evaluate_compatibility_groups(
        rows,
        model_family=model_family,
        model_version=model_version,
        model_checksum=model_checksum,
        embedding_dimension=embedding_dimension,
        preprocessing_version=preprocessing_version,
    )


async def check_event_embedding_compatibility_async(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    model_family: str,
    model_version: str,
    model_checksum: str,
    embedding_dimension: int,
    preprocessing_version: str,
) -> EventIndexCompatibility:
    rows = list((await session.execute(_build_compatibility_group_stmt(event_id))).all())
    return _evaluate_compatibility_groups(
        rows,
        model_family=model_family,
        model_version=model_version,
        model_checksum=model_checksum,
        embedding_dimension=embedding_dimension,
        preprocessing_version=preprocessing_version,
    )


def _build_exact_search_stmt(
    *,
    event_id: uuid.UUID,
    query_list: list[float],
    model_family: str,
    model_version: str,
    model_checksum: str,
    preprocessing_version: str,
    embedding_dimension: int,
    min_similarity: float,
    limit: int,
    offset: int,
) -> Select[Any]:
    distance_expr = Face.embedding.cosine_distance(query_list)
    stmt = (
        select(
            Face.id,
            Face.photo_id,
            Face.event_id,
            Face.bbox_x,
            Face.bbox_y,
            Face.bbox_width,
            Face.bbox_height,
            Face.detection_score,
            Face.model_family,
            Face.model_version,
            distance_expr.label("cosine_distance"),
        )
        .where(
            Face.event_id == event_id,
            Face.model_family == model_family,
            Face.model_version == model_version,
            Face.model_checksum == model_checksum,
            Face.preprocessing_version == preprocessing_version,
            Face.embedding_dimension == embedding_dimension,
            (1.0 - distance_expr) >= min_similarity,
        )
        .order_by(distance_expr.asc(), Face.id.asc())
        .limit(limit)
        .offset(offset)
    )
    return stmt


def _rows_to_matches(rows: list[Any]) -> list[FaceVectorMatch]:
    matches: list[FaceVectorMatch] = []
    for row in rows:
        dist = float(row.cosine_distance)
        sim = max(-1.0, min(1.0, 1.0 - dist))
        matches.append(
            FaceVectorMatch(
                face_id=row.id,
                photo_id=row.photo_id,
                event_id=row.event_id,
                bbox={
                    "x": round(float(row.bbox_x), 3),
                    "y": round(float(row.bbox_y), 3),
                    "width": round(float(row.bbox_width), 3),
                    "height": round(float(row.bbox_height), 3),
                },
                detection_score=float(row.detection_score),
                cosine_distance=dist,
                similarity=sim,
                model_family=row.model_family,
                model_version=row.model_version,
            )
        )
    return matches


def search_event_faces_exact_sync(
    session: Session,
    *,
    event_id: uuid.UUID,
    query_vector: np.ndarray | list[float],
    model_family: str,
    model_version: str,
    model_checksum: str,
    preprocessing_version: str,
    embedding_dimension: int = 128,
    min_similarity: float = -1.0,
    limit: int = 50,
    offset: int = 0,
    reject_incompatible_index: bool = True,
) -> list[FaceVectorMatch]:
    """Run exact pgvector cosine similarity search scoped strictly to event_id & model version."""
    validated = validate_embedding_vector(query_vector, expected_dimension=embedding_dimension)
    if reject_incompatible_index:
        compat = check_event_embedding_compatibility_sync(
            session,
            event_id=event_id,
            model_family=model_family,
            model_version=model_version,
            model_checksum=model_checksum,
            embedding_dimension=embedding_dimension,
            preprocessing_version=preprocessing_version,
        )
        if not compat.compatible:
            raise FaceEmbeddingError(
                "Event contains face embeddings from an incompatible model; reprocessing required",
                error_code="incompatible_embedding_model",
                details={
                    "reasons": compat.incompatible_reasons,
                    "incompatible_faces": compat.incompatible_faces,
                },
            )
    stmt = _build_exact_search_stmt(
        event_id=event_id,
        query_list=validated.tolist(),
        model_family=model_family,
        model_version=model_version,
        model_checksum=model_checksum,
        preprocessing_version=preprocessing_version,
        embedding_dimension=embedding_dimension,
        min_similarity=min_similarity,
        limit=limit,
        offset=offset,
    )
    return _rows_to_matches(list(session.execute(stmt).all()))


async def search_event_faces_exact_async(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
    query_vector: np.ndarray | list[float],
    model_family: str,
    model_version: str,
    model_checksum: str,
    preprocessing_version: str,
    embedding_dimension: int = 128,
    min_similarity: float = -1.0,
    limit: int = 50,
    offset: int = 0,
    reject_incompatible_index: bool = True,
) -> list[FaceVectorMatch]:
    """Async exact pgvector cosine similarity search scoped strictly to event_id & model."""
    validated = validate_embedding_vector(query_vector, expected_dimension=embedding_dimension)
    if reject_incompatible_index:
        compat = await check_event_embedding_compatibility_async(
            session,
            event_id=event_id,
            model_family=model_family,
            model_version=model_version,
            model_checksum=model_checksum,
            embedding_dimension=embedding_dimension,
            preprocessing_version=preprocessing_version,
        )
        if not compat.compatible:
            raise FaceEmbeddingError(
                "Event contains face embeddings from an incompatible model; reprocessing required",
                error_code="incompatible_embedding_model",
                details={
                    "reasons": compat.incompatible_reasons,
                    "incompatible_faces": compat.incompatible_faces,
                },
            )
    stmt = _build_exact_search_stmt(
        event_id=event_id,
        query_list=validated.tolist(),
        model_family=model_family,
        model_version=model_version,
        model_checksum=model_checksum,
        preprocessing_version=preprocessing_version,
        embedding_dimension=embedding_dimension,
        min_similarity=min_similarity,
        limit=limit,
        offset=offset,
    )
    return _rows_to_matches(list((await session.execute(stmt)).all()))


async def get_event_processing_progress_async(
    session: AsyncSession,
    *,
    event_id: uuid.UUID,
) -> dict[str, int]:
    """Return real database-backed photo status and detected face counts (zero fabricated %)."""
    status_stmt = (
        select(Photo.processing_status, func.count(Photo.id))
        .where(
            Photo.event_id == event_id,
            Photo.upload_status.in_(["uploaded", "verified"]),
        )
        .group_by(Photo.processing_status)
    )
    status_rows = (await session.execute(status_stmt)).all()
    counts = {
        "PENDING": 0,
        "QUEUED": 0,
        "PROCESSING": 0,
        "COMPLETED": 0,
        "COMPLETED_NO_FACES": 0,
        "PARTIALLY_COMPLETED": 0,
        "FAILED": 0,
        "RETRYING": 0,
    }
    total_photos = 0
    for status_name, count in status_rows:
        cnt = int(count)
        total_photos += cnt
        if status_name in counts:
            counts[status_name] = cnt

    total_detected_faces = int(
        (
            await session.execute(
                select(func.count(Face.id)).where(Face.event_id == event_id)
            )
        ).scalar_one()
        or 0
    )
    total_rejected_faces = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(ProcessingJob.faces_rejected_count), 0)).where(
                    ProcessingJob.event_id == event_id
                )
            )
        ).scalar_one()
        or 0
    )

    return {
        "total_photos": total_photos,
        "pending": counts["PENDING"],
        "queued": counts["QUEUED"],
        "processing": counts["PROCESSING"],
        "retrying": counts["RETRYING"],
        "completed": counts["COMPLETED"],
        "completed_no_faces": counts["COMPLETED_NO_FACES"],
        "partially_completed": counts["PARTIALLY_COMPLETED"],
        "failed": counts["FAILED"],
        "total_detected_faces": total_detected_faces,
        "total_rejected_faces": total_rejected_faces,
    }
