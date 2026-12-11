"""Event-scoped selfie matching, explicit consent, temp privacy cleanup, and signed media URLs."""

from __future__ import annotations

import hashlib
import hmac
import logging
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StorageError,
    ValidationAppError,
)
from app.core.logging import get_logger, log_event
from app.models.event import Event, EventAccessToken
from app.models.photo import Photo
from app.models.search import SearchSession, SearchSessionMatch
from app.repositories.faces import (
    FaceVectorMatch,
    check_event_embedding_compatibility_async,
    search_event_faces_exact_async,
)
from app.schemas.search import (
    ConsentNoticeResponse,
    ConsentResponse,
    SearchMatchItemResponse,
    SearchResultsResponse,
    SearchSessionStatusResponse,
)
from app.services.qr.service import hash_event_token, resolve_public_event_by_token
from app.services.storage.factory import StorageRegistry
from app.services.storage.keys import extract_event_id_from_key
from app.services.vision import (
    FaceDetectionError,
    FaceEmbeddingError,
    FaceQualityError,
    VectorSearchError,
    VisionModelManager,
    align_face,
    detect_faces,
    extract_face_embedding,
    get_vision_model_manager,
    preprocess_image_bytes,
)

logger = get_logger(__name__)

CONSENT_PURPOSE = (
    "Strictly limited to searching photos within this specific event to help you find photos in "
    "which you appear."
)
FACE_PROCESSING_EXPLANATION = (
    "Your uploaded selfie undergoes local on-server face detection and 5-point geometric "
    "alignment using open-weight YuNet & SFace models. No demographic, ethnicity, age, or "
    "emotion profiling is performed."
)
EMBEDDING_EXPLANATION = (
    "A temporary 128-dimensional mathematical feature vector is computed in volatile memory "
    "to compare against already-indexed face vectors belonging solely to this event."
)
RETENTION_POLICY_EXPLANATION = (
    "Your selfie image and temporary embedding are never added to event photos, the gallery, "
    "or the permanent face index. Both are deleted immediately once search completes or fails, "
    "with stale temp cleanup on recovery and short-lived expiring search sessions."
)
SCORE_DISCLAIMER = (
    "match_score is cosine similarity between normalized facial embeddings (not a probability); "
    "thresholds favor high precision to avoid revealing another person's private photos, and "
    "matches are not guaranteed perfect."
)


def build_consent_notice(settings: Settings | None = None) -> ConsentNoticeResponse:
    """Return mandatory privacy/biometric disclosure shown before accepting selfie consent."""
    cfg = settings or get_settings()
    return ConsentNoticeResponse(
        consent_version=cfg.search_consent_version,
        purpose=CONSENT_PURPOSE,
        face_processing_explanation=FACE_PROCESSING_EXPLANATION,
        embedding_explanation=EMBEDDING_EXPLANATION,
        retention_policy=RETENTION_POLICY_EXPLANATION,
        score_disclaimer=SCORE_DISCLAIMER,
    )


