# GRABPIC — Security Architecture & Controls

## Authentication & Sessions
- **Password Hashing:** Argon2id (`argon2-cffi`, `time_cost=3`, `memory_cost=65536`, `parallelism=4`). Plaintext passwords are never logged or persisted.
- **Password Policy:** Minimum 8 characters, maximum 128, requiring uppercase, lowercase, numeric digit, and special character, rejecting common weak passwords.
- **Session Strategy:** Cryptographically random 256-bit opaque token stored as a SHA-256 hex digest in PostgreSQL `user_sessions` and transmitted in an `HttpOnly`, `SameSite=Lax` (and `Secure` under HTTPS / production) cookie (`grabpic_session`). Nothing sensitive is stored in `localStorage`.
- **CSRF & Origin Protection:** Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) authenticated via cookies validates both `Origin` against allowed origins and `X-CSRF-Token` against the session's bound CSRF token in constant time (`hmac.compare_digest`).

## Authorization & Multi-Organizer Isolation
- Every event, photo, upload batch, and QR route verifies `event.organizer_id == current_user.id` at both API and service layers.
- Object storage keys follow `events/<event_id>/originals/<photo_id>.<ext>` and retrieval checks `extract_event_id_from_key(key) == photo.event_id`.

## QR Token Security
- Public attendee tokens use 256-bit cryptographically random URL-safe strings (`secrets.token_urlsafe(32)`).
- Public lookups query strictly by SHA-256 hash (`event_access_tokens.token_hash`), rejecting revoked, expired, or inactive-event tokens.
- Reversible copies needed for authorized organizer QR re-rendering across restarts are stored AEAD-encrypted (`Fernet` via HKDF-SHA256 from `TOKEN_ENCRYPTION_KEY`/`SECRET_KEY`) — never plaintext in PostgreSQL.

## Storage & Upload Safety
- **Local Storage:** Strict key allowlist, path containment (`Path.resolve().is_relative_to(root)`), symlink traversal rejection across every ancestor component, and atomic file replacement.
- **Cloud Storage:** Private bucket configuration, server-side credentials, and short-lived single-object presigned URLs with post-upload verification.
- **Image Validation:** Content-Type + extension + Pillow bitstream verification (`probe.verify()`) + decompression bomb limits (`MAX_IMAGE_PIXELS`, `MAX_IMAGE_DIMENSION`) + safe EXIF parsing.

## Redacted Structured Logging
- Structured JSON logs include `request_id`, `user_id`, `event_id`, and `storage_provider` while scrubbing keys matching passwords, tokens, cookies, access keys, secrets, selfie payloads, embeddings, and presigned URL query signatures (`X-Amz-Signature`, etc.).
