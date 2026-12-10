# GRABPIC — Phase 1 Architectural Decisions & Constraints

## Decision Log

### D-001: Local Non-Docker Infrastructure Provisioning for Verification (Workstation Constraint)
- **Observation during inspection:** The workstation (`C:\Pixer`, empty directory) runs Windows 11/10 with Python 3.12.10, Python 3.14.5, Node.js v24.22.0, npm 11.19.1, and Git 2.56.1, but **does not** have Docker Desktop, WSL2, or Hyper-V (`HypervisorPresent: False`, `IsAdmin: False`).
- **Decision:** Keep Docker (`docker-compose.yml`, `infrastructure/docker/*.Dockerfile`, `infrastructure/nginx/nginx.conf`) as first-class deployment artifacts AND provision user-space **PostgreSQL 17.12 + pgvector 1.0.0**, **Redis**, and **Nginx** binaries locally under `%USERPROFILE%\.local\grabpic-tools` so every database, vector extension, Redis, Nginx syntax, backend API, and Playwright test runs against real services rather than SQLite or mocks.
- **Limitation recorded:** Live container runtime (`docker compose up`) cannot execute on this host without administrator privileges and hardware virtualization; this is explicitly reported as environment-blocked rather than simulated.

### D-002: Python 3.12 Runtime & `uv` Package Management
- **Observation:** Both Python 3.12.10 and Python 3.14.5 are installed, and `WindowsApps\python.exe` shadows `python` on default PATH.
- **Decision:** Pin backend `.venv` to Python 3.12.10 via `uv` (`pyproject.toml` `requires-python = ">=3.12,<3.14"`) to guarantee prebuilt Windows & Linux manylinux binary wheels for `psycopg`, `Pillow`, `opencv-python-headless`, `argon2-cffi`, and `zxing-cpp`.

### D-003: Dual-Driver SQLAlchemy + Alembic (`psycopg` v3)
- **Decision:** Use `psycopg[binary]>=3.2` for both synchronous Alembic migrations and asynchronous FastAPI SQLAlchemy (`postgresql+psycopg://`) sessions. `psycopg` v3 natively supports both sync and async engines with a single well-maintained driver and works cleanly on Windows and Linux.

### D-004: Opaque Cookie Sessions + Session-Bound CSRF
- **Decision:** Use opaque 256-bit random session tokens stored as SHA-256 hashes in PostgreSQL `user_sessions`, delivered in `HttpOnly`, `SameSite=Lax` (and `Secure` when HTTPS/non-local-HTTP) cookies (`grabpic_session`). Pair with a session-bound CSRF token returned in a readable `grabpic_csrf` cookie and verified via `X-CSRF-Token` header on state-changing requests.
- **Rationale:** Avoids storing bearer tokens in `localStorage`, supports instant server-side revocation on logout or deactivation, and enables clean browser + API testing.

### D-005: Public Event Access Token Hashing + Reversible Organizer Rendering
- **Decision:** Generate 256-bit random URL-safe event tokens (`secrets.token_urlsafe(32)`). Store `token_hash` (SHA-256 hex) for public lookup/verification **without decrypting**, AND store `token_ciphertext` encrypted with AEAD (`Fernet` using HKDF-derived `TOKEN_ENCRYPTION_KEY`) in `event_access_tokens`.
- **Rationale:** Satisfies two simultaneous requirements in Section 9: (1) raw tokens are never stored in plaintext in PostgreSQL, and (2) authorized organizers can retrieve/re-render the active QR URL after an application restart or a `PUBLIC_BASE_URL` update without silently invalidating already-printed attendee QR codes unless they explicitly trigger rotation (`POST /api/events/{id}/qr/regenerate`).

### D-006: Event Storage Provider Locking After First Upload
- **Decision:** Lock `events.storage_provider` once the first verified photo is uploaded (`storage_locked = True`), rather than allowing silent metadata switches or partial unverified migrations.
- **Rationale:** Matches Section 8.D Option 1 safely. Meanwhile, every `photos` row also persists its own `storage_provider` and `storage_key` so reads/deletes always route to the correct backend even if future Phase 2/3 adds background object migration.

### D-007: Same-Origin Next.js API Proxy + Presigned Cloud Upload Support
- **Decision:** Route browser `/api/*` calls through Next.js App Router streaming route handler (`/api/[...path]/route.ts`) to `BACKEND_INTERNAL_URL` during local Next.js + FastAPI execution (and via Nginx in Compose). Keep `next.config` free of default small body limits by streaming the `Request.body` directly to FastAPI. Additionally expose `/api/events/{id}/photos/presign` and `/api/events/{id}/photos/complete` for direct browser-to-R2/S3 uploads so large cloud files bypass the API server when S3/R2 is active.

### D-008: Safe Event Deletion via Outbox (`storage_deletion_tasks`)
- **Decision:** When deleting an event, mark the event `deleting`, persist every original and thumbnail key in `storage_deletion_tasks`, delete objects from storage first, mark succeeded tasks `completed`, and only delete the event row once all storage deletions succeed. If any storage deletion fails, transition event to `delete_failed` and return HTTP 502/503 with retryable task status—never reporting deletion complete while objects remain.