def hash_search_token(raw_token: str) -> str:
    """Hash opaque search session token via SHA-256 before DB storage or lookup."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _selfie_temp_root() -> Path:
    root = (Path(tempfile.gettempdir()) / "grabpic_selfie_tmp").resolve(strict=False)
    root.mkdir(parents=True, exist_ok=True)
    return root


@contextmanager
def managed_selfie_temp_dir(prefix: str = "grabpic_selfie_") -> Iterator[Path]:
    """Create isolated temp selfie directory and guarantee deletion on normal exit or crash."""
    root = _selfie_temp_root()
    temp_dir = Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))
    try:
        yield temp_dir
    finally:
        cleanup_errors: list[str] = []

        def _on_error(_fn: object, path: str, exc_info: object) -> None:
            cleanup_errors.append(f"{path}: {exc_info}")

        if temp_dir.exists():
            shutil.rmtree(temp_dir, onexc=_on_error)
        if cleanup_errors:
            log_event(
                logger,
                logging.WARNING,
                "Selfie temporary directory cleanup reported errors",
                error_count=len(cleanup_errors),
            )


def _wipe_sensitive_buffers(
    raw_buf: bytearray | None = None,
    arrays: list[np.ndarray] | None = None,
) -> None:
    """Zero transient selfie bytes and embedding/crop numpy arrays in memory."""
    if raw_buf is not None:
        for i in range(len(raw_buf)):
            raw_buf[i] = 0
        raw_buf.clear()
    if arrays:
        for arr in arrays:
            if isinstance(arr, np.ndarray) and arr.flags.writeable:
                arr.fill(0)


def cleanup_stale_temp_selfies_and_sessions_sync(
    session: Session,
    *,
    settings: Settings | None = None,
    purge_expired_after_seconds: int = 3600,
) -> dict[str, int]:
    """Crash-recovery & retention cleanup removing orphaned selfie temp dirs and expired data."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    root = _selfie_temp_root()
    stale_cutoff_epoch = now.timestamp() - cfg.search_temp_stale_seconds
    dirs_removed = 0

    for entry in root.iterdir():
        if entry.is_dir() and entry.name.startswith("grabpic_selfie_"):
            try:
                if entry.stat().st_mtime <= stale_cutoff_epoch:
                    shutil.rmtree(entry, ignore_errors=True)
                    if not entry.exists():
                        dirs_removed += 1
            except OSError:
                continue

    expired_ids = list(
        session.execute(
            select(SearchSession.id).where(
                SearchSession.expires_at <= now,
                SearchSession.status != "expired",
            )
        )
        .scalars()
        .all()
    )
    sessions_expired = 0
    if expired_ids:
        session.execute(
            delete(SearchSessionMatch).where(SearchSessionMatch.search_session_id.in_(expired_ids))
        )
        res = session.execute(
            update(SearchSession)
            .where(SearchSession.id.in_(expired_ids))
            .values(status="expired")
        )
        sessions_expired = int(res.rowcount or 0)

    purge_cutoff = now - timedelta(seconds=purge_expired_after_seconds)
    purged_res = session.execute(
        delete(SearchSession).where(SearchSession.expires_at <= purge_cutoff)
    )
    session.commit()
    return {
        "stale_temp_dirs_removed": dirs_removed,
        "sessions_expired": sessions_expired,
        "sessions_purged": int(purged_res.rowcount or 0),
    }


