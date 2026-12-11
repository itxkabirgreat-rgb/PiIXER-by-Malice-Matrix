# GRABPIC — Phase 1 API Reference

Interactive OpenAPI documentation is available at `/docs` in development (`ENABLE_SWAGGER=true`) and automatically disabled when `APP_ENV=production`.

## Health

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | Public | Minimal liveness check without secrets |
| `GET` | `/api/internal/health` | `X-Internal-Token` or Organizer Session | Checks PostgreSQL, `pgvector`, Redis, and storage provider health |

## Authentication (`/api/auth`)

Cookie session authentication (`grabpic_session` HttpOnly + `grabpic_csrf` / `X-CSRF-Token` on mutations).

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/auth/register` | Register organizer with Argon2id password policy validation |
| `POST` | `/api/auth/login` | Authenticate organizer and issue session + CSRF cookies |
| `POST` | `/api/auth/logout` | Revoke session in DB and clear cookies (requires CSRF) |
| `GET` | `/api/auth/me` | Return authenticated organizer profile |

## Events (`/api/events`)

All routes enforce `event.organizer_id == current_user.id`.

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/events` | Create event with validated `storage_provider` (`local` or `s3`) and issue QR token |
| `GET` | `/api/events` | Paginated list of organizer events (`limit`, `offset`) |
| `GET` | `/api/events/{event_id}` | Get event details, photo counts, and public QR link |
| `PATCH` | `/api/events/{event_id}` | Update event details/status (rejects provider change with `409` if locked) |
| `DELETE` | `/api/events/{event_id}` | Storage-first safe deletion via `storage_deletion_tasks` outbox |

## Storage (`/api/storage`)

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/storage/providers` | List `local` and `s3` provider availability, health, and missing config |
| `GET` | `/api/storage/health` | Aggregate storage health status |
| `GET` | `/api/storage/usage` | Per-provider object count, byte usage, and cloud cost threshold warnings |
| `POST` | `/api/storage/validate` | On-demand connectivity & permission validation for `local` or `s3` |

## Bulk Photo Upload & Retrieval

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/events/{event_id}/photos` | Multipart bulk upload with Pillow verification, EXIF orientation, SHA-256 deduplication, and WebP thumbnails |
| `POST` | `/api/events/{event_id}/photos/presign` | Generate single-object presigned `PUT` URL for S3/R2 events |
| `POST` | `/api/events/{event_id}/photos/complete` | Verify presigned cloud upload, generate thumbnail, and commit DB records |
| `GET` | `/api/events/{event_id}/photos` | Paginated photos for owned event |
| `GET` | `/api/photos/{photo_id}` | Download/view original or thumbnail (`?variant=original|thumbnail&mode=stream|redirect&download=true|false`) |
| `DELETE` | `/api/photos/{photo_id}` | Safely delete stored objects and photo record |
| `GET` | `/api/uploads/batches` | Paginated bulk upload batch history (`?event_id=...`) |

## Dynamic QR & Public Verification

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/events/{event_id}/qr` | Return QR metadata (`format=json`), PNG (`format=png`), or SVG (`format=svg`) |
| `POST` | `/api/events/{event_id}/qr/regenerate` | Rotate active token (`rotate_token=true`, revoking old tokens) or refresh for updated `PUBLIC_BASE_URL` |
| `GET` | `/api/public/events/{token}` | Public attendee lookup validating active non-revoked token and active event |


## Phase 2 Processing

| Method | Path | Description |
|---|---|---|
| GET | /api/events/{event_id}/processing-status | Event processing counts and API-process vision readiness |
| GET | /api/events/{event_id}/processing-jobs | Paginated job status and safe failure metadata |
| GET | /api/photos/{photo_id}/processing-status | Photo job state and safe face geometry/provenance |
| POST | /api/photos/{photo_id}/retry | Retry one eligible photo |
| POST | /api/events/{event_id}/processing-jobs/retry-failed | Retry eligible failures in an event |
| GET | /api/events/{event_id}/face-statistics | Aggregate face counts and model provenance; no raw vectors |

## Phase 2 Public Attendee Search

| Method | Path | Description |
|---|---|---|
| GET | /api/public/events/{token} | Resolve active QR and return event metadata and consent disclosure |
| POST | /api/public/events/{event_slug}/consent | Record accepted consent and issue short-lived hashed session token |
| POST | /api/public/events/{event_slug}/search | Process a single selfie transiently and return event-scoped matches |
| GET | /api/public/search/{search_id}/status | Read status using the temporary session token |
| GET | /api/public/search/{search_id}/results | Paginate authorized matches with fresh signed media links |
| GET | /api/public/search/{search_id}/photos/{photo_id} | Fetch only a matched thumbnail/original using expiring signature |

The search similarity is cosine similarity, not a probability. Thresholds remain configurable and uncalibrated pending consented labeled-pair evaluation. See docs/PHASE2_SEARCH.md and docs/PHASE2_PRIVACY.md.
