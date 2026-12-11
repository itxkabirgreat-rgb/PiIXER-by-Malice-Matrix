# GRABPIC Phase 2 Test Strategy and Current Verification

## Evidence policy

Only results captured in the current verification run count as current evidence. Historical results below describe an older repository snapshot and do not prove the current Part 3/Part 4 code. Mock vectors verify system wiring, not face identity accuracy.

## Ordered gates

| Gate | Scope | Current result |
|---|---|---|
| 1 | Phase 1 regression and interface compatibility | PARTIAL: frontend typecheck, lint, build, and 7 unit tests passed; backend pytest launcher did not start |
| 2 | Model loading, licensing, preprocessing | PARTIAL: both registered ONNX files checksum-verified; model inference tests blocked |
| 3 | Detection and alignment | BLOCKED: attempted, but pytest launcher failed before collection |
| 4 | Embedding validation | BLOCKED: attempted, but pytest launcher failed before collection |
| 5 | Database and pgvector | BLOCKED: attempted, but pytest launcher failed before collection |
| 6 | Celery background processing | BLOCKED: attempted, but pytest launcher failed before collection |
| 7 | Event-scoped search | BLOCKED: attempted, but pytest launcher failed before collection |
| 8 | Privacy and authorization | BLOCKED: attempted, but pytest launcher failed before collection |
| 9 | Performance and recovery | BLOCKED: benchmarks not run; target hardware/corpus not declared |
| 10 | Upload-to-match integration | BLOCKED: attempted, but pytest launcher failed before collection |

### Current environment evidence

Command attempted from backend: .venv/Scripts/pytest.exe -c pyproject.toml tests/test_phase2_part4_integration.py -q

Actual failure before test collection:
did not find executable at C:\Users\Intel\AppData\Local\Programs\Python\Python313\python.exe: Access is denied.

The available system Python 3.14 had no pytest, FastAPI, SQLAlchemy, OpenCV, or Ruff packages. This is an environment block, not a passing test result.

Checks completed:
- Ruff: ruff check app migrations tests scripts — passed.
- Python compile check for scripts and the new integration test — passed.
- Pinned model downloader — verified both existing ONNX artifacts against their registered hashes.
- Frontend: npm test — 7 passed; npm run typecheck — passed; npm run lint — passed; npm run build — passed.
- Docker Compose config validation — BLOCKED because Docker CLI is unavailable.
- Playwright end-to-end — not run because the backend could not start in this environment.

## Historical results (not current gate evidence)

An earlier Phase 2 Part 1/2 report documents 92 backend tests passing in 310.25 seconds, with 0 failed and 0 skipped. That snapshot predates current Part 3 privacy/search coverage and the Part 4 integration test. The report also describes real OpenCV/SFace inference and pgvector roundtrip against synthetic/non-identity fixtures. Those results do not demonstrate identity accuracy.

## Current test organization

- tests/test_gate_a_infra.py through test_gate_f_upload.py: Phase 1 infrastructure, DB, auth, storage, QR, upload regressions.
- tests/test_phase2_part1_vision.py: model verification, preprocessing, detector/alignment/embedding contracts and selected real model inference.
- tests/test_phase2_part2_pipeline.py: persistence, pgvector, Celery job behavior, recovery, APIs, storage paths, real model/vector checks when dependencies and weights are present.
- tests/test_phase2_part3_search_privacy.py: consent, event isolation, signed media, cleanup, rate limiting, privacy and authorization.
- tests/test_phase2_part4_integration.py: deterministic upload-to-match flow and calibration metric arithmetic. Mock detections and vectors are explicit.

## Calibration distinction

Threshold evaluation requires a consented, labeled external dataset. The new script measures TP, FP, TN, FN, precision, recall, false-acceptance rate, false-rejection rate, and ROC/AUC only when there are at least 50 pairs from both classes. No dataset was provided; calibration remains INCOMPLETE.

## How to resume

1. Restore an accessible supported Python 3.12/3.13 runtime and recreate/install the backend environment.
2. Run each gate in order; capture actual counts, failures, skips, and migration state.
3. Fix and rerun failed tests, then run affected tests and full regressions.
4. Run real inference tests separately from deterministic mocked-vector integration.
5. Run the required performance benchmarks only on declared hardware and an isolated test corpus.
