# GRABPIC Phase 2 — AI Background Processing Pipeline (Part 2)

## 1. Architecture Overview
Photo indexing runs asynchronously outside HTTP request/response lifecycles using Celery (`5.7.0`), Redis (`8.12.2`) as broker/result transport, and PostgreSQL (`17.12` + `pgvector 1.0.0`) as the durable system of record.

```
Upload / Cloud Complete API
  ├── 1. Store original + thumbnail via Phase 1 StorageBackend (`local` or `s3`)
  ├── 2. Persist Photo (`processing_status='QUEUED'`) + ProcessingJob (`idempotency_key='face_index:<photo_id>'`)
  └── 3. Non-blocking publish to Celery queue `grabpic_phase2_jobs` (`grabpic.process_photo`)
           │ (if broker offline, DB row remains `QUEUED` for recovery dispatch)
           ▼
Celery Worker Process (`app.tasks.photo_processing`)
  ├── Boot hook (`@worker_process_init`): loads YuNet + SFace once via `VisionModelManager.ensure_loaded()`
  │     (on load failure: marks worker `degraded=True`; preserves jobs as `QUEUED`; never marks photos processed)
  ├── 4. Row-lock claim (`SELECT ... FOR UPDATE`): idempotent skip if already completed or terminal FAILED
  ├── 5. Set `status='PROCESSING'`, `attempts += 1`, stamp `started_at`, `heartbeat_at`, `celery_task_id` & commit
  ├── 6. Retrieve original bytes via Phase 1 `StorageRegistry` (`local` or `s3`), verify `event_id` key prefix
  ├── 7. Inside `managed_temp_dir("grabpic_index_")`: preprocess -> detect all faces -> align -> SFace embed
  ├── 8. Atomic DB commit transaction:
  │     ├── Delete prior `faces` rows for `photo_id` + insert deterministic validated `Face` rows
  │     ├── Update `Photo` (`processing_status`, `faces_count`, `processed_at`)
  │     └── Update `ProcessingJob` (`status`, `faces_detected_count`, `faces_rejected_count`, `completed_at`)
  └── 9. Failure handler (`RETRYING` with exponential backoff vs terminal `FAILED` if non-retryable/exhausted)
```

## 2. Database Schema & Alembic Migration (`0002_phase2_faces_and_jobs`)
- Extended Phase 1 cleanly without recreating existing tables (`down_revision = "0001_initial_phase1_schema"`).
- **Added `faces` table (`backend/app/models/face.py`):**
  - Keys & identity: `id`, `event_id` (`ON DELETE CASCADE`), `photo_id` (`ON DELETE CASCADE`), `face_index`, `face_key` (SHA-256 digest of photo + index + box + model checksum + preprocessing version), unique constraints `uq_faces_photo_face_key` and `uq_faces_photo_face_index`.
  - Geometry & metadata: `bbox_x`, `bbox_y`, `bbox_width`, `bbox_height`, `landmarks` (`JSONB`), `detection_score`, `quality_metadata` (`JSONB`).
  - Vector & provenance: `embedding` (`Vector(128)`), `embedding_dimension`, `detection_model`, `detection_model_version`, `model_family`, `model_version`, `model_checksum`, `preprocessing_version`, `normalization`, `detected_at`, `created_at`.
  - Indexes: `ix_faces_event_id`, `ix_faces_photo_id`, `ix_faces_event_model_compat`.
- **Extended `photos` table (`backend/app/models/photo.py`):**
  - Updated `ck_photos_valid_photo_processing_status` to allow `PENDING`, `QUEUED`, `PROCESSING`, `COMPLETED`, `COMPLETED_NO_FACES`, `PARTIALLY_COMPLETED`, `FAILED`, `RETRYING`.
  - Added `faces_count`, `processing_error_code`, `processing_error_message`, `processed_at`.
- **Extended `processing_jobs` table (`backend/app/models/job.py`):**
  - Added `idempotency_key` (`uq_processing_jobs_idempotency_key`), `uq_processing_jobs_photo_job_type`, `max_attempts`, `celery_task_id`, `worker_name`, `retryable`, `error_code`, `last_error`, `faces_detected_count`, `faces_rejected_count`, `heartbeat_at`, `next_retry_at`.
  - Updated `ck_processing_jobs_valid_processing_job_status` to support `PENDING`, `QUEUED`, `PROCESSING`, `COMPLETED`, `COMPLETED_NO_FACES`, `PARTIALLY_COMPLETED`, `FAILED`, `RETRYING`, `CANCELLED`.

