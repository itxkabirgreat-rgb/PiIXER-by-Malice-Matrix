# GRABPIC Phase 2 — Test Strategy & Verification Report (Parts 1 & 2)

## 1. Test Layer Separation
GRABPIC isolates deterministic failure/contract tests, real infrastructure/DB integration tests, and real local CPU ONNX inference tests cleanly:

| Suite / File | Focus | Real vs Mocked Assets |
| :--- | :--- | :--- |
| [test_gate_a_infra.py](file:///d:/grabpic/PiIXER-by-Malice-Matrix/backend/tests/test_gate_a_infra.py) – [test_gate_f_upload.py](file:///d:/grabpic/PiIXER-by-Malice-Matrix/backend/tests/test_gate_f_upload.py) | Phase 1 infrastructure, Alembic, auth/CSRF, Local & S3 storage, QR, bulk uploads | Real PostgreSQL `17.12` + `pgvector 1.0.0`, real Redis `8.12.2`, local FS, Moto S3 HTTP server |
| [test_phase2_part1_vision.py](file:///d:/grabpic/PiIXER-by-Malice-Matrix/backend/tests/test_phase2_part1_vision.py) | Model registry, SHA-256 verification, worker singleton & degraded mode, preprocessing, YuNet detection, alignment, quality, SFace embedding validation | Mocks/synthetic grids used for multi-face/blur/partial/GPU-fallback/bad-box edges; **real OpenCV Zoo ONNX CPU inference** (`test_real_opencv_zoo_cpu_load_detect_align_and_embed`) runs when SHA-256 verified weights exist on disk |
| [test_phase2_part2_pipeline.py](file:///d:/grabpic/PiIXER-by-Malice-Matrix/backend/tests/test_phase2_part2_pipeline.py) | `faces` pgvector CRUD & exact `<=>` similarity, event isolation, compatibility checks, Celery pipeline idempotency, crash/stuck-job recovery, retry backoff, S3 & Local retrieval, Redis outage handling, progress & manual retry APIs | Real PostgreSQL + `pgvector`, real Redis queue publish, real Moto S3 & Local storage, deterministic stub vectors for unit similarity math, and **real OpenCV Zoo SFace -> pgvector -> cosine 1.0 roundtrip & eager Celery execution** (`test_real_model_celery_task_and_live_redis_enqueue`) |

## 2. What Mocks Prove vs What Real Inference Proves
- **Deterministic mocks/stubs prove:** State transitions (`PENDING` -> `QUEUED` -> `PROCESSING` -> `COMPLETED` / `COMPLETED_NO_FACES` / `PARTIALLY_COMPLETED` / `RETRYING` / `FAILED`), exponential backoff curves, permanent vs transient failure classification, crash-recovery idempotency, SQL `event_id` isolation, exact pgvector cosine distance math, and compatibility rejection.
- **Real ONNX CPU tests prove:** Verified `face_detection_yunet_2026may.onnx` (`229,738` bytes) and `face_recognition_sface_2021dec.onnx` (`38,696,353` bytes) load once per process, execute YuNet and SFace inference natively on CPU without runtime errors, yield genuine `128`-dimensional float32 L2-normalized vectors, persist cleanly to PostgreSQL `Vector(128)`, and retrieve with cosine similarity `1.0` (`abs_tol=1e-4`).
- **Explicit Limitation (Not Yet Proven in Part 2):** Quantitative identity matching accuracy (FAR/FRR/precision/recall/ROC) and threshold calibration are NOT proven by mocks or non-person frames and remain **Part 3** scope using consented, labeled same-person/different-person image pairs outside GitHub.

## 3. Executed Gate Results (End of Phase 2 Part 2)
Commands run after all final code & test changes:
- **Lint (`backend\.venv\Scripts\ruff.exe check backend\app backend\migrations backend\tests`):** Passed (`All checks passed!`, 0 errors).
- **Full Backend Regression + Phase 2 Parts 1 & 2 (`backend\.venv\Scripts\pytest.exe -c backend\pyproject.toml backend\tests -v`):**
  - **Result:** **92 passed in 310.25s (05m10s)** — `0 failed`, `0 skipped`:
    - Gate A (`test_gate_a_infra.py`): `10 passed`
    - Gate B (`test_gate_b_database.py` including `0002 -> base -> 0002` Alembic roundtrip): `6 passed`
    - Gate C (`test_gate_c_auth.py`): `19 passed`
    - Gate D (`test_gate_d_storage.py`): `25 passed`
    - Gate E (`test_gate_e_qr.py`): `5 passed`
    - Gate F (`test_gate_f_upload.py`): `8 passed`
    - Phase 2 Part 1 (`test_phase2_part1_vision.py`): `12 passed`
    - Phase 2 Part 2 (`test_phase2_part2_pipeline.py`): `7 passed`
- **Live Services Verified:** PostgreSQL `17.12` (`pgvector 1.0.0`), Redis `8.12.2` (`grabpic_phase2_jobs` list publish/clear verified cleanly).
