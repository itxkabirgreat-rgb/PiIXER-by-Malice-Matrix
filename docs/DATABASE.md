# GRABPIC — Database Schema & Migrations

## Engine & Extensions

- **Database:** PostgreSQL 17 (`postgresql+psycopg://...`)
- **Vector Extension:** `pgvector` (`CREATE EXTENSION IF NOT EXISTS vector;` in migration `0001_initial_phase1_schema`)
- **ORM / Migrations:** SQLAlchemy 2.x + Alembic (`backend/migrations/`)
- All primary keys use UUIDs (`UUID(as_uuid=True)`), and all timestamps are timezone-aware UTC (`TIMESTAMPTZ`).
- Binary image files are **never** stored as BLOBs in PostgreSQL, and cloud access keys are **never** stored in the database.

## Tables

| Table | Purpose | Key Constraints & Indexes |
|-------|---------|---------------------------|
| `users` | Organizer & admin accounts (`Argon2id` password hashes) | `UNIQUE(email)`, `CHECK(role IN ('organizer', 'admin'))` |
| `user_sessions` | Revocable server-side session tokens (`SHA-256` hash) + CSRF secret | `FK(user_id -> users.id CASCADE)`, `UNIQUE(token_hash)` |
| `events` | Event metadata, status, public slug, active token hash, storage provider & lock | `FK(organizer_id -> users.id CASCADE)`, `UNIQUE(public_slug)`, `CHECK(storage_provider IN ('local', 's3'))` |
| `event_access_tokens` | Event QR tokens (`token_hash` for lookup + AEAD `token_ciphertext`) | `FK(event_id -> events.id CASCADE)`, `UNIQUE(token_hash)` |
| `upload_batches` | Bulk ingestion batch tracking & totals | `FK(event_id CASCADE)`, `FK(organizer_id CASCADE)` |
| `photos` | Verified photograph metadata, SHA-256, dimensions, EXIF timestamp, storage keys, Phase 2 `processing_status` | `UNIQUE(storage_provider, storage_key)`, partial `UNIQUE(event_id, file_hash) WHERE upload_status IN ('uploaded', 'verified')` |
| `upload_batch_items` | Per-file outcomes (`uploaded`, `duplicate`, `failed`) for upload history | `FK(batch_id CASCADE)`, `FK(photo_id SET NULL)` |
| `processing_jobs` | Phase 2 AI indexing job queue records (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`) | `FK(photo_id CASCADE)`, `FK(event_id CASCADE)` |
| `storage_deletion_tasks` | Retryable deletion outbox ensuring objects are cleaned before finalizing deletion | Indexed on `event_id`, `photo_id`, `status` |
| `audit_logs` | Redacted operational audit trail | `FK(actor_id SET NULL)`, `FK(event_id SET NULL)`, `JSONB` |

## Migration Commands

```bash
cd backend
alembic upgrade head
alembic current
```
