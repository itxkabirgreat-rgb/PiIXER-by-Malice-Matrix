# GRABPIC Phase 2 Completion Report

**Status: NOT COMPLETE.** Functional work was integrated, but backend runtime gates, identity calibration, performance runs, and deployment validation are blocked or incomplete.

Report date: 2026-12-12

## Implemented

- Existing Phase 1 photo upload, Local/S3 storage, event, and QR workflows.
- Phase 2 face indexing through Celery: YuNet detection, quality filtering, alignment, SFace embedding, provenance, and one persisted row per accepted face.
- Exact event-scoped pgvector search, consent sessions, signed media URLs, temporary selfie cleanup, and session expiry.
- Minimal public consent/selfie/results UI and organizer processing counts/failure/retry UI using backend APIs.
- Compose worker and scheduler; recovery and privacy cleanup task scheduled every 60 seconds.
- Standard-library pinned model downloader with SHA-256/size checks.
- External labeled-pair threshold evaluation script.
- Deterministic backend upload-to-match integration test and frontend attendee-flow test.

## Models and vector contract

| Model | File size | Checksum | License | Input and output dimensions |
|---|---:|---|---|---|
| YuNet yunet_2026may | 229,738 bytes | ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0 | MIT | BGR image at up to configured processing dimension; 15-value box/landmark/score row |
| SFace sface_2021dec | 38,696,353 bytes | 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79 | Apache-2.0 | aligned 112x112 BGR crop; 128-dimensional float32 L2-normalized vector |

Both files are pinned to OpenCV Zoo commit 48b10fa505aeb51fbd127fc60a5c660040e823b7. License notices are tracked in backend/vision_models. The downloader verified both existing local files against their registered checksums during this run.

## Architecture, states, migrations, APIs

Gallery photos are validated and persisted through the configured storage adapter. A database job is committed and sent to the Celery queue. A worker retrieves the original, runs detection/alignment/embedding, and atomically persists face metadata/vector records and the job outcome. Attendee search obtains explicit consent, creates a short-lived session, computes a temporary selfie vector, searches compatible face vectors constrained to the event, deduplicates hits by photo, and returns expiring signed media links.

Job and photo outcomes include queued, processing, retrying, completed, completed-no-faces, partially-completed, failed, and cancelled where applicable. Job metadata records idempotency, attempts, worker heartbeat, safe failure details, and retry timing.

Migrations present: 0001_initial_phase1_schema, 0002_phase2_faces_and_jobs, 0003_phase2_search_sessions. Migration 0003 was not freshly applied or verified in this run.

Organizer endpoints: GET /api/events/{event_id}/processing-status; GET /api/events/{event_id}/processing-jobs; GET /api/photos/{photo_id}/processing-status; POST /api/photos/{photo_id}/retry; POST /api/events/{event_id}/processing-jobs/retry-failed; GET /api/events/{event_id}/face-statistics.

Public endpoints: GET /api/public/events/{token}; POST /api/public/events/{event_slug}/consent; POST /api/public/events/{event_slug}/search; GET /api/public/search/{search_id}/status; GET /api/public/search/{search_id}/results; GET /api/public/search/{search_id}/photos/{photo_id}.

## Test counts and actual results

- Backend tests executed in this run: **0**. Pytest failed before collection because the configured virtual environment tried to launch C:/Users/Intel/AppData/Local/Programs/Python/Python313/python.exe and Windows returned “Access is denied.” The system Python 3.14 did not have pytest or backend dependencies.
- Backend Ruff checks: **passed** for app, migrations, tests, and scripts.
- Python compile check: **passed** for the new scripts and Part 4 test.
- Model downloader: **passed** verification of both existing weights.
- Frontend unit tests: **7 passed, 0 failed**, across 4 test files.
- Frontend TypeScript typecheck: **passed** (exit code 0).
- Frontend ESLint: **passed** after fixing the generated-file lint and raw image warning.
- Frontend production build: **passed**; optimized build and 12 static pages generated.
- Docker Compose config validation: **blocked**, Docker CLI is unavailable. Playwright end-to-end tests were not run because the backend cannot start here.
- Historical docs report 92 tests passed on the earlier Phase 2 Parts 1/2 snapshot; this does not cover current Part 3/Part 4 work and is not current verification.

Gate 1 is partial: frontend checks passed; backend regression was attempted but blocked. Gate 2 checksum verification passed, but the model inference test was blocked. Gates 3–8 and 10 were each attempted and failed before test collection with the same inaccessible Python 3.13 launcher. Gate 9 was blocked because Docker is unavailable and no representative hardware/corpus was supplied. No backend tests were collected and no current backend test skips are reported.

## Real inference versus mocked integration

Existing real-model tests are present and cover model loading/inference and an SFace-to-pgvector roundtrip when runtime dependencies, models, database, and Redis are available. Historical test notes describe synthetic/non-identity fixtures; they do not prove real identity matching.

The new complete upload-to-search integration test uses deterministic stub detection and vectors. If it passes when run, it will prove storage/job/index/search/media wiring and upload deduplication only. It will not prove facial identity accuracy. This test was blocked and not executed here.

## Calibration

**INCOMPLETE.** No consented labeled same-person/different-person pair dataset was supplied. backend/scripts/evaluate_face_thresholds.py measures TP, FP, TN, FN, precision, recall, false-acceptance rate, false-rejection rate, and ROC/AUC where there are at least 50 pairs and both label classes. No metrics were generated. Keep the configured conservative threshold configurable; do not claim accuracy from mocks or small samples.

## Performance and recovery

**BLOCKED — no measurements captured.** No 100-photo or 500-photo batch, multiple worker, increasing vector dataset, concurrent search, storage-latency, or failure-recovery benchmark ran. Hardware and representative consented data were not supplied. See docs/PHASE2_BENCHMARKS.md.

## Privacy and security

- Selfies and temporary vectors are not added to permanent photo/face tables; session tokens are hashed and signed media access is limited to matched photos in the active event.
- Public DTOs omit embeddings. Search uses event and model-provenance filters.
- Celery Beat now schedules recovery and privacy cleanup; runtime operation is unverified.
- Included Nginx now overwrites X-Forwarded-For with the direct remote address to prevent spoofed first-hop rate-limit keys. Other ingress proxies must also replace the header. TLS termination remains an external deployment requirement.
- Redis outage still uses per-process fallback rate limits. No external biometric compliance or accuracy certification is claimed.

## Outstanding blockers

1. Restore an accessible supported Python runtime and run all backend gates in order, including current regression tests and migration 0003.
2. Run the new deterministic integration test and real model tests with PostgreSQL, Redis, and the worker.
3. Obtain consented labeled identity pairs, run calibration, and document threshold tradeoffs.
4. Run the required performance/recovery benchmarks on declared hardware.
5. Validate Compose and the Local and S3 worker flows in an environment with Docker.

## Phase 3 prerequisites

Pass all Phase 2 gates, finish calibration and benchmark evidence, verify migrations and both storage providers end to end, and review retention, consent, trusted proxy, TLS, backup, and operational policies. **Phase 3 has not started.**
