# GRABPIC — Phase 1 System Architecture

## 1. Purpose & Phase Scope

GRABPIC is an AI-powered event photograph retrieval platform built for large events (such as university convocations, festivals, and conferences).

- **Phase 1 (this repository milestone):** Foundation, organizer authentication, PostgreSQL + pgvector database schema & migrations, dual storage abstraction (Local Filesystem + S3-compatible/Cloudflare R2), event CRUD, dynamic high-entropy QR generation (PNG/SVG + token rotation), bulk photo upload & thumbnail pipeline, structured logging, Docker/Compose infrastructure, Next.js organizer console, and comprehensive automated verification gates.
- **Phase 2 (out of scope here):** Face detection, embedding generation (`pgvector` index population), Celery worker execution, attendee selfie matching, and public attendee search UI.
- **Phase 3 (out of scope here):** Production hardening, analytics, CDN caching optimization, and multi-tenant scale features.

## 2. High-Level Architecture

```
                     +-------------------------------+
                     |   Browser / Organizer Client  |
                     +---------------+---------------+
                                     |
                            HTTPS / HTTP (:3000 or :80 via Nginx)
                                     |
                     +---------------v---------------+
                     |   Next.js Frontend (App Router)|
                     |   React + TS + Tailwind + Zod  |
                     |   /api/* -> Backend Proxy      |
                     +---------------+---------------+
                                     |
                              HTTP (:8000)
                                     |
                     +---------------v---------------+
                     |     FastAPI Backend API       |
                     |  Auth | Events | QR | Photos  |
                     |  Storage Registry | Health    |
                     +--+-----+-----------+-------+--+
                        |     |           |       |
          +-------------+     |           |       +--------------+
          |                   |           |                      |
+---------v--------+  +-------v------+  +-v------------------+  +v---------------------+
| PostgreSQL 17    |  | Redis        |  | LocalStorageBackend|  | S3CompatibleStorage  |
| + pgvector ext   |  | (Cache/Broker|  | Path-safe root     |  | Backend (boto3 / R2) |
| (Metadata, Audit,|  |  + Phase 2   |  | originals/ &       |  | Presigned PUT/GET &  |
|  Sessions, Jobs) |  |  Celery)     |  | thumbnails/        |  | Private Bucket       |
+------------------+  +--------------+  +--------------------+  +----------------------+
```

## 3. Repository Layout

```
Pixer/ (GRABPIC)
├── frontend/                  # Next.js (App Router, TypeScript, Tailwind CSS)
│   ├── app/                   # Routes: landing, login, register, dashboard, events, storage, uploads
│   ├── components/            # Reusable accessible UI components & forms
│   ├── hooks/                 # Client data/session/upload hooks
│   ├── lib/                   # Typed API client, Zod schemas, CSRF & formatters
│   ├── types/                 # Shared TypeScript interfaces
│   ├── public/                # Static assets
│   └── tests/                 # Vitest unit/component tests + Playwright E2E tests
├── backend/                   # FastAPI Python backend
│   ├── app/
│   │   ├── api/               # Versioned/prefixed FastAPI routers + dependencies
│   │   ├── core/              # Settings validation, logging, security, exceptions
│   │   ├── models/            # SQLAlchemy 2.x ORM models
│   │   ├── schemas/           # Pydantic v2 request/response DTOs
│   │   ├── repositories/      # Data access & transactional query layer
│   │   ├── services/
│   │   │   ├── auth/          # Argon2id password hashing, session/CSRF management
│   │   │   ├── events/        # Event lifecycle, authorization, safe deletion outbox
│   │   │   ├── photos/        # Validation, EXIF orientation, hashing, thumbnails, batch upload
│   │   │   ├── qr/            # High-entropy tokens, AEAD wrapping, PNG/SVG QR rendering
│   │   │   └── storage/       # StorageBackend ABC, LocalStorageBackend, S3CompatibleStorageBackend, factory
│   │   └── utils/             # Request IDs, sanitization, MIME/magic helpers
│   ├── migrations/            # Alembic migrations (including pgvector extension)
│   └── tests/                 # Pytest unit, contract, DB integration, and API tests
├── infrastructure/
│   ├── docker/                # Backend and frontend Dockerfiles
│   └── nginx/                 # Reverse proxy configuration
├── scripts/                   # Local service & verification helper scripts
├── docs/                      # Architecture, setup, API, security, and handoff docs
├── docker-compose.yml
├── .env.example
└── README.md
```

