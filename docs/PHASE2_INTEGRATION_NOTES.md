# GRABPIC Phase 2 — Integration Notes & Phase 1 Verification

## 1. Phase 1 Documentation & Codebase Audit
- Inspected `README.md`, `docs/PHASE1_HANDOFF.md`, `docs/PHASE1_ARCHITECTURE.md`, `docs/PHASE1_DECISIONS.md`, `docs/PHASE1_TEST_STRATEGY.md`, `docs/API.md`, `docs/DATABASE.md`, `docs/STORAGE.md`, `docs/SECURITY.md`, `docs/LOCAL_SETUP.md`, and `docs/CLOUD_SETUP.md`.
- **Missing Document Finding:** `README.md` references `PHASE1_COMPLETION_REPORT.md`, which is absent in checkout `a9409ba` (Phase 1 state was tracked instead via `docs/PHASE1_HANDOFF.md` and Gates A–F tests).

## 2. Verified Phase 1 Interfaces & Runtime Environment
- **Backend Startup & Configuration:** `backend/app/main.py` (`create_app`) and `backend/app/core/config.py` (`Settings`, `get_settings`) load PostgreSQL, Redis/Celery, Local/S3 storage, upload safety, and Phase 2 vision settings.
- **Database & pgvector:** Verified live PostgreSQL `17.12` + `pgvector 1.0.0` extension (`vector` SQL type) via Alembic head `0001_initial_phase1_schema.py` (`users`, `user_sessions`, `events`, `event_access_tokens`, `upload_batches`, `photos`, `upload_batch_items`, `processing_jobs`, `storage_deletion_tasks`, `audit_logs`).
- **Storage Read/Write Paths:** Verified both `LocalStorageBackend` and `S3StorageBackend` via `get_storage_backend_for_event(...)` and `resolve_event_storage_provider(...)` (including strict object-key traversal rejection and private S3 bucket access control).
- **Authorization & Security:** Verified Argon2id password hashing, HttpOnly cookie sessions, CSRF double-submit + Origin validation on mutating routes, organizer ownership scoping on events/photos/QR/storage usage, and Fernet wrapping on event tokens.
- **Redis & Celery Configuration:** Verified Redis `8.12.2` connectivity (`:6379`) and `backend/app/core/celery_app.py` targeting `grabpic_phase2_jobs` (`worker_prefetch_multiplier=1`, `task_acks_late=True`, `task_reject_on_worker_lost=True`).
- **OpenCV Runtime Note:** Installed `opencv-python-headless==5.1.0.95` provides `cv2.FaceDetectorYN` and `cv2.FaceRecognizerSF` via OpenCV's built-in DNN engine on CPU (`ONNX Runtime` module is not compiled into this OpenCV wheel; OpenCV DNN executes YuNet `face_detection_yunet_2026may.onnx` and SFace `face_recognition_sface_2021dec.onnx` natively). Note: OpenCV `5.1.0` logs a harmless CPU target notice (`Targets are not supported by the new graph engine for now`) when initializing DNN targets, while inference executes cleanly.

## 3. Critical Integration Fixes Applied
1. **Project Root Path Resolution & Production Token Key Check (`backend/app/core/config.py`):**
   - Fixed `_PROJECT_BASE_DIR` vs `_BACKEND_ROOT` resolution so root `.env`, relative `GRABPIC_LOCAL_STORAGE_PATH`, and `VISION_MODELS_DIR` resolve predictably regardless of CWD (`repo` vs `backend/`).
   - Added validation rejecting placeholder `TOKEN_ENCRYPTION_KEY` values in `staging`/`production`.
2. **Windows Uvicorn `psycopg` v3 Async Loop (`backend/app/core/loop.py`):**
   - Uvicorn defaults to `ProactorEventLoop` on Windows, causing `psycopg` v3 async `InterfaceError` on requests such as `POST /api/auth/register`.
   - Added `create_selector_event_loop()` and updated `scripts/run-e2e.ps1`, `README.md`, and `docs/LOCAL_SETUP.md` to launch Uvicorn with `--loop app.core.loop:create_selector_event_loop`.
3. **Organizer-Scoped Live Storage Usage (`backend/app/api/storage.py`):**
   - Fixed `/api/storage/usage` live `calculate_usage()` scan so it sums prefixes strictly for the authenticated organizer's owned events (`events/{event_id}`) rather than scanning across all events globally.
4. **Docker & Local Setup Fixes (`docker-compose.yml`, `infrastructure/docker/frontend.Dockerfile`, `scripts/dev-services.ps1`, `scripts/run-e2e.ps1`, `frontend/playwright.config.ts`):**
   - Corrected Compose `build.context` from `../..` to `.`.
   - Added `RUN mkdir -p /app/public` in `frontend.Dockerfile` so Next.js standalone image builds when `frontend/public/` is absent.
   - Removed hardcoded `c:\Pixer` paths in PowerShell helper scripts and added fallback Chromium binary resolution for Playwright E2E runs.
5. **Symmetric Frontal Face Landmark Guard (`backend/app/services/vision/face_aligner.py`):**
   - Initial implementation checked triangle area across `(eye_mid, nose, mouth_mid)`, which evaluates to `0` on symmetric frontal faces because all three midpoints share the same `x` coordinate.
   - Updated `validate_alignment_inputs()` to verify 2D non-collinearity across `(right_eye, left_eye, mouth_mid)` or `(right_eye, left_eye, nose)`, rejecting genuinely collapsed/collinear landmarks while supporting symmetric frontal faces.
6. **Pytest / Test Fixture Notes (`backend/tests/conftest.py`, `backend/tests/test_gate_d_storage.py`):**
   - `conftest.py` defines session-scoped `apply_test_migrations` (`autouse=True`), so running `pytest` requires `grabpic_test` PostgreSQL reachable on `:5432` and invoking from repo root requires `-c backend\pyproject.toml` so `asyncio_mode = "auto"` applies.
   - Moto `5.2.7` ignores `X-Amz-Expires` on presigned S3 GET requests; `test_s3_presigned_upload_download_and_expiration` explicitly asserts private-bucket 403 without signature, `X-Amz-Expires=1` & `X-Amz-Signature` presence, and elapsed TTL.

## 4. Verification Summary (End of Phase 2 Part 1)
- **Ruff lint (`backend\.venv\Scripts\ruff.exe check backend\app backend\migrations backend\tests`):** Passed (`All checks passed!`).
- **Backend Gate Regression + Phase 2 Part 1 (`backend\.venv\Scripts\pytest.exe -c backend\pyproject.toml backend\tests -v`):** `85 passed in 217.10s` (`73` Phase 1 tests across Gates A–F + `12` Phase 2 Part 1 tests in `backend/tests/test_phase2_part1_vision.py`), `0 failed`, `0 skipped`.
- **Previously Verified Phase 1 Frontend & E2E Checks (no frontend code modified during Part 1):** `npm run typecheck`, `npm run lint`, `npm test` (`3` files / `6` tests), `npm run build`, and `scripts/run-e2e.ps1` (`3 passed`) passed after Phase 1 fixes; `frontend/package-lock.json` was restored clean with `git checkout -- frontend/package-lock.json`.
