"""Token generation, hashing and comparison.

Two kinds of secret are issued:

* **Session tokens** — bearer tokens for authenticated users/devices.
* **Pairing codes** — short-lived, single-use, human-transcribable codes.

Neither is ever stored in plaintext. The database keeps
``sha256(secret)`` only, so a database leak does not leak usable credentials.
Secrets are generated with ``secrets`` and compared with ``hmac.compare_digest``.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string

# Ambiguous glyphs (0/O, 1/I/L) removed so a pairing code read off a screen is
# unambiguous when typed into a phone.
_CODE_ALPHABET = "".join(
    c for c in string.ascii_uppercase + string.digits if c not in "O1IL0"
)

SESSION_TOKEN_BYTES = 32
DEVICE_TOKEN_BYTES = 32
CODE_LENGTH = 8

SESSION_TOKEN_PREFIX = "devos_"
DEVICE_TOKEN_PREFIX = "devd_"


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def new_session_token() -> tuple[str, str]:
    """Return ``(plaintext, sha256)`` for a new session token."""
    token = SESSION_TOKEN_PREFIX + secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    return token, _hash(token)


def new_device_token() -> tuple[str, str]:
    """Return ``(plaintext, sha256)`` for a new device token."""
    token = DEVICE_TOKEN_PREFIX + secrets.token_urlsafe(DEVICE_TOKEN_BYTES)
    return token, _hash(token)


def new_pairing_code() -> str:
    """Return a single-use pairing code, formatted as ``XXXX-XXXX``."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:]}"


def hash_secret(secret: str) -> str:
    """Hash any secret for storage."""
    return _hash(secret)


def normalise_pairing_code(code: str) -> str:
    """Strip formatting and upper-case so ``abcd-efgh`` matches ``ABCDEFGH``."""
    return "".join(ch for ch in code.upper() if ch.isalnum())


def hash_pairing_code(code: str) -> str:
    return _hash(normalise_pairing_code(code))


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)


def token_preview(token_hash: str) -> str:
    """A short, non-secret label derived from a stored hash, for the UI."""
    return token_hash[:12]
