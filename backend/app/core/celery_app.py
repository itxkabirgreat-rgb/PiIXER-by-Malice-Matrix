"""Celery application configuration scaffolded for Phase 2 AI processing."""

from __future__ import annotations

from celery import Celery

from app.core.config import get_settings


def create_celery_app() -> Celery:
    settings = get_settings()
    celery = Celery(
        "grabpic",
        broker=settings.celery_broker_url,
        backend=settings.celery_result_backend,
    )
    celery.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_default_queue="grabpic_phase2_jobs",
        task_acks_late=True,
        worker_prefetch_multiplier=1,
    )
    return celery


celery_app = create_celery_app()