async def cleanup_stale_temp_selfies_and_expired_sessions(
    db: AsyncSession,
    *,
    settings: Settings | None = None,
    purge_expired_after_seconds: int = 3600,
) -> dict[str, int]:
    """Async crash-recovery & retention cleanup for expired sessions and orphaned temp files."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    root = _selfie_temp_root()
    stale_cutoff_epoch = now.timestamp() - cfg.search_temp_stale_seconds
    dirs_removed = 0

    for entry in root.iterdir():
        if entry.is_dir() and entry.name.startswith("grabpic_selfie_"):
            try:
                if entry.stat().st_mtime <= stale_cutoff_epoch:
                    shutil.rmtree(entry, ignore_errors=True)
                    if not entry.exists():
                        dirs_removed += 1
            except OSError:
                continue

    expired_ids = list(
        (
            await db.execute(
                select(SearchSession.id).where(
                    SearchSession.expires_at <= now,
                    SearchSession.status != "expired",
                )
            )
        )
        .scalars()
        .all()
    )
    sessions_expired = 0
    if expired_ids:
        await db.execute(
            delete(SearchSessionMatch).where(SearchSessionMatch.search_session_id.in_(expired_ids))
        )
        res = await db.execute(
            update(SearchSession)
            .where(SearchSession.id.in_(expired_ids))
            .values(status="expired")
        )
        sessions_expired = int(res.rowcount or 0)

    purge_cutoff = now - timedelta(seconds=purge_expired_after_seconds)
    purged_res = await db.execute(
        delete(SearchSession).where(SearchSession.expires_at <= purge_cutoff)
    )
    await db.commit()
    return {
        "stale_temp_dirs_removed": dirs_removed,
        "sessions_expired": sessions_expired,
        "sessions_purged": int(purged_res.rowcount or 0),
    }


async def _load_token_row(db: AsyncSession, raw_token: str) -> EventAccessToken | None:
    token_hash = hash_event_token(raw_token)
    stmt = (
        select(EventAccessToken)
        .options(selectinload(EventAccessToken.event))
        .where(EventAccessToken.token_hash == token_hash)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def resolve_public_event_access(
    db: AsyncSession,
    *,
    event_identifier: str,
    raw_access_token: str | None = None,
) -> tuple[Event, EventAccessToken]:
    """Validate public event existence, active status, and non-revoked access token."""
    cleaned_id = (event_identifier or "").strip()
    cleaned_tok = (raw_access_token or "").strip() or None

    token_to_verify = cleaned_tok
    used_path_as_token = False

    if token_to_verify is None and len(cleaned_id) >= 16:
        # Support either `{raw_token}` directly or `{public_slug}` + header token
        maybe_tok = await _load_token_row(db, cleaned_id)
        if maybe_tok is not None:
            token_to_verify = cleaned_id
            used_path_as_token = True

    if token_to_verify is None:
        event_by_slug = (
            await db.execute(select(Event).where(Event.public_slug == cleaned_id))
        ).scalar_one_or_none()
        if event_by_slug is None:
            raise NotFoundError("Event was not found", error_code="event_not_found")
        if event_by_slug.status != "active":
            raise AuthorizationError(
                "This event is currently inactive or unavailable",
                error_code="event_inactive",
            )
        raise AuthenticationError(
            "Valid event access token is required for public event search",
            error_code="event_access_token_required",
        )

    event = await resolve_public_event_by_token(db, token_to_verify)
    token_row = await _load_token_row(db, token_to_verify)
    if token_row is None:
        raise NotFoundError("Event access link was not found", error_code="invalid_event_token")

    if not used_path_as_token and event.public_slug != cleaned_id:
        slug_target = (
            await db.execute(select(Event).where(Event.public_slug == cleaned_id))
        ).scalar_one_or_none()
        if slug_target is None:
            raise NotFoundError("Event was not found", error_code="event_not_found")
        raise AuthorizationError(
            "Event access token does not belong to the requested event",
            error_code="event_slug_mismatch",
        )

    return event, token_row


async def record_public_consent(
    db: AsyncSession,
    *,
    event_identifier: str,
    accepted: bool,
    consent_version: str,
    raw_access_token: str | None = None,
    settings: Settings | None = None,
) -> ConsentResponse:
    """Validate event access, enforce explicit consent acceptance, and issue short-lived session."""
    cfg = settings or get_settings()
    event, token_row = await resolve_public_event_access(
        db,
        event_identifier=event_identifier,
        raw_access_token=raw_access_token,
    )

    if not accepted:
        raise AuthorizationError(
            "Explicit biometric processing consent is required before searching",
            error_code="consent_rejected",
        )

    cleaned_version = (consent_version or "").strip()
    if cleaned_version != cfg.search_consent_version:
        raise ValidationAppError(
            f"Unsupported or outdated consent_version '{cleaned_version}'",
            error_code="invalid_consent_version",
            status_code=422,
            details={"expected_consent_version": cfg.search_consent_version},
        )

    import secrets

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=cfg.search_session_ttl_seconds)
    raw_search_token = secrets.token_urlsafe(32)
    session_row = SearchSession(
        event_id=event.id,
        event_access_token_id=token_row.id,
        session_token_hash=hash_search_token(raw_search_token),
        consent_accepted=True,
        consent_version=cleaned_version,
        consented_at=now,
        status="consented",
        created_at=now,
        expires_at=expires_at,
    )
    db.add(session_row)
    await db.commit()
    await db.refresh(session_row)

    return ConsentResponse(
        search_id=session_row.id,
        search_token=raw_search_token,
        event_slug=event.public_slug,
        consent_accepted=True,
        consent_version=session_row.consent_version,
        consented_at=session_row.consented_at,
        status=session_row.status,
        expires_at=session_row.expires_at,
        consent_notice=build_consent_notice(cfg),
    )


async def _validate_backing_token_still_active(
    db: AsyncSession,
    session_row: SearchSession,
) -> Event:
    """Ensure the session's parent event AND issuing QR token remain active & unrevoked."""
    event = await db.get(Event, session_row.event_id)
    if event is None or event.status != "active":
        raise AuthorizationError(
            "This event is currently inactive or unavailable",
            error_code="event_inactive",
        )
    if session_row.event_access_token_id is not None:
        tok = await db.get(EventAccessToken, session_row.event_access_token_id)
        if tok is None or tok.status != "active" or tok.revoked_at is not None:
            raise AuthorizationError(
                "Event QR access token was revoked",
                error_code="event_token_revoked",
            )
        if tok.expires_at is not None and tok.expires_at <= datetime.now(UTC):
            raise AuthorizationError(
                "Event QR access token has expired",
                error_code="event_token_expired",
            )
    return event


