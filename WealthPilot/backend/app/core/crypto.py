"""PII protection: AES-256-GCM encryption + HMAC-SHA256 blind index + masking.

Stored ciphertext layout: key_id(1) | nonce(12) | ciphertext+tag(>=16)  -> always >= 29 bytes,
which is what the `pan_enc_not_plaintext` CHECK constraint relies on.
"""

import base64
import hashlib
import hmac
import os
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings

KEY_ID = 1  # bump when rotating keys; decrypt must then select by id


def _key(b64: str) -> bytes:
    raw = base64.b64decode(b64)
    if len(raw) != 32:
        raise ValueError("PII keys must be 32 bytes (base64 encoded)")
    return raw


def encrypt(plaintext: str) -> bytes:
    nonce = os.urandom(12)
    ct = AESGCM(_key(get_settings().pii_enc_key)).encrypt(nonce, plaintext.encode("utf-8"), None)
    return bytes([KEY_ID]) + nonce + ct


def decrypt(blob: bytes) -> str:
    blob = bytes(blob)
    if blob[0] != KEY_ID:
        raise ValueError("unknown PII key id")
    nonce, ct = blob[1:13], blob[13:]
    return AESGCM(_key(get_settings().pii_enc_key)).decrypt(nonce, ct, None).decode("utf-8")


def blind_index(value: str) -> bytes:
    """Deterministic keyed hash for equality lookups (value must be normalised by the caller)."""
    return hmac.new(
        _key(get_settings().pii_hmac_key), value.encode("utf-8"), hashlib.sha256
    ).digest()


def normalise_pan(pan: str) -> str:
    return re.sub(r"\s+", "", pan).upper()


def normalise_folio(folio: str) -> str:
    """Opaque string: strip spaces and '/' for matching only."""
    return re.sub(r"[\s/]+", "", folio).upper()


def mask(value: str, keep: int = 3) -> str:
    value = value.strip()
    if len(value) <= keep:
        return "X" * len(value)
    return "X" * (len(value) - keep) + value[-keep:]


PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def is_valid_pan(pan: str) -> bool:
    return bool(PAN_RE.match(normalise_pan(pan)))
