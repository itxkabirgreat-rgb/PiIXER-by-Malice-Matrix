# GRABPIC Phase 2 Handoff

## Current state

Phase 2 backend indexing and event-scoped search exist. The workspace now includes the minimum attendee and organizer UI flows, a Compose worker and scheduler, an external labeled-pair calibration script, and a deterministic upload-to-match integration test.

Phase 2 is not marked fully verified or complete. Runtime test execution was blocked because backend/.venv/Scripts/pytest.exe points to C:\Users\Intel\AppData\Local\Programs\Python\Python313\python.exe, which returned Access is denied. The available system Python 3.14 has no project dependencies. See PHASE2_COMPLETION_REPORT.md for gate status.

## Running locally

- Provision weights: python backend/scripts/download_vision_models.py
- Compose: docker compose up -d --build
- Worker: celery -A app.core.celery_app:celery_app worker -Q grabpic_phase2_jobs --concurrency=2 --loglevel=INFO from backend/
- Scheduler: celery -A app.core.celery_app:celery_app beat --loglevel=INFO from backend/
- Threshold evaluation: python backend/scripts/evaluate_face_thresholds.py path/to/consented_pairs.csv --output metrics.json
- CSV columns: left_image,right_image,same_person; labels may be true/false, same/different, or 1/0.
- Backend tests: backend/.venv/Scripts/pytest.exe -c backend/pyproject.toml backend/tests -v
- Frontend: npm test, npm run typecheck, npm run build, npm run test:e2e from frontend/

## API surface

Organizer processing:
- GET /api/events/{event_id}/processing-status
- GET /api/events/{event_id}/processing-jobs
- GET /api/photos/{photo_id}/processing-status
- POST /api/photos/{photo_id}/retry
- POST /api/events/{event_id}/processing-jobs/retry-failed
- GET /api/events/{event_id}/face-statistics

Public attendee:
- GET /api/public/events/{token}
- POST /api/public/events/{event_slug}/consent
- POST /api/public/events/{event_slug}/search
- GET /api/public/search/{search_id}/status
- GET /api/public/search/{search_id}/results
- GET /api/public/search/{search_id}/photos/{photo_id}

## Phase 3 prerequisites

1. Restore an accessible supported Python runtime and run all ordered test gates and regressions.
2. Execute deterministic upload-to-match and real-model inference tests.
3. Supply consented labeled same-person/different-person pairs with varied pose, light, resolution, and blur; calibrate thresholds and publish limitations.
4. Run and record 100/500-photo, multi-worker, increasing-index, concurrent-search, storage-latency, and recovery benchmarks on declared hardware.
5. Verify migration 0003 against a clean database and run supported Local and S3 end-to-end flows.
6. Review retention, consent wording, trusted-proxy configuration, TLS, backups, and operational ownership.
