# GRABPIC — Phase 1 Test Strategy

## 1. Guiding Principles

1. **Test against real infrastructure where possible:** PostgreSQL 17 + `pgvector` and Redis run locally for all Gate A–F tests. SQLite is never substituted for database integration tests.
2. **Contract parity for dual storage:** One reusable storage contract suite executes identically against `LocalStorageBackend` and `S3CompatibleStorageBackend` (backed by an isolated local HTTP S3 server via `moto`).
3. **Real decoding and content verification:** QR PNG and SVG artifacts are decoded using real QR decoders (`zxing-cpp` and `cv2.QRCodeDetector`), and uploaded images are retrieved back and SHA-256 verified against the original input bytes.
4. **TDD & regression discipline:** Every defect or edge case is pinned with a failing test before fixing, followed by module regression and full-suite reruns.

## 2. Test Gates (A through H)

| Gate | Scope | Tooling & Real Dependencies |
|------|-------|-----------------------------|
| **A: Environment & Infrastructure** | Node/Python builds, imports, Compose YAML validation, Postgres + `pgvector` connection, Alembic upgrade, Redis ping, FastAPI `/health`, Nginx `-t` | `uv`, `npm`, `alembic`, `psql`, `redis-cli`, `nginx -t`, `httpx` |
| **B: Database** | Alembic upgrade/current status, unique email constraint, FK integrity & rejection, cascade behavior, transaction rollback, UTC tz-aware timestamps, persistence across Postgres restart, `vector` extension | `pytest` + real PostgreSQL 17 + `pgvector` |
| **C: Authentication & RBAC** | All 20 auth/security scenarios: registration, duplicate email, invalid/missing fields, password strength, Argon2id hash verification, login/logout, inactive account, missing/invalid/expired tokens, route/service RBAC, cross-user isolation, CSRF enforcement, cookie `HttpOnly`/`SameSite`/`Secure` attributes | `pytest` + `httpx.AsyncClient` + PostgreSQL |
| **D: Dual Storage** | Reusable contract suite (`save`, `get`, `delete`, `exists`, `get_metadata`, missing object, invalid keys, unavailable provider, path traversal, symlink escape, unauthorized access, signed URL expiry, object integrity) + cross-event multi-provider isolation | `pytest` + temp local root + `moto` HTTP S3 server |
| **E: Dynamic QR** | All 15 QR scenarios: unique URLs per event, PNG decode, SVG geometry rasterize + decode, `PUBLIC_BASE_URL` reflection & updates, localhost guard, cross-event isolation, revoked/rotated/inactive rejection, organizer auth, entropy check, persistence across app restart | `pytest` + `zxing-cpp` + `opencv-python` + PostgreSQL |
| **F: Bulk Upload & Retrieval** | All 35 upload scenarios: JPEG/JPG/PNG/WebP, multi-file, empty/corrupted/renamed-text, bad MIME/extension, size/dimension bombs, malformed EXIF, EXIF rotation, same-event dedup, cross-event same-file allowance, same-filename different-bytes, Unicode/spaces/traversal filenames, concurrency, interrupted multipart, storage/DB/thumbnail failures, timeout retry, cloud verification failure, auth/cross-event protection, retrieval byte-for-byte hash match, separate thumbnail, DB provider fidelity | `pytest` + Pillow + `moto` + PostgreSQL |
| **G: Frontend** | TypeScript `tsc --noEmit`, ESLint, Vitest component & Zod validation tests, Playwright real-browser flows: login, create event, storage selection, QR display/download, bulk upload, dashboard refresh, unauthorized redirect, mobile viewport (`375x812`) | `tsc`, `eslint`, `vitest`, `playwright` against running Next.js + FastAPI + Postgres + Redis |
| **H: Final Regression** | Full backend `pytest --cov`, `ruff check`, full frontend build & tests, and end-to-end Playwright suite after final edits | All runners |

## 3. Cloud Storage Verification Boundary

- Isolated S3-compatible contract, presigned upload/download, retry, and error-handling tests run unconditionally against a local S3 HTTP emulator (`moto` `ThreadedMotoServer`).
- Live Cloudflare R2 bucket tests are conditionally executed **only** if `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, and `S3_BUCKET_NAME` are configured; otherwise they are explicitly reported as **NOT RUN (no live R2 credentials)** in `PHASE1_COMPLETION_REPORT.md`.
