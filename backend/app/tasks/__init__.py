"""Celery background tasks package."""

from app.tasks.photo_processing import process_photo_task, recover_stale_jobs_task

__all__ = ["process_photo_task", "recover_stale_jobs_task"]
