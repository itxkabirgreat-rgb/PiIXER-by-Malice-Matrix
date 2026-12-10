"""Password policy enforcement and Argon2id hashing."""

from __future__ import annotations

import re

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.exceptions import ValidationAppError

_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

_COMMON_WEAK_PASSWORDS = frozenset(
    {
        "password",
        "password123",
        "password123!",
        "12345678",
        "qwerty123",
        "admin123",
        "letmein123",
        "welcome123",
    }
)


def validate_password_strength(password: str) -> None:
    """Enforce organizer password complexity rules."""
    if not password or len(password) < 8:
        raise ValidationAppError(
            "Password must be at least 8 characters long",
            error_code="weak_password",
        )
    if len(password) > 128:
        raise ValidationAppError(
            "Password must not exceed 128 characters",
            error_code="weak_password",
        )
    if password.strip().lower() in _COMMON_WEAK_PASSWORDS:
        raise ValidationAppError(
            "Password is too common; choose a stronger password",
            error_code="weak_password",
        )
    has_lower = bool(re.search(r"[a-z]", password))
    has_upper = bool(re.search(r"[A-Z]", password))
    has_digit = bool(re.search(r"\d", password))
    has_special = bool(re.search(r"[^A-Za-z0-9]", password))
    if not (has_lower and has_upper and has_digit and has_special):
        raise ValidationAppError(
            "Password must include uppercase, lowercase, a digit, and a special character",
            error_code="weak_password",
        )


def hash_password(password: str) -> str:
    """Hash a validated password with Argon2id."""
    validate_password_strength(password)
    return _HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Verify plaintext password against stored Argon2id hash."""
    if not password_hash or not password:
        return False
    try:
        return bool(_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Return True if stored Argon2id parameters should be upgraded."""
    try:
        return _HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False
