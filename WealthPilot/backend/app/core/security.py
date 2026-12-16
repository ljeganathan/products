"""Password hashing (Argon2id), password policy and opaque session tokens.
Sessions are random 256-bit tokens kept server-side as a SHA-256 hash, so a database leak does not leak a usable
token and any session can be revoked. The token travels only in an httpOnly, SameSite=Strict cookie."""

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.errors import ServiceError

_hasher = PasswordHasher()  # argon2-cffi defaults are Argon2id with RFC 9106 low-memory parameters
_DUMMY = _hasher.hash(
    "not-a-real-password"
)  # so unknown emails cost the same time as wrong passwords
MIN_LENGTH = 10
_COMMON = {
    "password", "password1", "password123", "1234567890", "qwertyuiop", "iloveyou12", "welcome123",
    "admin12345", "letmein123", "abcdefghij", "0123456789", "wealthpilot",
}  # fmt: skip


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    """Constant-ish time whether or not the account exists."""
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    return _hasher.check_needs_rehash(stored)


def check_password_policy(password: str, email: str | None = None) -> None:
    """Length over complexity rules (NIST 800-63B): long, not trivially guessable, not the email."""
    if not isinstance(password, str) or len(password) < MIN_LENGTH:
        raise ServiceError("WEAK_PASSWORD", f"Use at least {MIN_LENGTH} characters", 422)
    if len(password) > 128:
        raise ServiceError("WEAK_PASSWORD", "Use at most 128 characters", 422)
    low = password.lower()
    if low in _COMMON or len(set(low)) < 4:
        raise ServiceError(
            "WEAK_PASSWORD", "That password is too easy to guess. Try a few unrelated words.", 422
        )
    if email and (
        low == email.lower() or email.split("@")[0].lower() in low and len(email.split("@")[0]) >= 4
    ):
        raise ServiceError("WEAK_PASSWORD", "The password should not contain your email name", 422)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
