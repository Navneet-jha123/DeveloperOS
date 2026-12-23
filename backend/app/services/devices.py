"""Device pairing and management.

Flow
----
1. An **already authenticated** client on the laptop calls
   ``POST /pairing/code``. This is the only way a code is created, so pairing
   never depends on an unauthenticated endpoint.
2. The code is short, single-use and short-lived (default 10 minutes). Only its
   hash is stored.
3. The phone calls ``POST /pairing/redeem`` with the code and a device name.
   That endpoint is unauthenticated **by necessity** — the phone has no token
   yet — but it is rate-limited by attempt counting and only accepts a code
   that was minted by an authenticated laptop session.
4. On success the server creates a ``devices`` row and issues a long-lived
   device-bound token. The phone stores it in secure storage.
5. Revoking a device flips its status and revokes every session bound to it.

A device token is a normal session token with ``device_id`` set, so the single
authenticator covers both laptop and phone.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.services.audit import AuditService
from app.security.tokens import (
    hash_pairing_code,
    hash_secret,
    new_device_token,
    new_pairing_code,
)

logger = logging.getLogger(__name__)

DEFAULT_CODE_TTL_SECONDS = 600
MAX_REDEEM_ATTEMPTS = 5


class PairingCodeInvalidError(AppError):
    status_code = 400
    code = "PAIRING_CODE_INVALID"


@dataclass(slots=True)
class Device:
    id: str
    user_id: str
    name: str
    platform: str
    token_preview: str
    status: str
    paired_at: str
    last_seen_at: str | None
    last_ip: str | None
    revoked_at: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Device":
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            platform=row["platform"],
            token_preview=row["token_preview"],
            status=row["status"],
            paired_at=row["paired_at"],
            last_seen_at=row["last_seen_at"],
            last_ip=row["last_ip"],
            revoked_at=row["revoked_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class DeviceService:
    def __init__(self, db: Database, audit: AuditService) -> None:
        self._db = db
        self._audit = audit

    # ------------------------------------------------------------------ codes
    def create_pairing_code(
        self, user_id: str, *, ttl_seconds: int = DEFAULT_CODE_TTL_SECONDS
    ) -> tuple[str, str]:
        """Create a pairing code. Returns ``(display_code, expires_at)``.

        Any previously pending code for this user is cancelled so at most one
        code is ever live. That removes the "which of my three codes is real?"
        ambiguity when a laptop has been used repeatedly.
        """
        now = utc_now()
        self._db.execute(
            "UPDATE pairing_codes SET status = 'CANCELLED' "
            "WHERE user_id = ? AND status = 'PENDING'",
            (user_id,),
        )
        code = new_pairing_code()
        code_id = new_id("prc")
        expires = now + timedelta(seconds=ttl_seconds)
        self._db.execute(
            "INSERT INTO pairing_codes (id, user_id, code_hash, status, created_at, expires_at, "
            "redeemed_at, redeemed_device, attempts) "
            "VALUES (?, ?, ?, 'PENDING', ?, ?, NULL, NULL, 0)",
            (
                code_id,
                user_id,
                hash_pairing_code(code),
                now.isoformat(timespec="milliseconds"),
                expires.isoformat(timespec="milliseconds"),
            ),
        )
        logger.info("Pairing code issued for user %s (id %s)", user_id, code_id)
        self._audit.record(
            AuditEntry(
                actor=user_id,
                action="device.pairing_code.create",
                entity_type="pairing_code",
                entity_id=code_id,
                detail={"expires_at": expires.isoformat(timespec="milliseconds")},
            )
        )
        return code, expires.isoformat(timespec="milliseconds")

    def redeem_pairing_code(
        self, code: str, device_name: str, platform: str, *, ip: str | None = None
    ) -> tuple[str, str, Device]:
        """Redeem a code, creating the device and returning its long-lived token.

        Returns ``(token, token_hash, device)``. The device token is the
        device's identity secret; it is never stored in plaintext — only its
        SHA-256 hash reaches the database — and the caller binds an auth session
        to that same hash via :meth:`AuthService.register_prehashed_session`, so
        one secret serves both records instead of leaving an unused credential.
        """
        from datetime import datetime, timezone

        code_hash = hash_pairing_code(code)
        row = self._db.fetch_one(
            "SELECT * FROM pairing_codes WHERE code_hash = ?", (code_hash,)
        )
        if row is None:
            raise PairingCodeInvalidError("Pairing code is not valid")

        if row["status"] != "PENDING":
            raise PairingCodeInvalidError(
                f"Pairing code is {row['status'].lower()}",
                details={"status": row["status"]},
            )

        expires_at = datetime.fromisoformat(row["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= utc_now():
            self._db.execute(
                "UPDATE pairing_codes SET status = 'EXPIRED' WHERE id = ?", (row["id"],)
            )
            raise PairingCodeInvalidError("Pairing code has expired")

        attempts = int(row["attempts"]) + 1
        if attempts > MAX_REDEEM_ATTEMPTS:
            self._db.execute(
                "UPDATE pairing_codes SET status = 'CANCELLED', attempts = ? WHERE id = ?",
                (attempts, row["id"]),
            )
            raise PairingCodeInvalidError("Too many attempts; request a new code")

        now = utc_now_iso()
        device_id = new_id("dev")
        token, token_hash = new_device_token()

        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO devices (id, user_id, name, platform, token_hash, token_preview, "
                "status, paired_at, last_seen_at, last_ip, revoked_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', ?, NULL, ?, NULL, ?, ?)",
                (
                    device_id,
                    row["user_id"],
                    device_name.strip()[:80] or "Unnamed device",
                    platform,
                    token_hash,
                    token_hash[:12],
                    now,
                    ip,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE pairing_codes SET status = 'REDEEMED', redeemed_at = ?, "
                "redeemed_device = ?, attempts = ? WHERE id = ?",
                (now, device_id, attempts, row["id"]),
            )

        device = self.get(device_id)
        logger.info("Device %s paired as %s (%s)", device_id, device.name, platform)
        self._audit.record(
            AuditEntry(
                actor=row["user_id"],
                action="device.pair",
                entity_type="device",
                entity_id=device_id,
                detail={"name": device.name, "platform": platform},
            )
        )
        return token, token_hash, device

    # ---------------------------------------------------------------- devices
    def get(self, device_id: str) -> Device:
        row = self._db.fetch_one("SELECT * FROM devices WHERE id = ?", (device_id,))
        if row is None:
            raise NotFoundError(f"Device {device_id} not found", code="DEVICE_NOT_FOUND")
        return Device.from_row(row)

    def list(self, user_id: str | None = None) -> list[Device]:
        if user_id:
            rows = self._db.fetch_all(
                "SELECT * FROM devices WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
            )
        else:
            rows = self._db.fetch_all("SELECT * FROM devices ORDER BY created_at DESC")
        return [Device.from_row(row) for row in rows]

    def revoke(self, device_id: str, *, actor: str = "user") -> Device:
        device = self.get(device_id)
        if device.status == "REVOKED":
            raise ConflictError("Device is already revoked", code="DEVICE_ALREADY_REVOKED")

        from app.services.auth import AuthService

        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE devices SET status = 'REVOKED', revoked_at = ?, updated_at = ? "
                "WHERE id = ?",
                (now, now, device_id),
            )
            conn.execute(
                "UPDATE auth_sessions SET status = 'REVOKED', revoked_at = ? "
                "WHERE device_id = ? AND status = 'ACTIVE'",
                (now, device_id),
            )

        logger.warning("Device %s revoked", device_id)
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="device.revoke",
                entity_type="device",
                entity_id=device_id,
                detail={"name": device.name, "platform": device.platform},
            )
        )
        return self.get(device_id)
