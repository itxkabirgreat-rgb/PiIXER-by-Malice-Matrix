# GRABPIC — Phase 1 to Phase 2 Handoff Guide

This document describes the verified Phase 1 foundation in `c:\Pixer` and exact integration points for Phase 2 (face detection, ArcFace/InsightFace embedding generation, pgvector indexing, Celery worker execution, and attendee selfie search).

---

## 1. Implemented Services (`backend/app/services/`)

| Module | Class / Functions | Responsibility |
|--------|-------------------|----------------|
| `services/auth/passwords.py` | `hash_password`, `verify_password`, `validate_password_strength` | Argon2id password hashing and complexity rules |
| `services/auth/sessions.py` | `create_user_session`, `resolve_user_session`, `verify_csrf_tokens`, `revoke_session_by_token` | Opaque SHA-256 hashed DB sessions and constant-time CSRF checks |
| `services/storage/base.py` | `StorageBackend` | Abstract contract (`health_check`, `save`, `get`, `delete`, `exists`, `get_metadata`, `generate_upload_url`, `generate_download_url`, `calculate_usage`) |
| `services/storage/local.py` | `LocalStorageBackend` | Cross-platform `pathlib`-safe local filesystem backend under `GRABPIC_LOCAL_STORAGE_PATH` |
| `services/storage/s3.py` | `S3CompatibleStorageBackend` | Private S3-compatible / Cloudflare R2 backend via `boto3` with presigned URLs & retries |
| `services/storage/factory.py` | `StorageRegistry` | Central factory resolving `"local"` and `"s3"` without hardcoding |
| `services/events/service.py` | `create_event`, `list_organizer_events`, `get_owned_event`, `update_event`, `delete_event_safely` | Event lifecycle, ownership isolation, provider lock, and outbox deletion |
| `services/qr/service.py` | `issue_event_access_token`, `rotate_event_qr_token`, `resolve_public_event_by_token`, `render_qr_png`, `render_qr_svg` | 256-bit event tokens, SHA-256 verification, AEAD storage wrapping, and PNG/SVG QR generation |
| `services/photos/validator.py` | `validate_and_prepare_image`, `generate_webp_thumbnail`, `sanitize_original_filename` | Pillow bitstream/dimension/bomb validation, EXIF safety, SHA-256, and WebP thumbnails |
| `services/photos/service.py` | `upload_photos_batch`, `presign_cloud_photo_upload`, `complete_cloud_photo_upload`, `fetch_photo_bytes`, `delete_photo_safely` | Transactional bulk ingestion, per-event dedup, orphan cleanup, and retrieval |

---

## 2. Existing API Endpoints

- **Health:** `GET /health`, `GET /api/internal/health`
- **Auth:** `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- **Events:** `POST /api/events`, `GET /api/events`, `GET /api/events/{event_id}`, `PATCH /api/events/{event_id}`, `DELETE /api/events/{event_id}`
- **Storage:** `GET /api/storage/providers`, `GET /api/storage/health`, `GET /api/storage/usage`, `POST /api/storage/validate`
- **Photos & Batches:** `POST /api/events/{event_id}/photos`, `POST /api/events/{event_id}/photos/presign`, `POST /api/events/{event_id}/photos/complete`, `GET /api/events/{event_id}/photos`, `GET /api/photos/{photo_id}`, `DELETE /api/photos/{photo_id}`, `GET /api/uploads/batches`
- **QR & Public Stub:** `GET /api/events/{event_id}/qr`, `POST /api/events/{event_id}/qr/regenerate`, `GET /api/public/events/{token}`

---

## 3. How Events & Photos Are Stored and Retrieved

1. **Event Storage Assignment:** Every `events` row stores `storage_provider` (`"local"` or `"s3"`) and `storage_locked`. After the first verified upload, `storage_locked` becomes `True`.
2. **Object Keys:**
   - Original: `events/{event_id}/originals/{photo_id}.{ext}`
   - Thumbnail: `events/{event_id}/thumbnails/{photo_id}.webp`
3. **Database Metadata:** Every `photos` row stores `storage_provider`, `storage_key`, `thumbnail_storage_key`, `file_hash` (SHA-256 hex), `mime_type`, `file_size`, `width`, `height`, `upload_status`, `processing_status`, and `capture_timestamp`.
4. **Retrieving Photos in Phase 2 Workers:**
   Always read `photo.storage_provider` and `photo.storage_key` from the `photos` row, then resolve the backend dynamically:
   ```python
   registry = StorageRegistry(settings)
   backend = registry.get_backend(photo.storage_provider)
   image_bytes = backend.get(photo.storage_key)
   ```
   Never assume all photos reside in Local Storage or S3.

---

## 4. Photo Lifecycle & Phase 2 AI Attachment Point

1. In Phase 1, every successfully verified upload creates:
   - `photos` row with `upload_status = 'verified'` and `processing_status = 'QUEUED'`
   - `processing_jobs` row with `job_type = 'face_index'` and `status = 'QUEUED'`
2. **Celery Configuration Ready:** `backend/app/core/celery_app.py` already configures `celery_app` pointing to `CELERY_BROKER_URL` (`redis://.../1`) and `CELERY_RESULT_BACKEND` (`redis://.../2`) on queue `grabpic_phase2_jobs`.
3. **Where Phase 2 Attaches:**
   - Enqueue a Celery task right after transaction commit in `upload_photos_batch` / `complete_cloud_photo_upload` (passing `photo_id`, `event_id`, `job_id`), plus a periodic sweeper querying `processing_jobs WHERE status = 'QUEUED'`.
   - Worker transitions `processing_jobs.status`: `QUEUED -> RUNNING -> SUCCEEDED | FAILED`, and updates `photos.processing_status` (`QUEUED -> PROCESSING -> COMPLETED | FAILED`).

---

## 5. Models & Schema Still Needed in Phase 2

`pgvector` extension (`vector` v1.0.0) and `pgvector` Python package are already installed and enabled in PostgreSQL. Phase 2 should add a new Alembic migration (`0002_face_embeddings.py`) introducing:
- **`face_detections` / `face_embeddings` table**:
  - `id` (UUID PK)
  - `photo_id` (FK -> `photos.id` ON DELETE CASCADE, indexed)
  - `event_id` (FK -> `events.id` ON DELETE CASCADE, indexed for fast event-scoped vector filtering)
  - `embedding` (`Vector(512)` via `pgvector.sqlalchemy.Vector`)
  - `bbox_json` (`JSONB` bounding box coordinates)
  - `confidence` (`Float`)
  - `detector_model` (`String`, e.g., insightface/retinaface version)
  - `created_at` (`TIMESTAMPTZ`)
  - HNSW or IVFFlat cosine index scoped/partitioned or filtered by `event_id`.
- **Attendee Search UI & Selfie Matching Routes:**
  - Replace the Phase 1 stub in `frontend/app/e/[token]/page.tsx` and extend `backend/app/api/public.py` with ephemeral in-memory selfie embedding search (never persisting raw selfie images or logging raw embeddings).

---

## 6. Startup Commands

- **Docker Compose:** `docker compose up -d --build`
- **Windows Native Services:** `powershell -ExecutionPolicy Bypass -File .\scripts\dev-services.ps1 -Action start`
- **Backend API:** `cd backend && .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000` (or `uvicorn app.main:app` in Linux/venv)
- **Frontend UI:** `cd frontend && npm.cmd run dev` (or `npm run dev`)