async def verify_active_search_session(
    db: AsyncSession,
    *,
    search_id: uuid.UUID,
    raw_search_token: str | None,
    expected_event_id: uuid.UUID | None = None,
) -> tuple[SearchSession, Event]:
    """Authenticate an attendee SearchSession in constant time and reject expired/revoked state."""
    if not raw_search_token or len(raw_search_token.strip()) < 16:
        raise AuthenticationError(
            "Valid search session token is required",
            error_code="missing_search_session_token",
        )

    session_row = await db.get(SearchSession, search_id)
    if session_row is None:
        raise AuthorizationError(
            "Search session was not found or token is invalid",
            error_code="invalid_search_session_token",
        )

    presented_hash = hash_search_token(raw_search_token.strip())
    if not hmac.compare_digest(session_row.session_token_hash, presented_hash):
        raise AuthorizationError(
            "Search session token is invalid",
            error_code="invalid_search_session_token",
        )

    if expected_event_id is not None and session_row.event_id != expected_event_id:
        raise AuthorizationError(
            "Search session does not belong to the requested event",
            error_code="cross_event_session_forbidden",
        )

    if not session_row.consent_accepted:
        raise AuthorizationError(
            "Explicit consent is required prior to search",
            error_code="consent_required",
        )

    if session_row.status == "revoked":
        raise AuthorizationError(
            "Search session has been revoked",
            error_code="search_session_revoked",
        )

    now = datetime.now(UTC)
    if session_row.status == "expired" or session_row.expires_at <= now:
        if session_row.status != "expired":
            session_row.status = "expired"
            await db.commit()
        raise AuthorizationError(
            "Search session has expired; please refresh event link and re-consent",
            error_code="search_session_expired",
        )

    event = await _validate_backing_token_still_active(db, session_row)
    return session_row, event


def _media_signature_payload(
    *,
    search_id: uuid.UUID,
    photo_id: uuid.UUID,
    variant: str,
    expires_ts: int,
) -> bytes:
    return f"{search_id}:{photo_id}:{variant}:{expires_ts}".encode()


def sign_search_media_url(
    *,
    search_id: uuid.UUID,
    photo_id: uuid.UUID,
    variant: Literal["thumbnail", "original"],
    expires_at: datetime,
    settings: Settings,
) -> str:
    """Issue short-lived HMAC-signed URL scoped strictly to `(search_id, photo_id, variant)`."""
    exp_ts = int(expires_at.timestamp())
    sig = hmac.new(
        settings.secret_key.encode(),
        _media_signature_payload(
            search_id=search_id,
            photo_id=photo_id,
            variant=variant,
            expires_ts=exp_ts,
        ),
        hashlib.sha256,
    ).hexdigest()
    return (
        f"/api/public/search/{search_id}/photos/{photo_id}"
        f"?variant={variant}&exp={exp_ts}&sig={sig}"
    )


