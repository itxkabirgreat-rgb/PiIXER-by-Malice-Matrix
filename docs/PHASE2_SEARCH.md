# GRABPIC Phase 2 — Event-Scoped Selfie Search & API Contracts (Part 3)

## 1. End-to-End Attendee Search Flow

1. **QR / Event Resolution (`GET /api/public/events/{token}`):**
   - Resolves public QR token by SHA-256 hash (`resolve_public_event_by_token`), ensuring active non-revoked/unexpired token and `event.status == "active"`.
   - Returns safe event summary alongside `public_slug`, `phase2_ready=true`, and `consent_notice` explaining local face processing, 128-d embeddings, purpose, zero-retention policy, and cosine similarity scoring before consent is requested.
2. **Explicit Consent (`POST /api/public/events/{event_slug}/consent`):**
   - Validates active `Event` and active `EventAccessToken` (`X-Event-Token` header, `event_token` body/query, or path token), enforcing `event.public_slug == event_slug` when slug + token are both provided.
   - Rejects `accepted=false` (`403 consent_rejected`) and mismatched `consent_version` (`422 invalid_consent_version`).
   - Records `SearchSession` in PostgreSQL (`search_sessions`) with 256-bit random `search_token` stored solely as SHA-256 `session_token_hash`, `consent_version`, `consented_at`, and short TTL (`search_session_ttl_seconds=900`).
3. **Selfie Search (`POST /api/public/events/{event_slug}/search`):**
   - Validates rate limit, event & token authorization, and active consented `SearchSession` (`X-Search-Token` / `search_token`) OR inline `consent_accepted=true` + `consent_version` form fields.
   - Enforces max selfie byte limit (`search_selfie_max_file_bytes=10 MiB`), safe Pillow decoding, EXIF orientation correction, and bomb guards inside transient memory and `managed_selfie_temp_dir`.
   - Detects all faces using local YuNet (`detect_faces`):
     - `0` faces -> `422 selfie_no_face_detected`
     - `>= 2` faces -> `422 multiple_selfie_faces` (prompts for single-person selfie)
     - Face below minimum size -> `422 selfie_face_too_small`
     - Blur/exposure/bounds quality rejection -> `422 selfie_quality_rejected`
   - Aligns the single face (`112x112` BGR via `align_face`), generates L2-normalized 128-d SFace vector (`extract_face_embedding`), and validates vector finiteness/dimension/norm (`validate_embedding_vector`).
   - Checks indexed model compatibility upfront (`incompatible_embedding_model` `409` if event faces use incompatible model/checksum/preprocessing version).
   - Executes exact `pgvector` cosine similarity query (`search_event_faces_exact_async`) constrained strictly in PostgreSQL SQL by `WHERE faces.event_id = :event_id` and compatible model provenance + `similarity >= threshold`.
   - Groups matched faces by original `photo_id`, sets `match_score = max(similarity)` and `matched_face_count = count`, deduplicates photos sorted descending (`(-match_score, photo_id)`), caps results at `search_max_results` (`100`), persists matched pointers in `search_session_matches` (`ON DELETE CASCADE`), and deletes/zeros temporary selfie data cleanly in `finally:`.
   - Returns paginated matches with short-lived HMAC-signed `thumbnail_url` & `download_url`.
4. **Status, Pagination & Authorized Media Access:**
   - `GET /api/public/search/{search_id}/status` — returns short-lived session state & `temp_cleaned` boolean (requires `X-Search-Token` / `search_token`).
   - `GET /api/public/search/{search_id}/results?limit=50&offset=0` — returns paginated matched photo pointers with fresh expiring signed URLs (`url_expires_at`).
   - `GET /api/public/search/{search_id}/photos/{photo_id}?variant=thumbnail|original&exp=...&sig=...` — verifies HMAC signature, clock expiry, active `SearchSession`, active `Event` & `EventAccessToken`, and existence in `search_session_matches` before reading bytes through Phase 1 `StorageRegistry` (`local` or `s3`).

