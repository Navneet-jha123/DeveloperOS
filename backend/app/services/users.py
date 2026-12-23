"""User service and bootstrap.

There is exactly one owner account in this personal deployment, created lazily
on first start. The bootstrap password is generated with ``secrets`` and written
**once** to a local secrets file outside Dropbox
(``%LOCALAPPDATA%\\DeveloperOS\\secrets\\bootstrap.txt``) so the user can log in
the first time. It is never logged and never stored in the database in plaintext.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database
from app.security.passwords import hash_password
from app.security.tokens import new_pairing_code

logger = logging.getLogger(__name__)

DEFAULT_USERNAME = "owner"


@dataclass(slots=True)
class User:
    id: str
    username: str
    password_hash: str
    display_name: str
    role: str
    is_active: int
    failed_attempts: int
    locked_until: str | None
    last_login_at: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "User":
        return cls(
            id=row["id"],
            username=row["username"],
            password_hash=row["password_hash"],
            display_name=row["display_name"],
            role=row["role"],
            is_active=int(row["is_active"]),
            failed_attempts=int(row["failed_attempts"]),
            locked_until=row["locked_until"],
            last_login_at=row["last_login_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class AccountLockedError(AppError):
    status_code = 423
    code = "ACCOUNT_LOCKED"


class InvalidCredentialsError(AppError):
    status_code = 401
    code = "INVALID_CREDENTIALS"


class UserService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get_by_username(self, username: str) -> User | None:
        row = self._db.fetch_one(
            "SELECT * FROM users WHERE username = ?", (username.strip().lower(),)
        )
        return User.from_row(row) if row else None

    def get(self, user_id: str) -> User:
        row = self._db.fetch_one("SELECT * FROM users WHERE id = ?", (user_id,))
        if row is None:
            raise NotFoundError("User not found", code="USER_NOT_FOUND")
        return User.from_row(row)

    def create(
        self, username: str, password: str, *, display_name: str = "", role: str = "owner"
    ) -> User:
        now = utc_now_iso()
        user_id = new_id("usr")
        self._db.execute(
            "INSERT INTO users (id, username, password_hash, display_name, role, is_active, "
            "failed_attempts, locked_until, last_login_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, NULL, NULL, ?, ?)",
            (
                user_id,
                username.strip().lower(),
                hash_password(password),
                display_name or username,
                role,
                now,
                now,
            ),
        )
        return self.get(user_id)

    def set_password(self, user_id: str, password: str) -> None:
        self._db.execute(
            "UPDATE users SET password_hash = ?, failed_attempts = 0, locked_until = NULL, "
            "updated_at = ? WHERE id = ?",
            (hash_password(password), utc_now_iso(), user_id),
        )

    def register_failed_attempt(self, user_id: str, *, lock_after: int, lock_seconds: int) -> None:
        row = self._db.fetch_one("SELECT failed_attempts FROM users WHERE id = ?", (user_id,))
        if row is None:
            return
        attempts = int(row["failed_attempts"]) + 1
        locked_until = None
        if attempts >= lock_after:
            from datetime import timedelta

            from app.core.utils import utc_now

            locked_until = (utc_now() + timedelta(seconds=lock_seconds)).isoformat(
                timespec="milliseconds"
            )
            logger.warning("Account %s locked until %s after %s failed attempts", user_id, locked_until, attempts)
        self._db.execute(
            "UPDATE users SET failed_attempts = ?, locked_until = ?, updated_at = ? WHERE id = ?",
            (attempts, locked_until, utc_now_iso(), user_id),
        )

    def clear_failed_attempts(self, user_id: str) -> None:
        self._db.execute(
            "UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = ?, "
            "updated_at = ? WHERE id = ?",
            (utc_now_iso(), utc_now_iso(), user_id),
        )

    def count(self) -> int:
        row = self._db.fetch_one("SELECT COUNT(*) AS n FROM users")
        return int(row["n"]) if row else 0


def bootstrap_owner(db: Database, settings: Settings) -> str | None:
    """Ensure the owner account exists.

    Returns the generated bootstrap password **only** on the run that created
    the account, so the caller can write it to the local secrets file. On later
    runs it returns ``None``.
    """
    service = UserService(db)
    if service.count() > 0:
        return None

    password = _generate_bootstrap_password()
    user = service.create(DEFAULT_USERNAME, password, display_name="Owner", role="owner")
    logger.info("Created bootstrap owner account %s (%s)", DEFAULT_USERNAME, user.id)

    _write_bootstrap_secret(settings, password)
    return password


def _generate_bootstrap_password() -> str:
    # 4 8-char groups: typable off a screen, ~128 bits of entropy.
    groups = [new_pairing_code().replace("-", "") for _ in range(4)]
    return "-".join(groups)


def _write_bootstrap_secret(settings: Settings, password: str) -> None:
    """Write the one-time bootstrap password to a local, non-synced file."""
    secrets_dir = settings.runtime_root / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    path = secrets_dir / "bootstrap.txt"

    # Restrict to the current user where the platform supports it.
    body = (
        "Developer OS — one-time bootstrap credentials\n"
        "Delete this file after your first login.\n\n"
        f"username: {DEFAULT_USERNAME}\n"
        f"password: {password}\n"
    )
    path.write_text(body, encoding="utf-8")
    try:  # pragma: no cover - POSIX only
        import os

        os.chmod(path, 0o600)
    except Exception:
        pass
    logger.warning("Bootstrap credentials written to %s — delete after first login", path)