def verify_search_media_signature(
    *,
    search_id: uuid.UUID,
    photo_id: uuid.UUID,
    variant: str,
    expires_ts: int,
    signature: str,
    settings: Settings,
) -> None:
    """Verify HMAC signature and strict clock expiration on public temporary media URLs."""
    if not signature:
        raise AuthorizationError(
            "Missing temporary media URL signature",
            error_code="invalid_signed_url",
        )
    expected = hmac.new(
        settings.secret_key.encode(),
        _media_signature_payload(
            search_id=search_id,
            photo_id=photo_id,
            variant=variant,
            expires_ts=expires_ts,
        ),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise AuthorizationError(
            "Invalid temporary media URL signature",
            error_code="invalid_signed_url",
        )
    now_ts = int(datetime.now(UTC).timestamp())
    if expires_ts <= now_ts:
        raise AuthorizationError(
            "Temporary photo access URL has expired",
            error_code="signed_url_expired",
        )


async def _assess_event_index_status(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
) -> tuple[Literal["complete", "indexing_in_progress", "partial", "empty"], str | None]:
    """Compute public indexing readiness label without exposing total photo counts."""
    status_counts = (
        await db.execute(
            select(Photo.processing_status, func.count(Photo.id))
            .where(
                Photo.event_id == event_id,
                Photo.upload_status.in_(["uploaded", "verified"]),
            )
            .group_by(Photo.processing_status)
        )
    ).all()
    if not status_counts:
        return "empty", "No event photos have been indexed yet."

    statuses = {str(st) for st, cnt in status_counts if int(cnt) > 0}
    if statuses & {"PENDING", "QUEUED", "PROCESSING", "RETRYING"}:
        return (
            "indexing_in_progress",
            "Some photos in this event are still being indexed; results reflect photos "
            "processed so far.",
        )
    if statuses & {"PARTIALLY_COMPLETED", "FAILED"}:
        return (
            "partial",
            "Some photos in this event had partial or failed processing; results include "
            "successfully indexed faces.",
        )
    return "complete", None


async def execute_event_selfie_search(
    db: AsyncSession,
    *,
    event_identifier: str,
    selfie_bytes: bytes,
    raw_access_token: str | None = None,
    raw_search_token: str | None = None,
    consent_accepted: bool | None = None,
    consent_version: str | None = None,
    requested_threshold: float | None = None,
    limit: int = 50,
    offset: int = 0,
    model_manager: VisionModelManager | None = None,
    settings: Settings | None = None,
) -> SearchResultsResponse:
    """Validate consent, run event-scoped pgvector search, and delete temporary selfie data."""
    cfg = settings or get_settings()
    event, token_row = await resolve_public_event_access(
        db,
        event_identifier=event_identifier,
        raw_access_token=raw_access_token,
    )

    now = datetime.now(UTC)
    session_row: SearchSession | None = None
    issued_search_token: str | None = None

    if raw_search_token and raw_search_token.strip():
        candidate_hash = hash_search_token(raw_search_token.strip())
        found_session = (
            await db.execute(
                select(SearchSession).where(SearchSession.session_token_hash == candidate_hash)
            )
        ).scalar_one_or_none()
        if found_session is None:
            raise AuthorizationError(
                "Search session token is invalid",
                error_code="invalid_search_session_token",
            )
        session_row, _ = await verify_active_search_session(
            db,
            search_id=found_session.id,
            raw_search_token=raw_search_token,
            expected_event_id=event.id,
        )
        if session_row.status == "completed":
            raise ConflictError(
                "This search session has already been completed; start a new consent session",
                error_code="search_session_already_completed",
            )
        if consent_accepted is False:
            raise AuthorizationError(
                "Explicit consent is required before selfie search",
                error_code="consent_rejected",
            )
        issued_search_token = raw_search_token.strip()
    else:
        if consent_accepted is False:
            raise AuthorizationError(
                "Explicit consent is required before selfie search",
                error_code="consent_rejected",
            )
        if consent_accepted is not True:
            raise AuthorizationError(
                "Explicit consent or valid search session token is required before selfie search",
                error_code="consent_required",
            )
        cleaned_ver = (consent_version or "").strip()
        if cleaned_ver != cfg.search_consent_version:
            raise ValidationAppError(
                f"Unsupported consent_version '{cleaned_ver}'",
                error_code="invalid_consent_version",
                status_code=422,
                details={"expected_consent_version": cfg.search_consent_version},
            )
        import secrets

        issued_search_token = secrets.token_urlsafe(32)
        session_row = SearchSession(
            event_id=event.id,
            event_access_token_id=token_row.id,
            session_token_hash=hash_search_token(issued_search_token),
            consent_accepted=True,
            consent_version=cleaned_ver,
            consented_at=now,
            status="consented",
            created_at=now,
            expires_at=now + timedelta(seconds=cfg.search_session_ttl_seconds),
        )
        db.add(session_row)
        await db.flush()

    if len(selfie_bytes) == 0:
        raise ValidationAppError(
            "Selfie payload is empty",
            error_code="empty_image",
            status_code=422,
        )
    if len(selfie_bytes) > cfg.search_selfie_max_file_bytes:
        raise ValidationAppError(
            f"Selfie exceeds maximum size of {cfg.search_selfie_max_file_bytes} bytes",
            error_code="image_too_large",
            status_code=413,
        )

    threshold = (
        cfg.search_similarity_threshold
        if requested_threshold is None
        else float(requested_threshold)
    )
    if threshold < cfg.search_min_similarity_threshold or threshold > 1.0:
        raise ValidationAppError(
            f"Threshold must be between {cfg.search_min_similarity_threshold} and 1.0",
            error_code="threshold_out_of_range",
            status_code=422,
        )

    manager = model_manager or get_vision_model_manager(cfg)
    bundle = manager.ensure_loaded()

    # Check event model compatibility upfront before spending selfie inference/search cycles
    compat = await check_event_embedding_compatibility_async(
        db,
        event_id=event.id,
        model_family=bundle.recognizer_spec.family,
        model_version=bundle.recognizer_spec.version,
        model_checksum=bundle.recognizer_sha256,
        embedding_dimension=bundle.inspected_embedding_dimension,
        preprocessing_version=bundle.recognizer_spec.preprocessing_version,
    )
    if not compat.compatible:
        raise FaceEmbeddingError(
            "Event index embeddings were created with an incompatible model version",
            error_code="incompatible_embedding_model",
            status_code=409,
            details={"reasons": compat.incompatible_reasons},
        )

    session_row.status = "processing"
    await db.commit()

    raw_buf: bytearray | None = bytearray(selfie_bytes)
    wipe_arrays: list[np.ndarray] = []

    try:
        with managed_selfie_temp_dir("grabpic_selfie_"):
            preprocessed = preprocess_image_bytes(bytes(raw_buf), settings=cfg)
            wipe_arrays.append(preprocessed.bgr_image)

            detection = detect_faces(
                preprocessed,
                event_id=None,
                photo_id=None,
                model_manager=manager,
                settings=cfg,
            )

            # Count high-confidence candidate faces before and after quality filtering so
            # two real faces trigger explicit single-person selfie guidance.
            non_tiny_rejected = [
                r
                for r in detection.rejected_faces
                if (r.score or 0.0) >= cfg.vision_detector_score_threshold
                and "face_too_small" not in r.reason
            ]
            if detection.usable_face_count > 1 or (
                detection.usable_face_count >= 1 and len(non_tiny_rejected) >= 1
            ):
                raise FaceDetectionError(
                    "Multiple faces detected in selfie. Please upload a clear selfie with only "
                    "your face.",
                    error_code="multiple_selfie_faces",
                    status_code=422,
                    retryable=False,
                )

            if detection.usable_face_count == 0:
                if any("face_too_small" in r.reason for r in detection.rejected_faces):
                    raise FaceQualityError(
                        "Detected face is too small; please move closer and upload a clearer "
                        "selfie.",
                        error_code="selfie_face_too_small",
                    )
                if detection.rejected_faces:
                    raise FaceQualityError(
                        "Selfie face failed readability checks; please take a sharp, well-lit "
                        "selfie.",
                        error_code="selfie_quality_rejected",
                        details={"reasons": [r.reason for r in detection.rejected_faces]},
                    )
                raise FaceDetectionError(
                    "No face was detected in the uploaded selfie. Please ensure your face is "
                    "clearly visible.",
                    error_code="selfie_no_face_detected",
                    status_code=422,
                    retryable=False,
                )

            single_face = detection.faces[0]
            aligned = align_face(
                preprocessed.bgr_image,
                face_row=single_face.raw_processed_row,
                model_manager=manager,
                settings=cfg,
            )
            wipe_arrays.append(aligned.crop_bgr)

            emb = extract_face_embedding(aligned, model_manager=manager, settings=cfg)
            wipe_arrays.append(emb.vector)

            # Query ONLY faces belonging to this exact event_id and compatible model provenance
            candidate_cap = max(cfg.search_max_results * 5, 250)
            try:
                raw_matches: list[FaceVectorMatch] = await search_event_faces_exact_async(
                    db,
                    event_id=event.id,
                    query_vector=emb.vector,
                    model_family=emb.model_family,
                    model_version=emb.model_version,
                    model_checksum=emb.model_checksum,
                    preprocessing_version=emb.preprocessing_version,
                    embedding_dimension=emb.dimension,
                    min_similarity=threshold,
                    limit=candidate_cap,
                    offset=0,
                    reject_incompatible_index=True,
                )
            except FaceEmbeddingError:
                raise
            except SQLAlchemyError as exc:
                raise VectorSearchError(
                    "Vector similarity query failed while searching event faces",
                    error_code="vector_search_failed",
                    status_code=503,
                    retryable=True,
                ) from exc
            except Exception as exc:
                raise VectorSearchError(
                    "Unexpected vector search failure",
                    error_code="vector_search_failed",
                    status_code=503,
                    retryable=True,
                ) from exc

        # Group face hits by original photo_id and deduplicate deterministically
        grouped: dict[uuid.UUID, list[FaceVectorMatch]] = {}
        for match in raw_matches:
            if match.event_id != event.id:
                continue
            grouped.setdefault(match.photo_id, []).append(match)

        valid_photo_ids: set[uuid.UUID] = set()
        if grouped:
            valid_photo_ids = set(
                (
                    await db.execute(
                        select(Photo.id).where(
                            Photo.event_id == event.id,
                            Photo.id.in_(list(grouped.keys())),
                            Photo.upload_status.in_(["uploaded", "verified"]),
                        )
                    )
                )
                .scalars()
                .all()
            )

        ranked_photos: list[tuple[uuid.UUID, float, int]] = []
        for pid, face_hits in grouped.items():
            if pid not in valid_photo_ids:
                continue
            best_sim = max(h.similarity for h in face_hits)
            ranked_photos.append((pid, float(best_sim), len(face_hits)))

        ranked_photos.sort(key=lambda item: (-item[1], str(item[0])))
        ranked_photos = ranked_photos[: cfg.search_max_results]

        await db.execute(
            delete(SearchSessionMatch).where(
                SearchSessionMatch.search_session_id == session_row.id
            )
        )
        for rank_idx, (pid, best_sim, matched_cnt) in enumerate(ranked_photos):
            db.add(
                SearchSessionMatch(
                    search_session_id=session_row.id,
                    event_id=event.id,
                    photo_id=pid,
                    rank=rank_idx,
                    match_score=best_sim,
                    matched_face_count=matched_cnt,
                )
            )

        finished_at = datetime.now(UTC)
        session_row.status = "completed"
        session_row.result_count = len(ranked_photos)
        session_row.threshold_used = threshold
        session_row.model_family = emb.model_family
        session_row.model_version = emb.model_version
        session_row.preprocessing_version = emb.preprocessing_version
        session_row.completed_at = finished_at
        session_row.temp_cleaned_at = finished_at
        await db.commit()

    except Exception as exc:
        await db.rollback()
        err_code = getattr(exc, "error_code", "search_failed")
        safe_msg = getattr(exc, "message", "Selfie search failed")
        persisted = await db.get(SearchSession, session_row.id)
        if persisted is not None:
            persisted.status = "failed"
            persisted.error_code = str(err_code)[:64]
            persisted.error_message = str(safe_msg)[:500]
            persisted.temp_cleaned_at = datetime.now(UTC)
            await db.commit()
        raise
    finally:
        _wipe_sensitive_buffers(raw_buf, wipe_arrays)

    return await get_search_session_results(
        db,
        search_id=session_row.id,
        raw_search_token=issued_search_token,
        limit=limit,
        offset=offset,
        settings=cfg,
        include_token_once=issued_search_token,
    )


async def get_search_session_status(
    db: AsyncSession,
    *,
    search_id: uuid.UUID,
    raw_search_token: str | None,
) -> SearchSessionStatusResponse:
    """Return non-sensitive SearchSession status after validating session token & active event."""
    session_row, event = await verify_active_search_session(
        db,
        search_id=search_id,
        raw_search_token=raw_search_token,
    )
    return SearchSessionStatusResponse(
        search_id=session_row.id,
        event_slug=event.public_slug,
        status=session_row.status,
        consent_accepted=session_row.consent_accepted,
        consent_version=session_row.consent_version,
        consented_at=session_row.consented_at,
        result_count=session_row.result_count,
        threshold_used=session_row.threshold_used,
        model_family=session_row.model_family,
        model_version=session_row.model_version,
        error_code=session_row.error_code,
        error_message=session_row.error_message,
        created_at=session_row.created_at,
        expires_at=session_row.expires_at,
        completed_at=session_row.completed_at,
        temp_cleaned=session_row.temp_cleaned_at is not None,
    )


async def get_search_session_results(
    db: AsyncSession,
    *,
    search_id: uuid.UUID,
    raw_search_token: str | None,
    limit: int = 50,
    offset: int = 0,
    settings: Settings | None = None,
    include_token_once: str | None = None,
) -> SearchResultsResponse:
    """Return paginated matched photos with fresh expiring HMAC thumbnail/download URLs."""
    cfg = settings or get_settings()
    session_row, event = await verify_active_search_session(
        db,
        search_id=search_id,
        raw_search_token=raw_search_token,
    )
    if session_row.status == "failed":
        raise ValidationAppError(
            session_row.error_message or "Search failed",
            error_code=session_row.error_code or "search_failed",
            status_code=422,
        )

    total_matches = int(
        (
            await db.execute(
                select(func.count(SearchSessionMatch.id)).where(
                    SearchSessionMatch.search_session_id == session_row.id
                )
            )
        ).scalar_one()
        or 0
    )

    match_rows = list(
        (
            await db.execute(
                select(SearchSessionMatch)
                .where(SearchSessionMatch.search_session_id == session_row.id)
                .order_by(SearchSessionMatch.rank.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    now = datetime.now(UTC)
    max_exp = min(
        session_row.expires_at,
        now + timedelta(seconds=cfg.search_media_url_ttl_seconds),
    )
    # Ensure at least 1s timestamp margin cleanly if expiry > now
    url_expires_at = max_exp if max_exp > now else now + timedelta(seconds=1)

    items = [
        SearchMatchItemResponse(
            photo_id=row.photo_id,
            match_score=round(float(row.match_score), 6),
            matched_face_count=int(row.matched_face_count),
            thumbnail_url=sign_search_media_url(
                search_id=session_row.id,
                photo_id=row.photo_id,
                variant="thumbnail",
                expires_at=url_expires_at,
                settings=cfg,
            ),
            download_url=sign_search_media_url(
                search_id=session_row.id,
                photo_id=row.photo_id,
                variant="original",
                expires_at=url_expires_at,
                settings=cfg,
            ),
            url_expires_at=url_expires_at,
        )
        for row in match_rows
    ]

    index_status, index_notice = await _assess_event_index_status(db, event_id=event.id)

    return SearchResultsResponse(
        search_id=session_row.id,
        search_token=include_token_once,
        event_slug=event.public_slug,
        status=session_row.status,
        index_status=index_status,
        index_notice=index_notice,
        score_disclaimer=SCORE_DISCLAIMER,
        threshold_used=session_row.threshold_used,
        total_matches=total_matches,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total_matches,
        results=items,
    )


async def authorize_search_photo_fetch(
    db: AsyncSession,
    *,
    search_id: uuid.UUID,
    photo_id: uuid.UUID,
    variant: Literal["thumbnail", "original"],
    expires_ts: int,
    signature: str,
    registry: StorageRegistry,
    settings: Settings | None = None,
) -> tuple[bytes, str, str]:
    """Validate signed URL, session/event authorization, and match ownership before storage read."""
    cfg = settings or get_settings()
    verify_search_media_signature(
        search_id=search_id,
        photo_id=photo_id,
        variant=variant,
        expires_ts=expires_ts,
        signature=signature,
        settings=cfg,
    )

    session_row = await db.get(SearchSession, search_id)
    if session_row is None:
        raise AuthorizationError("Search session not found", error_code="search_session_expired")
    if session_row.status != "completed" or session_row.expires_at <= datetime.now(UTC):
        raise AuthorizationError(
            "Search session is expired or unavailable",
            error_code="search_session_expired",
        )

    event = await _validate_backing_token_still_active(db, session_row)

    matched = (
        await db.execute(
            select(SearchSessionMatch).where(
                SearchSessionMatch.search_session_id == session_row.id,
                SearchSessionMatch.event_id == event.id,
                SearchSessionMatch.photo_id == photo_id,
            )
        )
    ).scalar_one_or_none()
    if matched is None:
        raise AuthorizationError(
            "Requested photo is not part of this authorized search result set",
            error_code="photo_access_forbidden",
        )

    photo = await db.get(Photo, photo_id)
    if photo is None or photo.event_id != event.id or photo.upload_status not in {
        "uploaded",
        "verified",
    }:
        raise NotFoundError("Photo not found", error_code="photo_not_found")

    target_key = photo.thumbnail_storage_key if variant == "thumbnail" else photo.storage_key
    if not target_key:
        raise NotFoundError("Thumbnail not available", error_code="thumbnail_not_found")
    if extract_event_id_from_key(target_key) != event.id:
        raise AuthorizationError("Cross-event key access blocked", error_code="cross_event_key")

    backend = registry.get_backend(photo.storage_provider)
    try:
        content = backend.get(target_key)
    except NotFoundError as exc:
        raise StorageError(
            "Stored photo object could not be retrieved",
            error_code="storage_retrieval_failed",
            status_code=503,
        ) from exc

    mime = "image/webp" if variant == "thumbnail" else photo.mime_type
    filename = f"thumb_{photo.id}.webp" if variant == "thumbnail" else photo.original_filename
    return content, mime, filename
