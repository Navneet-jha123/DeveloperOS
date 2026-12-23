"""Password hashing.

Uses ``hashlib.scrypt`` from the standard library. No third-party crypto
dependency is needed, and scrypt is a memory-hard KDF that is a reasonable
choice for a single-user local application.

Stored format (one line, no delimiters that can appear in base64)::

    scrypt$<n>$<r>$<p>$<base64 salt>$<base64 hash>

The parameters are stored per hash so they can be raised later without
invalidating existing passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_N = 2**14  # CPU/memory cost
_R = 8
_P = 1
_DKLEN = 32
_SALT_BYTES = 16


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.b64decode(value.encode("ascii"))


def hash_password(password: str) -> str:
    """Return a salted, encoded scrypt hash for ``password``."""
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN
    )
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time verification of ``password`` against a stored hash."""
    if not password or not encoded:
        return False
    try:
        scheme, n_raw, r_raw, p_raw, salt_raw, hash_raw = encoded.split("$")
        if scheme != "scrypt":
            return False
        salt = _unb64(salt_raw)
        expected = _unb64(hash_raw)
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_raw),
            r=int(r_raw),
            p=int(p_raw),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, expected)


def needs_rehash(encoded: str) -> bool:
    """True when a stored hash uses weaker parameters than the current policy."""
    try:
        scheme, n_raw, r_raw, p_raw, *_ = encoded.split("$")
    except ValueError:
        return True
    return scheme != "scrypt" or (int(n_raw), int(r_raw), int(p_raw)) != (_N, _R, _P)