## 3. Celery & Redis Configuration (`backend/app/core/celery_app.py`)
- Queue: `grabpic_phase2_jobs`
- Reliability flags: `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, `broker_connection_retry_on_startup=True`.
- Configurable policy (`backend/app/core/config.py`):
  - `CELERY_AUTO_ENQUEUE_ON_UPLOAD=true`
  - `CELERY_BROKER_CONNECT_TIMEOUT_SECONDS=1.0`
  - `PROCESSING_JOB_MAX_ATTEMPTS=3`
  - `PROCESSING_RETRY_BACKOFF_BASE_SECONDS=30`
  - `PROCESSING_RETRY_BACKOFF_MAX_SECONDS=900`
  - `PROCESSING_STUCK_TIMEOUT_SECONDS=300`
- Synchronous DB sessions for Celery workers: `get_sync_engine()` / `get_sync_session_factory()` in `backend/app/core/database.py` using `psycopg` v3 cleanly across platforms.
- **Worker Startup Command (Windows dev):**
  - From `backend/`: `.venv\Scripts\celery.exe -A app.core.celery_app:celery_app worker -Q grabpic_phase2_jobs --pool=solo -l info`
- **Worker Startup Command (Linux / prefork container):**
  - From `backend/`: `celery -A app.core.celery_app:celery_app worker -Q grabpic_phase2_jobs --concurrency=2 -l info`

## 4. Reliability, Retryability, Crash & Stuck-Job Recovery
- **Idempotency:** Canonical `idempotency_key` (`face_index:<photo_id>`) + DB unique constraints prevent duplicate jobs on repeat enqueueing; `_claim_job_transaction` skips terminal/active duplicate deliveries; `persist_photo_faces_sync` atomically clears prior rows for `photo_id` and inserts fresh deterministic `Face` rows in one DB transaction so a crash before commit leaves 0 duplicates and a crash after face insert followed by stuck recovery still converges to the exact face set.
- **Retry Classification (`classify_processing_error`):**
  - *Non-retryable (`FAILED` on attempt 1):* `ImageDecodeError`, `ImageValidationError`, `DecompressionBombError`, `FaceAlignmentError`, `AuthorizationError`, `NotFoundError` (except missing object storage keys).
  - *Retryable (`RETRYING` with `min(max_backoff, base * 2**(attempt-1))` up to `max_attempts`):* `StorageError`, `object_not_found`, transient `SQLAlchemyError` / network / OS I/O errors, runtime retryable inference failures.
  - *Degraded Model (`ModelUnavailableError` / `ModelVerificationError`):* Worker sets `is_degraded=True`, restores `ProcessingJob` and `Photo` back to `QUEUED` without burning `attempts` or marking photos processed, and schedules delayed retry.
- **Stuck-Job Recovery (`recover_stuck_and_pending_jobs_sync` / `grabpic.recover_stale_jobs`):** Scans `PROCESSING` jobs with `COALESCE(heartbeat_at, started_at, updated_at) < cutoff`; resets eligible jobs to `RETRYING` (or `FAILED` if `attempts >= max_attempts`) and optionally dispatches due `QUEUED`/`RETRYING` jobs back onto Celery after Redis/worker recovery.
- **Partial & No-Face Handling:**
  - `COMPLETED_NO_FACES`: zero usable faces detected/aligned; original object remains preserved in storage.
  - `PARTIALLY_COMPLETED`: at least one valid aligned face embedding persisted alongside one or more quality/alignment rejections recorded in `faces_rejected_count`.

## 5. Organizer Processing & Progress APIs (`backend/app/api/processing.py`)
All routes require organizer authentication and `get_owned_event` / `get_owned_photo` checks (plus CSRF + Origin checks on mutations) and **never** expose raw embeddings or fabricated percentages:
- `GET /api/events/{event_id}/processing-status` — real DB counts (`total_photos`, `pending`, `queued`, `processing`, `retrying`, `completed`, `completed_no_faces`, `partially_completed`, `failed`, `total_detected_faces`, `total_rejected_faces`) plus `worker_vision_health`.
- `GET /api/events/{event_id}/processing-jobs` — paginated persistent `ProcessingJob` records with optional `status` filter.
- `GET /api/photos/{photo_id}/processing-status` — photo status, canonical job metadata, and safe non-vector face summaries.
- `POST /api/photos/{photo_id}/retry` — manual single-photo retry resetting `attempts=0` and re-enqueueing Celery.
- `POST /api/events/{event_id}/processing-jobs/retry-failed` — batch retry of failed/retrying event photos (with optional `include_no_faces=true`).
- `GET /api/events/{event_id}/face-statistics` — aggregate detected-face metrics and model provenance grouped across event faces.

## Part 4 runtime wiring

The Compose stack includes a dedicated Celery worker and a Celery Beat scheduler. The worker consumes grabpic_phase2_jobs at concurrency 2 by default. Beat sends grabpic.recover_stale_jobs every 60 seconds; that task resets stale jobs, dispatches due work, and performs expired-search/temp-directory cleanup. Run exactly one Beat scheduler.

Before building from a clean checkout, run python backend/scripts/download_vision_models.py. The script fetches the pinned upstream artifacts and rejects size or SHA-256 mismatches. Real worker concurrency and recovery behavior remain subject to the Part 4 gate results.
