# GRABPIC Phase 2 — Temporary Selfie Privacy & Security Architecture (Part 3)

## 1. Biometric Consent & Data Minimization
- **Consent Before Processing:** Selfie search is blocked unless the user has either accepted consent via `POST /api/public/events/{event_slug}/consent` (`accepted=true`, matching `SEARCH_CONSENT_VERSION="v1-2026-12"`) or passed explicit inline consent fields on search.
- **Transparent Disclosure:** `build_consent_notice()` explains automated local face detection & alignment (YuNet + SFace), temporary 128-d vector extraction, strict single-event purpose, immediate selfie/embedding deletion, and non-probability similarity disclaimers before consent is granted.
- **No Unrelated Biometric Profiling:** Part 1–3 components strictly exclude age, gender, demographic, ethnicity, or emotion classification.
- **Minimal Session Metadata:** `search_sessions` records only `event_id`, `event_access_token_id`, `session_token_hash`, `consent_accepted`, `consent_version`, `consented_at`, `status`, `result_count`, `threshold_used`, model provenance labels (family/version/preprocessing), lifecycle timestamps, and `temp_cleaned_at`. No raw IP addresses, selfie bytes, crops, or embeddings are persisted.

## 2. Zero-Retention Handling of Selfies & Temporary Embeddings
- **Isolated Transient Workspace:** Selfies are read into memory capped at `SEARCH_SELFIE_MAX_FILE_BYTES` (`10 MiB`) and processed inside an isolated temp directory (`<system_temp>/grabpic_selfie_tmp/grabpic_selfie_*`).
- **Guaranteed Exclusion:** Selfies are never persisted to `LocalStorageBackend`, `S3StorageBackend`, `photos`, `upload_batches`, or `faces`.
- **Immediate Wipe on Success & Failure:** In `execute_event_selfie_search()`, `_wipe_sensitive_buffers()` overwrites transient `bytearray` and writable NumPy arrays (`bgr_image`, aligned crop, and embedding vector) with zeros inside `finally:`, `managed_selfie_temp_dir` deletes temp directories recursively even on exceptions, and `temp_cleaned_at` timestamps cleanup completion.
- **Crash-Recovery & Retention Sweeper:** `cleanup_stale_temp_selfies_and_sessions_sync` / `cleanup_stale_temp_selfies_and_expired_sessions` (exposed via Celery tasks `grabpic.recover_stale_jobs` and `grabpic.cleanup_search_privacy`) deletes orphaned `grabpic_selfie_*` folders older than `SEARCH_TEMP_STALE_SECONDS` (`300s`), transitions expired `SearchSession` rows (`expires_at <= now()`) to `"expired"`, deletes child `SearchSessionMatch` pointers, and purges old expired sessions past retention TTL.

## 3. Session Security, Token Hashing & Anti-Enumeration
- **SHA-256 Hashed Tokens & Constant-Time Checks:** Both `EventAccessToken` and `SearchSession` store 256-bit cryptographically random URL-safe secrets solely as SHA-256 digests (`session_token_hash`), verified with `hmac.compare_digest()`.
- **Continuous Revocation Binding:** `verify_active_search_session()` and `authorize_search_photo_fetch()` validate that the session's parent `Event` remains `"active"` and its issuing `EventAccessToken` remains `"active"`, unrevoked, and unexpired. Rotating a QR link or deactivating an event immediately invalidates outstanding search sessions and temporary signed photo URLs.
- **Short-Lived Expiring Media URLs (`120s` default):** `sign_search_media_url()` signs `(search_id, photo_id, variant, exp)` via HMAC-SHA256 capped by `session.expires_at`. `GET /api/public/search/{search_id}/photos/{photo_id}` rejects expired URLs (`signed_url_expired`), tampered signatures (`invalid_signed_url`), unmatched `photo_id` values (`photo_access_forbidden`), and expired sessions (`search_session_expired`). This works identically across both local filesystem storage and private S3/R2 buckets.
- **Anti-Enumeration Controls:**
  - Server enforces `SEARCH_MIN_SIMILARITY_THRESHOLD=0.35` so callers cannot pass `threshold=-1.0` to list an entire event gallery.
  - Public responses never expose unmatched photos, total face counts, or raw embeddings (`Face.embedding` is omitted from all DTOs and SELECT projections).
- **Cross-Event & Organizer Isolation:**
  - All vector search queries include `WHERE faces.event_id = :event_id` in PostgreSQL SQL (no global vector search).
  - Deleting a `Photo` or `Event` cleanly cascades deletion to `faces`, `search_sessions`, and `search_session_matches`.

## 4. Redacted Logging & Rate Limiting
- **Log Redaction (`backend/app/core/logging.py`):** Structured JSON formatter strips fields containing `password`, `token`, `secret`, `signed_url`, `presigned`, `embedding`, `vector`, `biometric`, `face_crop`, `selfie`, `csrf`, and scrubs URL signature query parameters (`X-Amz-Signature`, etc.). Tests capture logs with `caplog` and verify zero token or raw selfie leaks.
- **Privacy-Preserving Rate Limiting (`backend/app/services/search/rate_limit.py`):** Redis fixed-window limiter keys counters by `SHA-256(client_host)[:24]` per scope (`consent`, `search`, `search_status`, `search_results`, `search_media`) rather than storing raw IPs, returning HTTP `429 rate_limit_exceeded` beyond `SEARCH_RATE_LIMIT_REQUESTS` (`20`) per `SEARCH_RATE_LIMIT_WINDOW_SECONDS` (`60s`).

## 5. Known Privacy & Security Limitations (Honest Scope)
1. **Fallback Rate Limiter Scope:** If Redis becomes unreachable, `rate_limit.py` falls back to per-process in-memory buckets (`_MEMORY_COUNTERS`), which enforce limits per worker process rather than globally across replicas until Redis recovers.
2. **Proxy IP Trust:** Rate limiting hashes X-Forwarded-For first hop. The included Nginx config now overwrites this header from the direct remote address, preventing caller-controlled first-hop values through that proxy. Other ingress proxies must do the same; external TLS termination is still required for public deployment.
3. **Model Threshold Calibration Pending:** Similarity threshold (`0.45`) and minimum floor (`0.35`) are conservative uncalibrated defaults until **Part 4** runs formal evaluation on consented labeled image pairs.
4. **QR Token Possession Model:** Public attendee access grants event search capability to holders of the active QR token; event organizers can rotate or revoke tokens anytime via `POST /api/events/{event_id}/qr/regenerate` or deactivate the event.

## Part 4 operational notes

The recovery/cleanup task is scheduled every minute by Celery Beat and the Compose stack starts a single scheduler service. The scheduler and worker were added to the local Compose topology; runtime health and cleanup still require the blocked test gates to be rerun.

The current attendee UI displays the API-provided consent notice before allowing search. Consent is recorded immediately before the selfie request. No real-world labeled evaluation or privacy certification is claimed.
