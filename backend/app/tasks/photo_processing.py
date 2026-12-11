"""Celery worker tasks and process lifecycle hooks for Phase 2 AI indexing."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from celery.signals import worker_process_init

from app.core.celery_app import celery_app
from app.core.config import get_settings
from app.core.database import get_sync_session_factory
from app.core.logging import configure_logging, get_logger, log_event
from app.services.jobs.pipeline import (
    process_photo_job_sync,
    recover_stuck_and_pending_jobs_sync,
)
from app.services.search.service import cleanup_stale_temp_selfies_and_sessions_sync
from app.services.vision import ModelUnavailableError, get_vision_model_manager

logger = get_logger(__name__)


@worker_process_init.connect
def _init_vision_models_on_worker_boot(**_kwargs: Any) -> None:
    """Load YuNet + SFace once per Celery worker process; mark degraded cleanly on error."""
    settings = get_settings()
    configure_logging(settings.log_level)
    manager = get_vision_model_manager(settings)
    try:
        manager.ensure_loaded()
    except ModelUnavailableError as exc:
        log_event(
            logger,
            logging.ERROR,
            "Celery worker vision model preload failed; worker starting degraded",
            error_code=exc.error_code,
        )


@celery_app.task(bind=True, name="grabpic.process_photo")
def process_photo_task(
    self: Any,
    photo_id: str,
    force_reprocess: bool = False,
) -> dict[str, Any]:
    """Execute idempotent photo processing workflow (detect -> align -> embed -> persist)."""
    parsed_id = uuid.UUID(photo_id)
    settings = get_settings()
    req = getattr(self, "request", None)
    task_id = getattr(req, "id", None)
    worker_name = getattr(req, "hostname", None) or "celery_worker"

    result = process_photo_job_sync(
        get_sync_session_factory(),
        photo_id=parsed_id,
        task_id=str(task_id) if task_id else None,
        worker_name=str(worker_name),
        force_reprocess=force_reprocess,
        settings=settings,
    )

    if result.should_retry and getattr(self, "retry", None) is not None:
        raise self.retry(
            countdown=max(1, result.retry_countdown),
            exc=RuntimeError(result.last_error or result.error_code or "Retry requested"),
            max_retries=settings.processing_job_max_attempts,
        )

    return {
        "photo_id": str(result.photo_id),
        "job_id": str(result.job_id) if result.job_id else None,
        "status": result.status,
        "outcome": result.outcome,
        "attempts": result.attempts,
        "faces_detected": result.faces_detected,
        "faces_rejected": result.faces_rejected,
        "error_code": result.error_code,
    }


@celery_app.task(name="grabpic.recover_stale_jobs")
def recover_stale_jobs_task(
    stuck_after_seconds: int | None = None,
    dispatch_to_broker: bool = True,
) -> dict[str, int]:
    """Recover stuck PROCESSING jobs and re-dispatch due QUEUED/RETRYING jobs from DB."""
    settings = get_settings()
    session_factory = get_sync_session_factory()
    summary = recover_stuck_and_pending_jobs_sync(
        session_factory,
        stuck_after_seconds=stuck_after_seconds,
        dispatch_to_broker=dispatch_to_broker,
        settings=settings,
    )
    with session_factory() as session:
        privacy_summary = cleanup_stale_temp_selfies_and_sessions_sync(
            session,
            settings=settings,
        )
    return {
        "stuck_reset_to_retrying": summary.stuck_reset_to_retrying,
        "stuck_marked_failed": summary.stuck_marked_failed,
        "requeued_to_broker": summary.requeued_to_broker,
        "broker_dispatch_failures": summary.broker_dispatch_failures,
        **privacy_summary,
    }


@celery_app.task(name="grabpic.cleanup_search_privacy")
def cleanup_search_privacy_task() -> dict[str, int]:
    """Run stale temporary selfie directory cleanup and expired SearchSession purging."""
    settings = get_settings()
    session_factory = get_sync_session_factory()
    with session_factory() as session:
        return cleanup_stale_temp_selfies_and_sessions_sync(session, settings=settings)
