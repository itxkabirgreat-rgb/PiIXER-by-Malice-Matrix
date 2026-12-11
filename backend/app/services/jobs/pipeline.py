"""Idempotent background AI indexing pipeline, retry/backoff policy, and stuck recovery."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    StorageError,
)
from app.core.logging import get_logger, log_event
from app.models.event import Event
from app.models.job import ProcessingJob, build_job_idempotency_key
from app.models.photo import Photo
from app.repositories.audit import record_audit_log
from app.repositories.faces import FaceRecordInput, persist_photo_faces_sync
from app.services.storage.factory import StorageRegistry
from app.services.storage.keys import extract_event_id_from_key
from app.services.vision import (
    DecompressionBombError,
    FaceAlignmentError,
    FaceDetectionError,
    FaceEmbeddingError,
    ImageDecodeError,
    ImageValidationError,
    ModelUnavailableError,
    ModelVerificationError,
    VisionModelManager,
    align_face,
    detect_faces,
    extract_face_embedding,
    get_vision_model_manager,
    managed_temp_dir,
    preprocess_image_bytes,
)

logger = get_logger(__name__)

TERMINAL_SUCCESS_STATUSES = frozenset(
    {"COMPLETED", "COMPLETED_NO_FACES", "PARTIALLY_COMPLETED"}
)


@dataclass(frozen=True, slots=True)
class JobExecutionResult:
    """Outcome summary returned by executing one photo indexing job."""

    photo_id: uuid.UUID
    job_id: uuid.UUID | None
    status: str
    outcome: str
    attempts: int = 0
    faces_detected: int = 0
    faces_rejected: int = 0
    error_code: str | None = None
    last_error: str | None = None
    retryable: bool = False
    should_retry: bool = False
    retry_countdown: int = 0


@dataclass(frozen=True, slots=True)
class RecoverySummary:
    """Counts produced by stuck-job detection and queued-job recovery."""

    stuck_reset_to_retrying: int
    stuck_marked_failed: int
    requeued_to_broker: int
    broker_dispatch_failures: int


def compute_retry_delay_seconds(
    attempt_number: int,
    *,
    base_seconds: int = 30,
    max_seconds: int = 900,
) -> int:
    """Compute capped exponential backoff delay in seconds for 1-indexed attempts."""
    exponent = max(0, attempt_number - 1)
    delay = base_seconds * (2**exponent)
    return int(min(max_seconds, delay))


def classify_processing_error(exc: Exception) -> tuple[str, str, bool]:
    """Map exceptions cleanly to `(error_code, safe_message, retryable)` without stack traces."""
    if isinstance(exc, ModelVerificationError | ModelUnavailableError):
        return (
            exc.error_code,
            "Computer vision inference models are currently unavailable",
            True,
        )
    if isinstance(exc, DecompressionBombError | ImageValidationError | ImageDecodeError):
        return (exc.error_code, exc.message, False)
    if isinstance(exc, FaceDetectionError):
        return (exc.error_code, exc.message, exc.retryable)
    if isinstance(exc, FaceAlignmentError):
        return (exc.error_code, exc.message, False)
    if isinstance(exc, FaceEmbeddingError):
        return (exc.error_code, exc.message, exc.retryable)
    if isinstance(exc, AuthorizationError):
        return (exc.error_code, exc.message, False)
    if isinstance(exc, StorageError):
        return (
            exc.error_code,
            "Storage retrieval failed while fetching original photo",
            True,
        )
    if isinstance(exc, NotFoundError):
        if exc.error_code in {"object_not_found", "storage_object_not_found"}:
            return (exc.error_code, exc.message, True)
        return (exc.error_code, exc.message, False)
    if isinstance(exc, SQLAlchemyError | OSError | TimeoutError | ConnectionError):
        return (
            "transient_backend_error",
            "Temporary database or storage I/O failure during photo processing",
            True,
        )
    return (
        "unexpected_processing_error",
        f"Photo processing failed ({exc.__class__.__name__})",
        True,
    )


def enqueue_photo_processing(
    photo_id: uuid.UUID,
    *,
    force_reprocess: bool = False,
    countdown: int | None = None,
    settings: Settings | None = None,
    celery_override: Any | None = None,
) -> str | None:
    """Enqueue photo processing on Celery broker; fail open if broker is offline (DB is source)."""
    cfg = settings or get_settings()
    if celery_override is not None:
        app_handle = celery_override
    else:
        from app.core.celery_app import celery_app as default_celery_app

        timeout = cfg.celery_broker_connect_timeout_seconds
        if cfg.celery_broker_url == default_celery_app.conf.broker_url:
            app_handle = default_celery_app
        else:
            from celery import Celery

            app_handle = Celery(
                "grabpic",
                broker=cfg.celery_broker_url,
                backend=cfg.celery_result_backend,
            )
            app_handle.conf.task_default_queue = "grabpic_phase2_jobs"
        app_handle.conf.broker_transport_options = {
            "socket_connect_timeout": timeout,
            "socket_timeout": timeout,
        }

    send_kwargs: dict[str, Any] = {
        "args": [str(photo_id)],
        "kwargs": {"force_reprocess": force_reprocess},
        "queue": "grabpic_phase2_jobs",
        "retry": False,
    }
    if countdown is not None and countdown > 0:
        send_kwargs["countdown"] = int(countdown)

    try:
        async_res = app_handle.send_task("grabpic.process_photo", **send_kwargs)
        return str(getattr(async_res, "id", "")) or None
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "Failed to publish photo task to Celery broker; DB job remains queued",
            photo_id=str(photo_id),
            error_type=exc.__class__.__name__,
        )
        return None


def ensure_processing_job_for_photo_sync(
    session: Session,
    *,
    photo_id: uuid.UUID,
    event_id: uuid.UUID,
    job_type: str = "face_index",
    max_attempts: int = 3,
) -> ProcessingJob:
    """Idempotently get or create the canonical ProcessingJob row for `(photo_id, job_type)`."""
    ikey = build_job_idempotency_key(job_type, photo_id)
    stmt = select(ProcessingJob).where(
        or_(
            ProcessingJob.idempotency_key == ikey,
            (ProcessingJob.photo_id == photo_id) & (ProcessingJob.job_type == job_type),
        )
    )
    existing = session.execute(stmt).scalar_one_or_none()
    if existing is not None:
        return existing

    job = ProcessingJob(
        photo_id=photo_id,
        event_id=event_id,
        job_type=job_type,
        idempotency_key=ikey,
        status="QUEUED",
        attempts=0,
        max_attempts=max_attempts,
    )
    try:
        with session.begin_nested():
            session.add(job)
            session.flush()
        return job
    except IntegrityError:
        fetched = session.execute(stmt).scalar_one()
        return fetched


def _claim_job_transaction(
    session: Session,
    *,
    photo_id: uuid.UUID,
    task_id: str | None,
    worker_name: str | None,
    force_reprocess: bool,
    cfg: Settings,
) -> tuple[ProcessingJob | None, Photo | None, JobExecutionResult | None]:
    """Acquire row lock on ProcessingJob/Photo, apply idempotency checks, and mark PROCESSING."""
    photo = session.execute(
        select(Photo).where(Photo.id == photo_id).with_for_update()
    ).scalar_one_or_none()
    if photo is None:
        return None, None, JobExecutionResult(
            photo_id=photo_id,
            job_id=None,
            status="FAILED",
            outcome="photo_not_found",
            error_code="photo_not_found",
            last_error="Photo record not found",
            retryable=False,
        )

    event = session.execute(select(Event).where(Event.id == photo.event_id)).scalar_one_or_none()
    if event is None:
        return None, photo, JobExecutionResult(
            photo_id=photo_id,
            job_id=None,
            status="FAILED",
            outcome="event_not_found",
            error_code="event_not_found",
            last_error="Parent event not found",
            retryable=False,
        )

    job = ensure_processing_job_for_photo_sync(
        session,
        photo_id=photo.id,
        event_id=photo.event_id,
        max_attempts=cfg.processing_job_max_attempts,
    )
    session.execute(
        select(ProcessingJob).where(ProcessingJob.id == job.id).with_for_update()
    )

    if not force_reprocess and job.status in TERMINAL_SUCCESS_STATUSES:
        session.commit()
        return job, photo, JobExecutionResult(
            photo_id=photo.id,
            job_id=job.id,
            status=job.status,
            outcome="idempotent_already_completed",
            attempts=job.attempts,
            faces_detected=job.faces_detected_count,
            faces_rejected=job.faces_rejected_count,
        )

    if (
        not force_reprocess
        and job.status == "FAILED"
        and (job.retryable is False or job.attempts >= job.max_attempts)
    ):
        session.commit()
        return job, photo, JobExecutionResult(
            photo_id=photo.id,
            job_id=job.id,
            status=job.status,
            outcome="terminal_already_failed",
            attempts=job.attempts,
            error_code=job.error_code,
            last_error=job.last_error,
            retryable=bool(job.retryable),
        )

    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(seconds=cfg.processing_stuck_timeout_seconds)
    last_hb = job.heartbeat_at or job.started_at or job.updated_at
    if (
        not force_reprocess
        and job.status == "PROCESSING"
        and task_id is not None
        and job.celery_task_id
        and job.celery_task_id != task_id
        and last_hb >= stale_cutoff
    ):
        session.commit()
        return job, photo, JobExecutionResult(
            photo_id=photo.id,
            job_id=job.id,
            status=job.status,
            outcome="duplicate_delivery_active_worker",
            attempts=job.attempts,
        )

    if photo.upload_status not in {"uploaded", "verified"}:
        job.status = "FAILED"
        job.error_code = "photo_not_verified"
        job.last_error = f"Photo upload_status '{photo.upload_status}' is not eligible for indexing"
        job.error_message = job.last_error
        job.retryable = False
        job.completed_at = now
        photo.processing_status = "FAILED"
        photo.processing_error_code = job.error_code
        photo.processing_error_message = job.last_error
        session.commit()
        return job, photo, JobExecutionResult(
            photo_id=photo.id,
            job_id=job.id,
            status="FAILED",
            outcome="ineligible_upload_status",
            attempts=job.attempts,
            error_code=job.error_code,
            last_error=job.last_error,
            retryable=False,
        )

    job.status = "PROCESSING"
    job.attempts += 1
    if job.started_at is None:
        job.started_at = now
    job.heartbeat_at = now
    if task_id:
        job.celery_task_id = task_id
    if worker_name:
        job.worker_name = worker_name
    job.next_retry_at = None
    photo.processing_status = "PROCESSING"
    session.commit()
    return job, photo, None


def _preserve_queued_on_degraded_worker(
    session: Session,
    *,
    job_id: uuid.UUID,
    photo_id: uuid.UUID,
    exc: ModelUnavailableError,
    cfg: Settings,
) -> JobExecutionResult:
    """Restore job & photo to QUEUED when model weights fail to load on a worker."""
    now = datetime.now(UTC)
    delay = compute_retry_delay_seconds(
        1,
        base_seconds=cfg.processing_retry_backoff_base_seconds,
        max_seconds=cfg.processing_retry_backoff_max_seconds,
    )
    job = session.get(ProcessingJob, job_id)
    photo = session.get(Photo, photo_id)
    attempts = 0
    if job is not None:
        job.attempts = max(0, job.attempts - 1)
        attempts = job.attempts
        job.status = "QUEUED"
        job.error_code = exc.error_code
        job.last_error = "Vision inference models unavailable; worker degraded"
        job.error_message = job.last_error
        job.retryable = True
        job.heartbeat_at = None
        job.next_retry_at = now + timedelta(seconds=delay)
    if photo is not None:
        photo.processing_status = "QUEUED"
        photo.processing_error_code = exc.error_code
        photo.processing_error_message = "Worker vision models unavailable"
    session.commit()
    return JobExecutionResult(
        photo_id=photo_id,
        job_id=job_id,
        status="QUEUED",
        outcome="worker_model_degraded",
        attempts=attempts,
        error_code=exc.error_code,
        last_error="Vision inference models unavailable; worker degraded",
        retryable=True,
        should_retry=True,
        retry_countdown=delay,
    )


def _record_job_failure(
    session: Session,
    *,
    job_id: uuid.UUID,
    photo_id: uuid.UUID,
    exc: Exception,
    cfg: Settings,
) -> JobExecutionResult:
    """Persist RETRYING vs terminal FAILED job state based on retryability & max_attempts."""
    error_code, safe_msg, retryable = classify_processing_error(exc)
    now = datetime.now(UTC)
    job = session.get(ProcessingJob, job_id)
    photo = session.get(Photo, photo_id)

    attempts = job.attempts if job is not None else 1
    max_attempts = job.max_attempts if job is not None else cfg.processing_job_max_attempts
    should_retry = retryable and attempts < max_attempts
    delay = (
        compute_retry_delay_seconds(
            attempts,
            base_seconds=cfg.processing_retry_backoff_base_seconds,
            max_seconds=cfg.processing_retry_backoff_max_seconds,
        )
        if should_retry
        else 0
    )
    final_status = "RETRYING" if should_retry else "FAILED"

    if job is not None:
        job.status = final_status
        job.retryable = retryable
        job.error_code = error_code
        job.last_error = safe_msg
        job.error_message = safe_msg
        job.heartbeat_at = None
        job.next_retry_at = (now + timedelta(seconds=delay)) if should_retry else None
        job.completed_at = None if should_retry else now
    if photo is not None:
        photo.processing_status = final_status
        photo.processing_error_code = error_code
        photo.processing_error_message = safe_msg
    session.commit()

    log_event(
        logger,
        logging.WARNING if should_retry else logging.ERROR,
        "Photo processing job failed",
        photo_id=str(photo_id),
        job_id=str(job_id),
        status=final_status,
        attempts=attempts,
        max_attempts=max_attempts,
        error_code=error_code,
        retryable=retryable,
        retry_countdown=delay,
    )
    return JobExecutionResult(
        photo_id=photo_id,
        job_id=job_id,
        status=final_status,
        outcome="scheduled_retry" if should_retry else "failed_terminal",
        attempts=attempts,
        error_code=error_code,
        last_error=safe_msg,
        retryable=retryable,
        should_retry=should_retry,
        retry_countdown=delay,
    )


def process_photo_job_sync(
    session_factory: sessionmaker[Session],
    *,
    photo_id: uuid.UUID,
    task_id: str | None = None,
    worker_name: str | None = None,
    force_reprocess: bool = False,
    storage_registry: StorageRegistry | None = None,
    model_manager: VisionModelManager | None = None,
    settings: Settings | None = None,
) -> JobExecutionResult:
    """Execute one idempotent photo indexing workflow end-to-end outside HTTP requests."""
    cfg = settings or get_settings()
    registry = storage_registry or StorageRegistry(cfg)
    manager = model_manager or get_vision_model_manager(cfg)

    with session_factory() as session:
        job, photo, early_result = _claim_job_transaction(
            session,
            photo_id=photo_id,
            task_id=task_id,
            worker_name=worker_name,
            force_reprocess=force_reprocess,
            cfg=cfg,
        )
        if early_result is not None or job is None or photo is None:
            return early_result  # type: ignore[return-value]
        job_id = job.id
        event_id = photo.event_id
        storage_provider = photo.storage_provider
        storage_key = photo.storage_key
        attempts = job.attempts

    # Verify model weights before running inference; degraded workers preserve QUEUED jobs.
    try:
        bundle = manager.ensure_loaded()
    except ModelUnavailableError as exc:
        with session_factory() as session:
            return _preserve_queued_on_degraded_worker(
                session, job_id=job_id, photo_id=photo_id, exc=exc, cfg=cfg
            )

    try:
        key_event_id = extract_event_id_from_key(storage_key)
        if key_event_id != event_id:
            raise AuthorizationError(
                "Storage key event mismatch detected during background indexing",
                error_code="cross_event_key",
            )

        backend = registry.get_backend(storage_provider)
        raw_bytes = backend.get(storage_key)

        with managed_temp_dir("grabpic_index_"):
            preprocessed = preprocess_image_bytes(raw_bytes, settings=cfg)
            detection = detect_faces(
                preprocessed,
                event_id=event_id,
                photo_id=photo_id,
                model_manager=manager,
                settings=cfg,
            )

            face_inputs: list[FaceRecordInput] = []
            partial_face_failures = 0
            for detected in detection.faces:
                try:
                    aligned = align_face(
                        preprocessed.bgr_image,
                        face_row=detected.raw_processed_row,
                        model_manager=manager,
                        settings=cfg,
                    )
                    emb = extract_face_embedding(
                        aligned,
                        model_manager=manager,
                        settings=cfg,
                    )
                    face_inputs.append(FaceRecordInput(detected=detected, embedding=emb))
                except ModelUnavailableError:
                    raise
                except FaceEmbeddingError as exc:
                    if exc.retryable:
                        raise
                    partial_face_failures += 1
                except FaceAlignmentError:
                    partial_face_failures += 1

        usable_count = len(face_inputs)
        rejected_count = detection.rejected_face_count + partial_face_failures
        if usable_count == 0:
            final_status = "COMPLETED_NO_FACES"
        elif rejected_count > 0:
            final_status = "PARTIALLY_COMPLETED"
        else:
            final_status = "COMPLETED"

        expected_dim = bundle.inspected_embedding_dimension
        now = datetime.now(UTC)
        with session_factory() as session:
            locked_photo = session.execute(
                select(Photo).where(Photo.id == photo_id).with_for_update()
            ).scalar_one()
            locked_job = session.execute(
                select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update()
            ).scalar_one()

            persist_photo_faces_sync(
                session,
                photo=locked_photo,
                face_inputs=face_inputs,
                expected_dimension=expected_dim,
            )
            locked_photo.processing_status = final_status
            locked_photo.faces_count = usable_count
            locked_photo.processing_error_code = None
            locked_photo.processing_error_message = None
            locked_photo.processed_at = now

            locked_job.status = final_status
            locked_job.faces_detected_count = usable_count
            locked_job.faces_rejected_count = rejected_count
            locked_job.error_code = None
            locked_job.last_error = None
            locked_job.error_message = None
            locked_job.retryable = None
            locked_job.next_retry_at = None
            locked_job.heartbeat_at = now
            locked_job.completed_at = now
            session.commit()

        log_event(
            logger,
            logging.INFO,
            "Photo background AI indexing completed",
            photo_id=str(photo_id),
            event_id=str(event_id),
            job_id=str(job_id),
            status=final_status,
            faces_detected=usable_count,
            faces_rejected=rejected_count,
        )
        return JobExecutionResult(
            photo_id=photo_id,
            job_id=job_id,
            status=final_status,
            outcome="processed",
            attempts=attempts,
            faces_detected=usable_count,
            faces_rejected=rejected_count,
        )

    except ModelUnavailableError as exc:
        with session_factory() as session:
            return _preserve_queued_on_degraded_worker(
                session, job_id=job_id, photo_id=photo_id, exc=exc, cfg=cfg
            )
    except Exception as exc:
        with session_factory() as session:
            return _record_job_failure(
                session, job_id=job_id, photo_id=photo_id, exc=exc, cfg=cfg
            )


def recover_stuck_and_pending_jobs_sync(
    session_factory: sessionmaker[Session],
    *,
    stuck_after_seconds: int | None = None,
    dispatch_to_broker: bool = True,
    limit: int = 200,
    settings: Settings | None = None,
    celery_override: Any | None = None,
) -> RecoverySummary:
    """Detect timed-out PROCESSING jobs, update DB state safely, and re-dispatch due jobs."""
    cfg = settings or get_settings()
    timeout_secs = (
        cfg.processing_stuck_timeout_seconds
        if stuck_after_seconds is None
        else stuck_after_seconds
    )
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=timeout_secs)

    stuck_retrying = 0
    stuck_failed = 0
    requeued = 0
    dispatch_failures = 0

    with session_factory() as session:
        stuck_jobs = (
            session.execute(
                select(ProcessingJob)
                .where(
                    ProcessingJob.status == "PROCESSING",
                    func.coalesce(
                        ProcessingJob.heartbeat_at,
                        ProcessingJob.started_at,
                        ProcessingJob.updated_at,
                    )
                    < cutoff,
                )
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            .scalars()
            .all()
        )
        for job in stuck_jobs:
            photo = session.get(Photo, job.photo_id)
            if job.attempts < job.max_attempts:
                job.status = "RETRYING"
                job.retryable = True
                job.error_code = "worker_stuck_timeout"
                job.last_error = "Worker heartbeat timed out; recovered for retry"
                job.error_message = job.last_error
                job.heartbeat_at = None
                job.next_retry_at = now
                if photo is not None:
                    photo.processing_status = "RETRYING"
                    photo.processing_error_code = job.error_code
                    photo.processing_error_message = job.last_error
                stuck_retrying += 1
            else:
                job.status = "FAILED"
                job.retryable = False
                job.error_code = "worker_stuck_timeout"
                job.last_error = "Worker heartbeat timed out at max retry limit"
                job.error_message = job.last_error
                job.heartbeat_at = None
                job.next_retry_at = None
                job.completed_at = now
                if photo is not None:
                    photo.processing_status = "FAILED"
                    photo.processing_error_code = job.error_code
                    photo.processing_error_message = job.last_error
                stuck_failed += 1
        session.commit()

        due_photo_ids: list[uuid.UUID] = []
        if dispatch_to_broker:
            due_jobs = (
                session.execute(
                    select(ProcessingJob)
                    .where(
                        ProcessingJob.status.in_(["QUEUED", "RETRYING"]),
                        or_(
                            ProcessingJob.next_retry_at.is_(None),
                            ProcessingJob.next_retry_at <= now,
                        ),
                    )
                    .order_by(ProcessingJob.queued_at.asc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            due_photo_ids = [j.photo_id for j in due_jobs]

    for pid in due_photo_ids:
        tid = enqueue_photo_processing(
            pid,
            force_reprocess=False,
            settings=cfg,
            celery_override=celery_override,
        )
        if tid is not None:
            requeued += 1
        else:
            dispatch_failures += 1

    return RecoverySummary(
        stuck_reset_to_retrying=stuck_retrying,
        stuck_marked_failed=stuck_failed,
        requeued_to_broker=requeued,
        broker_dispatch_failures=dispatch_failures,
    )


async def list_event_processing_jobs_async(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    status_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ProcessingJob], int]:
    """Return paginated persistent ProcessingJob records for one event."""
    filters: list[Any] = [ProcessingJob.event_id == event_id]
    if status_filter is not None:
        filters.append(ProcessingJob.status == status_filter)

    total = int(
        (await db.execute(select(func.count(ProcessingJob.id)).where(*filters))).scalar_one()
        or 0
    )
    stmt = (
        select(ProcessingJob)
        .where(*filters)
        .order_by(ProcessingJob.updated_at.desc(), ProcessingJob.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return rows, total


async def manual_retry_photo_async(
    db: AsyncSession,
    *,
    photo: Photo,
    actor_id: uuid.UUID,
    settings: Settings | None = None,
    celery_override: Any | None = None,
) -> tuple[ProcessingJob, bool]:
    """Reset photo job state atomically to QUEUED and re-enqueue for background execution."""
    cfg = settings or get_settings()
    if photo.upload_status not in {"uploaded", "verified"}:
        raise ConflictError(
            "Only verified uploaded photos can be queued for processing retry",
            error_code="photo_not_retryable_upload_state",
        )

    stmt = (
        select(ProcessingJob)
        .where(
            ProcessingJob.photo_id == photo.id,
            ProcessingJob.job_type == "face_index",
        )
        .with_for_update()
    )
    job = (await db.execute(stmt)).scalar_one_or_none()
    now = datetime.now(UTC)

    if job is None:
        job = ProcessingJob(
            photo_id=photo.id,
            event_id=photo.event_id,
            job_type="face_index",
            idempotency_key=build_job_idempotency_key("face_index", photo.id),
            status="QUEUED",
            attempts=0,
            max_attempts=cfg.processing_job_max_attempts,
            queued_at=now,
        )
        db.add(job)
    else:
        job.status = "QUEUED"
        job.attempts = 0
        job.max_attempts = cfg.processing_job_max_attempts
        job.celery_task_id = None
        job.worker_name = None
        job.retryable = None
        job.error_code = None
        job.last_error = None
        job.error_message = None
        job.queued_at = now
        job.started_at = None
        job.heartbeat_at = None
        job.next_retry_at = None
        job.completed_at = None

    photo.processing_status = "QUEUED"
    photo.processing_error_code = None
    photo.processing_error_message = None

    await record_audit_log(
        db,
        actor_id=actor_id,
        event_id=photo.event_id,
        action="photo_processing_manual_retry",
        metadata={"photo_id": str(photo.id), "job_id": str(job.id)},
    )
    await db.commit()
    await db.refresh(job)

    task_id = enqueue_photo_processing(
        photo.id,
        force_reprocess=True,
        settings=cfg,
        celery_override=celery_override,
    )
    return job, task_id is not None


async def manual_retry_event_failed_async(
    db: AsyncSession,
    *,
    event_id: uuid.UUID,
    actor_id: uuid.UUID,
    include_no_faces: bool = False,
    settings: Settings | None = None,
    celery_override: Any | None = None,
) -> tuple[int, int]:
    """Reset failed (and optionally no-face) photos in an event to QUEUED and re-enqueue."""
    cfg = settings or get_settings()
    target_statuses = ["FAILED", "RETRYING"]
    if include_no_faces:
        target_statuses.append("COMPLETED_NO_FACES")

    stmt = select(Photo).where(
        Photo.event_id == event_id,
        Photo.upload_status.in_(["uploaded", "verified"]),
        Photo.processing_status.in_(target_statuses),
    )
    photos = list((await db.execute(stmt)).scalars().all())
    requeued_count = 0
    enqueued_to_broker = 0
    for photo in photos:
        _job, pushed = await manual_retry_photo_async(
            db,
            photo=photo,
            actor_id=actor_id,
            settings=cfg,
            celery_override=celery_override,
        )
        requeued_count += 1
        if pushed:
            enqueued_to_broker += 1
    return requeued_count, enqueued_to_broker
