# GRABPIC Phase 2 Architecture

## Product flow

1. An organizer creates an event, selects Local or S3/R2 storage, uploads photographs, and shares that event's QR link.
2. Each accepted photo is verified and stored as an original plus thumbnail. A ProcessingJob is committed and published to the grabpic_phase2_jobs queue.
3. A Celery worker retrieves the original through StorageRegistry, validates and normalizes it, detects faces with YuNet, aligns usable face crops, extracts normalized SFace vectors, and stores one Face row per usable face.
4. An attendee opens the QR URL, reads the server-provided consent disclosure, accepts it, and uploads a selfie.
5. The backend processes the selfie in memory, searches only compatible vectors belonging to that event, groups face hits into photos, and returns short-lived signed media URLs.
6. Temporary selfie data and query vectors are wiped after processing; expired sessions and orphaned temporary directories are periodically cleaned.

## Implemented components

- FastAPI routes for authentication, events, storage, uploads/retrieval, QR, processing, public consent/search/media.
- SQLAlchemy models and Alembic revisions:
  - 0001_initial_phase1_schema: organizer, event, upload, photo, job, audit, and deletion tables.
  - 0002_phase2_faces_and_jobs: faces, processing outcomes, idempotency, attempts, and recovery fields.
  - 0003_phase2_search_sessions: short-lived consent sessions and deduplicated photo matches.
- Local filesystem and S3-compatible storage adapters.
- Vision pipeline: input validation, YuNet detection, quality filtering, five-point alignment, SFace 128-dimensional normalized embeddings.
- Search privacy: hashed access/session tokens, explicit consent, event and model provenance filters, rate limits, signed result-media URLs, temporary cleanup.
- Frontend: organizer processing counts and retries; attendee consent, selfie upload, loading/error/no-match/results states.
- Runtime: Compose API, Redis, PostgreSQL, Celery worker, Celery Beat recovery/cleanup schedule, and frontend.

## Deployment prerequisites

1. Install the verified pinned ONNX weights with python backend/scripts/download_vision_models.py from the repository root. Weights are excluded from Git; the script downloads from the pinned OpenCV Zoo commit and verifies byte size and SHA-256.
2. Configure .env, PostgreSQL with pgvector, Redis, and storage credentials as needed.
3. Start with docker compose up -d --build. The backend image applies Alembic migrations; do not start multiple independent migration runners simultaneously.
4. Run a single Celery Beat scheduler. Measure worker count and concurrency on target hardware.

## Limits

- Current threshold defaults have not been calibrated with a consented labeled identity dataset.
- The Part 4 integration test uses deterministic vectors. It demonstrates wiring only.
- Real-model tests documented in earlier reports use synthetic/non-identity fixtures; they prove inference and vector contracts, not identification accuracy.
- Current workspace test execution was blocked by its Python virtual-environment launcher; see PHASE2_COMPLETION_REPORT.md.
