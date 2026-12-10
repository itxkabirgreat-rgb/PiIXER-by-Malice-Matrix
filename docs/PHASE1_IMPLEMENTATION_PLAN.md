# GRABPIC — Phase 1 Implementation Plan

## Implementation Sequence

1. **Environment Inspection & Local Service Provisioning**
   - Inspect OS, runtimes, packages, and virtualization capabilities.
   - Install `uv` and provision user-space PostgreSQL 17.12 + `pgvector` 1.0.0, Redis, and Nginx for local non-Docker execution alongside complete Docker/Compose manifests.
   - Initialize Git repository and `.gitignore`.

2. **Foundation, Configuration & Docker Infrastructure**
   - Configure centralized Pydantic `Settings` with startup validation (DB, Redis, `SECRET_KEY`, `PUBLIC_BASE_URL`, `GRABPIC_LOCAL_STORAGE_PATH`, S3/R2 config, size/dimension limits).
   - Configure structured JSON logging with request ID correlation and secret redaction.
   - Create `docker-compose.yml`, `infrastructure/docker/backend.Dockerfile`, `infrastructure/docker/frontend.Dockerfile`, `infrastructure/nginx/nginx.conf`, and `.env.example`.
   - Implement `GET /health` and restricted `GET /api/internal/health` (or `/api/storage/health`).

3. **Database Engine & Migrations (PostgreSQL + pgvector)**
   - Implement SQLAlchemy 2.x async/sync database configuration (using `psycopg` v3 async + sync driver for clean Alembic and FastAPI integration).
   - Define ORM models: `users`, `user_sessions`, `events`, `event_access_tokens`, `photos`, `upload_batches`, `upload_batch_items`, `processing_jobs`, `storage_deletion_tasks`, `audit_logs`.
   - Configure Alembic and author initial migration enabling `vector` extension and creating all tables, indexes, and partial unique constraints.

4. **Organizer Authentication & Authorization**
   - Implement Argon2id password policy & hashing (`app/services/auth/passwords.py`).
   - Implement DB-backed opaque session tokens, expiration, revocation, `HttpOnly`/`SameSite`/`Secure` cookies, and CSRF protection (`app/services/auth/sessions.py`).
   - Implement `/api/auth/register`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/me`.
   - Write and verify all 20 authentication & RBAC security test cases.

5. **Dual Storage Subsystem**
   - Implement `StorageBackend` abstract interface (`app/services/storage/base.py`).
   - Implement `LocalStorageBackend` with cross-platform `pathlib` safety, symlink checks, traversal blocking, and atomic writes (`app/services/storage/local.py`).
   - Implement `S3CompatibleStorageBackend` with `boto3`, private bucket validation, presigned single-object PUT/GET, retries, metadata checks, and cost/quota tracking (`app/services/storage/s3.py`).
   - Implement `StorageRegistry` factory and storage routes (`/api/storage/providers`, `/api/storage/health`, `/api/storage/usage`, `/api/storage/validate`).
   - Write reusable storage contract test suite and run against both `LocalStorageBackend` and `S3CompatibleStorageBackend` (using `moto` HTTP S3 server).

6. **Event Management & Dynamic QR Generation**
   - Implement Event CRUD + status activation/deactivation + provider locking + safe storage-first deletion with `storage_deletion_tasks` retry tracking.
   - Implement high-entropy token generation, AEAD wrapping, SHA-256 verification, PNG/SVG QR rendering (`qrcode`), and rotation/revocation (`/api/events/{id}/qr`, `/api/events/{id}/qr/regenerate`, plus public token verification endpoint `/api/public/events/{token}`).
   - Verify all 15 QR test cases using real QR decoding (`zxing-cpp` and `cv2.QRCodeDetector`).

7. **Bulk Photo Upload & Retrieval Pipeline**
   - Implement Pillow + OpenCV validation, decompression bomb guards, magic-byte inspection, EXIF orientation correction, SHA-256 hashing, per-event deduplication, WebP thumbnail generation, and atomic transaction + compensating cleanup.
   - Support server-routed multipart bulk upload (`POST /api/events/{event_id}/photos`) AND optional presigned direct-to-S3 upload initiation + completion verification (`/api/events/{event_id}/photos/presign`, `/api/events/{event_id}/photos/complete`) so large cloud files need not traverse the API server when R2/S3 is configured.
   - Implement photo listing (paginated), photo retrieval/thumbnail download (consulting record's `storage_provider`), upload batch history, and safe photo deletion.
   - Verify all 35 upload test cases.

8. **Next.js Frontend Application**
   - Initialize Next.js (App Router, TypeScript, Tailwind CSS) with accessible UI primitives, Lucide icons, React Hook Form, and Zod validation.
   - Build dark graphite / deep navy theme with restrained blue/violet accents.
   - Build pages: Landing (`/`), Login (`/login`), Register (`/register`), Dashboard (`/dashboard`), Events (`/events`, `/events/new`, `/events/[id]`, `/events/[id]/settings`, `/events/[id]/qr`, `/events/[id]/upload`), Storage Management (`/storage`), Upload History (`/uploads`), and Attendee Event Landing Stub (`/e/[token]`).
   - Build streaming/proxied Next.js API integration and typed API client with CSRF handling and cache invalidation.

9. **Verification Gates A through H & Final Documentation**
   - Run backend unit/integration/contract/API suites (`pytest --cov`), `ruff`, `vitest`, `tsc`, `eslint`, `next build`, and real Playwright browser tests across desktop & mobile viewports.
   - Execute full regression sweep, generate `PHASE1_COMPLETION_REPORT.md`, `docs/PHASE1_HANDOFF.md`, and complete remaining `docs/*.md` and `README.md`.