## 4. Core Architectural Boundaries

### 4.1 Authentication & Session Security
- Passwords hashed with **Argon2id** (`argon2-cffi`).
- Browser sessions use an opaque 256-bit random token stored in an **`HttpOnly`, `SameSite=Lax`** (and `Secure` when HTTPS/prod) cookie (`grabpic_session`). Only the SHA-256 hash of the session token is stored in `user_sessions`.
- State-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) authenticated by cookie require a matching `X-CSRF-Token` header verified against the session's bound CSRF token (issued in `grabpic_csrf` readable by same-origin JS) and validate `Origin` when present.
- Every resource mutation checks `event.organizer_id == current_user.id` at both route dependency and service layers.

### 4.2 Dual Storage Abstraction
- Every event explicitly chooses `storage_provider` (`local` or `s3`) at creation time.
- Once the first verified photo is uploaded to an event, `storage_locked` becomes `True` so provider changes cannot orphan objects or silently misroute metadata.
- Every `photos` record stores both `storage_provider` and `storage_key` (and `thumbnail_storage_key`), and all reads/deletes consult the record's own `storage_provider` via `StorageRegistry.get_provider(...)`.
- **LocalStorageBackend** enforces strict `pathlib.Path.resolve(strict=False)` containment under `GRABPIC_LOCAL_STORAGE_PATH` with symlink escape prevention and atomic temp-file writes, storing objects under `events/<event_id>/originals/<uuid>.<ext>` and `events/<event_id>/thumbnails/<uuid>.webp`.
- **S3CompatibleStorageBackend** wraps `boto3` for private S3-compatible buckets (Cloudflare R2 primary target), supporting server-side uploads, single-object presigned `PUT` upload URLs (`Content-Length` / `Content-Type` / SHA-256 bounds), short-lived presigned `GET` download URLs, `head_object` verification, exponential backoff retries, and optional usage/cost threshold warnings.

### 4.3 Dynamic QR Code & Token Lifecycle
- Each event generates a 256-bit URL-safe access token via `secrets.token_urlsafe(32)`.
- `event_access_tokens` stores `token_hash` (SHA-256 hex for constant-time verification without decrypting) and an AEAD-encrypted `token_ciphertext` (`Fernet` keyed via HKDF from `TOKEN_ENCRYPTION_KEY` / `SECRET_KEY`) so authorized organizers can retrieve/render the active URL after restarts or `PUBLIC_BASE_URL` changes without rotating the token unintentionally.
- Public attendee link format: `{PUBLIC_BASE_URL}/e/{raw_token}`.
- Rotating (`POST /api/events/{id}/qr/regenerate`) marks prior tokens `revoked` with `revoked_at`, generates a new token, updates `events.public_token_hash`, and logs an audit entry.

### 4.4 Bulk Photo Upload & Lifecycle
1. Decode image safely with Pillow (`Image.MAX_IMAGE_PIXELS` enforced against decompression bombs) and verify actual format bytes (never trusting `Content-Type` or filename extension alone).
2. Compute SHA-256 from original raw bytes.
3. Enforce per-event uniqueness (`UNIQUE(event_id, file_hash)` on active/verified photos) while allowing identical images in separate events.
4. Apply EXIF orientation transposition for thumbnails only (originals remain untouched without destructive recompression, unless EXIF metadata is malformed — handled gracefully with fallback).
5. Write original object -> verify existence/size in target storage -> write thumbnail (`WebP`, max 640px edge) -> verify -> commit `photos` + `processing_jobs(status='QUEUED')` + `upload_batch_items` inside a DB transaction.
6. Compensating cleanup deletes newly written storage objects if the DB transaction fails, and records any failed deletions in `storage_deletion_tasks` for safe retry.
