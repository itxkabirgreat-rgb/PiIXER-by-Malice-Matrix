# GRABPIC — Dual Storage Architecture & Operations

## Overview

GRABPIC separates storage operations from event and photo logic through `StorageBackend` (`backend/app/services/storage/base.py`) and `StorageRegistry` (`backend/app/services/storage/factory.py`).

- Every event explicitly selects `local` or `s3` at creation time.
- Once the first verified photo is uploaded to an event, `events.storage_locked` becomes `True` so metadata and stored objects can never drift out of sync.
- Every `photos` row persists its own `storage_provider` and `storage_key` (plus `thumbnail_storage_key`), and every retrieval or deletion routes strictly through that photo's recorded provider.

## Local Filesystem Storage (`LocalStorageBackend`)

Configured via `GRABPIC_LOCAL_STORAGE_PATH`:
- Windows example: `D:/GRABPIC_STORAGE`
- Linux / Docker example: `/data/grabpic`

> **Important Distinction:** Local storage always writes to the filesystem of the computer or container running the **GRABPIC backend API**, **not** the browser device accessing the dashboard.

### Directory Layout
```text
<GRABPIC_LOCAL_STORAGE_PATH>/
├── .meta/
│   └── events/<event_id>/originals/<photo_id>.<ext>.json
└── events/
    └── <event_id>/
        ├── originals/<photo_id>.<ext>
        └── thumbnails/<photo_id>.webp
```

### Security Controls
- Object keys are validated by `validate_storage_key()` before any filesystem operation (`..`, `.`, leading `/`, Windows drive letters, backslashes, null bytes, and `.meta/` prefixes are rejected).
- Every existing path segment from `root_path` downward is checked via `Path.is_symlink()` to prevent symlink escape attacks.
- Files are written atomically via temporary file + `os.fsync()` + `os.replace()`.
- Original filenames uploaded by users are stored only in PostgreSQL `photos.original_filename` for display and `Content-Disposition` headers — never as filesystem path segments.

## S3-Compatible Cloud Object Storage (`S3CompatibleStorageBackend`)

Primary target: **Cloudflare R2** (S3-compatible private bucket API). Configured via:
- `S3_ENDPOINT_URL`
- `S3_ACCESS_KEY_ID`
- `S3_SECRET_ACCESS_KEY`
- `S3_BUCKET_NAME`
- `S3_REGION=auto`

### Security & Cost Controls
- Buckets remain **private**; access keys remain strictly server-side.
- Direct browser uploads use short-lived single-object presigned `PUT` URLs (`POST /api/events/{event_id}/photos/presign`) bound to exact `Key`, `ContentType`, and `ContentLength`, followed by server verification (`POST /api/events/{event_id}/photos/complete`) checking existence, SHA-256 hash, image integrity, and thumbnail creation before committing to PostgreSQL.
- Downloads issue short-lived presigned `GET` URLs or stream through authenticated organizer routes.
- Usage tracking (`GET /api/storage/usage`) checks `S3_STORAGE_WARN_BYTES` and estimates monthly storage charges (`S3_ESTIMATED_COST_PER_GB_USD`). Cloud storage beyond a provider's free tier is not free or unlimited; local storage requires zero cloud accounts.
