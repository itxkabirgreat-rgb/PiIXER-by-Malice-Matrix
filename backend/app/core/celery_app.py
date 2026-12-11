"""Celery application configuration for Phase 2 background photo processing."""

from __future__ import annotations

from celery import Celery

from app.core.config import get_settings


def create_celery_app() -> Celery:
    """Configure Celery application with Postgres-backed state and at-least-once delivery."""
    settings = get_settings()
    celery = Celery(
        "grabpic",
        broker=settings.celery_broker_url,
        backend=settings.celery_result_backend,
        include=["app.tasks.photo_processing"],
    )
    celery.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_default_queue="grabpic_phase2_jobs",
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        worker_hijack_root_logger=False,
        broker_connection_retry_on_startup=True,
        beat_schedule={
            "recover-processing-and-clean-search-data-every-minute": {
                "task": "grabpic.recover_stale_jobs",
                "schedule": 60.0,
            },
        },
    )
    return celery


celery_app = create_celery_app()
