"""Event-scoped selfie search, consent, session management, and temporary privacy cleanup."""

from app.services.search.rate_limit import enforce_public_rate_limit, reset_in_memory_rate_limits
from app.services.search.service import (
    CONSENT_PURPOSE,
    FACE_PROCESSING_EXPLANATION,
    RETENTION_POLICY_EXPLANATION,
    SCORE_DISCLAIMER,
    authorize_search_photo_fetch,
    build_consent_notice,
    cleanup_stale_temp_selfies_and_expired_sessions,
    execute_event_selfie_search,
    get_search_session_results,
    get_search_session_status,
    hash_search_token,
    record_public_consent,
    resolve_public_event_access,
    sign_search_media_url,
    verify_active_search_session,
    verify_search_media_signature,
)

__all__ = [
    "CONSENT_PURPOSE",
    "FACE_PROCESSING_EXPLANATION",
    "RETENTION_POLICY_EXPLANATION",
    "SCORE_DISCLAIMER",
    "authorize_search_photo_fetch",
    "build_consent_notice",
    "cleanup_stale_temp_selfies_and_expired_sessions",
    "enforce_public_rate_limit",
    "execute_event_selfie_search",
    "get_search_session_results",
    "get_search_session_status",
    "hash_search_token",
    "record_public_consent",
    "reset_in_memory_rate_limits",
    "resolve_public_event_access",
    "sign_search_media_url",
    "verify_active_search_session",
    "verify_search_media_signature",
]