## 2. Similarity Thresholds & Indexing Status Disclosure
- **Conservative Threshold Defaults:**
  - `SEARCH_SIMILARITY_THRESHOLD=0.45` (favors precision to avoid revealing another person's private event photos).
  - `SEARCH_MIN_SIMILARITY_THRESHOLD=0.35` (hard server-side floor blocking low-threshold gallery enumeration requests).
- **Accurate Score Labeling:** Results label scores explicitly as `score_type="cosine_similarity"` with disclaimer `"match_score is cosine similarity between normalized facial embeddings (not a probability); thresholds favor high precision to avoid revealing another person's private photos, and matches are not guaranteed perfect."` Formal threshold calibration with external labeled pairs belongs to **Part 4**.
- **Public Index Readiness (`index_status`):** Reports `"empty"`, `"indexing_in_progress"`, `"partial"`, or `"complete"` without exposing total gallery photo or face counts.

## 3. Explicit Error Mapping Contract

| Condition | HTTP Status | `error_code` | Retryable |
| :--- | :---: | :--- | :---: |
| Event not found | `404` | `event_not_found` | No |
| Missing access token on slug | `401` | `event_access_token_required` | No |
| Invalid access token | `404` | `invalid_event_token` | No |
| Token belongs to different slug | `403` | `event_slug_mismatch` | No |
| Revoked / expired QR access token | `403` | `event_token_revoked` / `event_token_expired` | No |
| Event inactive / draft / deleting | `403` | `event_inactive` | No |
| Missing / rejected consent | `403` | `consent_required` / `consent_rejected` | No |
| Unsupported consent version | `422` | `invalid_consent_version` | No |
| Missing / invalid / cross-event session token | `401` / `403` | `missing_search_session_token` / `invalid_search_session_token` / `cross_event_session_forbidden` | No |
| Expired / completed session reuse | `403` / `409` | `search_session_expired` / `search_session_already_completed` | No |
| Signed media URL expired / invalid / unmatched photo | `403` | `signed_url_expired` / `invalid_signed_url` / `photo_access_forbidden` | No |
| Rate limit exceeded | `429` | `rate_limit_exceeded` | Yes |
| Empty / corrupt / invalid image / bomb | `422` | `empty_image` / `image_decode_failed` / `unsupported_image_format` / `decompression_bomb` | No |
| Oversized selfie | `413` | `image_too_large` | No |
| Zero selfie faces / multiple selfie faces | `422` | `selfie_no_face_detected` / `multiple_selfie_faces` | No |
| Small or unreadable selfie face | `422` | `selfie_face_too_small` / `selfie_quality_rejected` | No |
| Incompatible model version in event index | `409` | `incompatible_embedding_model` | No |
| Vision models unavailable / degraded | `503` | `vision_model_unavailable` | Yes |
| Vector search database failure | `503` | `vector_search_failed` | Yes |
| Storage retrieval failure | `503` | `storage_retrieval_failed` | Yes |

All exceptions return sanitized JSON (`ErrorResponse`) via FastAPI exception handlers without exposing Python stack traces.

## 4. Test Verification (Part 3 + Full Suite)
- `backend\.venv\Scripts\ruff.exe check backend\app backend\migrations backend\tests`: **All checks passed** (`0` errors).
- `backend\.venv\Scripts\pytest.exe -c backend\pyproject.toml backend\tests -v`: **95 passed in 420.66s (07m00s)** (`0` failed, `0` skipped), including:
  - Phase 1 Gates A–F (`73` passed, including Alembic `0003 -> base -> 0003` downgrade/upgrade roundtrip)
  - Phase 2 Part 1 Vision (`12` passed)
  - Phase 2 Part 2 Embeddings/pgvector/Celery/Progress (`7` passed)
  - Phase 2 Part 3 Search/Consent/Errors/Privacy ([test_phase2_part3_search_privacy.py](file:///d:/grabpic/PiIXER-by-Malice-Matrix/backend/tests/test_phase2_part3_search_privacy.py): `3` passed end-to-end tests covering all Section 6 & 7 cases).

## Part 4 attendee interface and calibration

The attendee route at frontend/app/e/[token]/page.tsx now consumes the event disclosure, obtains consent through the consent API, uploads one selfie through the search API, and renders backend-provided loading, error, empty-result, indexing notice, and signed result states. The organizer event page consumes processing-status and processing-job APIs for actual counts, failures, and retries.

Calibration script: backend/scripts/evaluate_face_thresholds.py. Input is an external CSV with left_image,right_image,same_person columns. Keep consented source images outside production storage and the production database. No labeled pairs were available for this report; the 0.45 default remains an uncalibrated configurable threshold.
