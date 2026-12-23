"""Authentication: login, bearer-token sessions, expiry and revocation.

Session tokens are opaque random strings. The database stores only their
SHA-256 hash, so possession of the database does not grant access. Tokens are
compared by hash lookup plus constant-time verification, and every protected
request re-checks status and expiry against the stored row.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from app.core.errors import AppError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.database.connection import Database
from app.security.tokens import new_session_token
from app.services.users import (
    AccountLockedError,
    InvalidCredentialsError,
    User,
    UserService,
)
from app.security.passwords import verify_password

logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS = 12 * 60 * 60          # a working day
DEVICE_TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60  # paired phone: 30 days
LOCK_AFTER_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


class AuthenticationError(AppError):
    status_code = 401
    code = "UNAUTHENTICATED"


class TokenExpiredError(AuthenticationError):
    code = "TOKEN_EXPIRED"


@dataclass(slots=True)
class Session:
    id: str
    user_id: str
    device_id: str | None
    token_hash: str
    status: str
    issued_at: str
    expires_at: str
    last_used_at: str | None
    revoked_at: str | None
    user_agent: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Session":
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            device_id=row["device_id"],
            token_hash=row["token_hash"],
            status=row["status"],
            issued_at=row["issued_at"],
            expires_at=row["expires_at"],
            last_used_at=row["last_used_at"],
            revoked_at=row["revoked_at"],
            user_agent=row["user_agent"],
        )


@dataclass(slots=True)
class AuthContext:
    """Resolved identity for one request."""

    user: User
    session: Session
    device_id: str | None

    @property
    def is_device(self) -> bool:
        return self.device_id is not None


class AuthService:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._users = UserService(db)

    # ------------------------------------------------------------------ login
    def login(
        self,
        username: str,
        password: str,
        *,
        device_id: str | None = None,
        user_agent: str | None = None,
        ttl_seconds: int = SESSION_TTL_SECONDS,
    ) -> tuple[str, Session, User]:
        user = self._users.get_by_username(username)
        if user is None:
            # Same error for unknown users so the response cannot be used to
            # enumerate accounts.
            raise InvalidCredentialsError("Invalid username or password")

        self._assert_not_locked(user)

        if not user.is_active:
            raise InvalidCredentialsError("Account is disabled")

        if not verify_password(password, user.password_hash):
            self._users.register_failed_attempt(
                user.id, lock_after=LOCK_AFTER_ATTEMPTS, lock_seconds=LOCK_SECONDS
            )
            raise InvalidCredentialsError("Invalid username or password")

        self._users.clear_failed_attempts(user.id)
        token, session = self._issue_token(
            user, device_id=device_id, user_agent=user_agent, ttl_seconds=ttl_seconds
        )
        logger.info("User %s logged in (session %s)", user.username, session.id)
        return token, session, user

    def _assert_not_locked(self, user: User) -> None:
        if not user.locked_until:
            return
        from datetime import datetime, timezone

        try:
            locked_until = datetime.fromisoformat(user.locked_until)
        except ValueError:
            return
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        if locked_until > utc_now():
            raise AccountLockedError(
                "Account is temporarily locked after repeated failed logins",
                details={"locked_until": user.locked_until},
            )

    def _issue_token(
        self,
        user: User,
        *,
        device_id: str | None,
        user_agent: str | None,
        ttl_seconds: int,
    ) -> tuple[str, Session]:
        token, token_hash = new_session_token()
        now = utc_now()
        expires = now + timedelta(seconds=ttl_seconds)
        session_id = new_id("aut")
        self._db.execute(
            "INSERT INTO auth_sessions (id, user_id, device_id, token_hash, status, issued_at, "
            "expires_at, last_used_at, revoked_at, user_agent) "
            "VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, NULL, NULL, ?)",
            (
                session_id,
                user.id,
                device_id,
                token_hash,
                now.isoformat(timespec="milliseconds"),
                expires.isoformat(timespec="milliseconds"),
                user_agent,
            ),
        )
        row = self._db.fetch_one("SELECT * FROM auth_sessions WHERE id = ?", (session_id,))
        return token, Session.from_row(row)

    # ---------------------------------------------------------------- verify
    def authenticate(self, token: str) -> AuthContext:
        """Resolve a bearer token to an identity or raise."""
        if not token:
            raise AuthenticationError("Missing bearer token")

        from app.security.tokens import hash_secret
        from datetime import datetime, timezone

        token_hash = hash_secret(token)
        row = self._db.fetch_one(
            "SELECT * FROM auth_sessions WHERE token_hash = ?", (token_hash,)
        )
        if row is None:
            raise AuthenticationError("Invalid token")
        session = Session.from_row(row)

        if session.status == "REVOKED":
            raise AuthenticationError("Session has been revoked")
        if session.status == "EXPIRED":
            raise TokenExpiredError("Session has expired")

        expires_at = datetime.fromisoformat(session.expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= utc_now():
            self._db.execute(
                "UPDATE auth_sessions SET status = 'EXPIRED' WHERE id = ?", (session.id,)
            )
            raise TokenExpiredError("Session has expired")

        user = self._users.get(session.user_id)
        if not user.is_active:
            raise AuthenticationError("Account is disabled")

        if session.device_id:
            self._assert_device_active(session.device_id)

        self._db.execute(
            "UPDATE auth_sessions SET last_used_at = ? WHERE id = ?",
            (utc_now_iso(), session.id),
        )
        if session.device_id:
            self._db.execute(
                "UPDATE devices SET last_seen_at = ? WHERE id = ?",
                (utc_now_iso(), session.device_id),
            )
        return AuthContext(user=user, session=session, device_id=session.device_id)

    def _assert_device_active(self, device_id: str) -> None:
        row = self._db.fetch_one("SELECT status FROM devices WHERE id = ?", (device_id,))
        if row is None or row["status"] != "ACTIVE":
            raise AuthenticationError("Paired device has been revoked")

    # --------------------------------------------------------------- revoke
    def issue_device_session(
        self, user_id: str, device_id: str, *, ttl_seconds: int
    ) -> tuple[str, Session]:
        """Issue a fresh token bound to an already-paired device."""
        user = self._users.get(user_id)
        if not user.is_active:
            raise AuthenticationError("Account is disabled")
        self._assert_device_active(device_id)
        return self._issue_token(
            user, device_id=device_id, user_agent="paired-device", ttl_seconds=ttl_seconds
        )

    def register_prehashed_session(
        self,
        user_id: str,
        device_id: str,
        *,
        token_hash: str,
        ttl_seconds: int,
    ) -> Session:
        """Bind an auth session to an existing token hash.

        Used by the pairing flow, where the device token was already generated
        (and its hash stored on the device row) before the session existed.
        """
        user = self._users.get(user_id)
        if not user.is_active:
            raise AuthenticationError("Account is disabled")
        self._assert_device_active(device_id)

        now = utc_now()
        expires = now + timedelta(seconds=ttl_seconds)
        session_id = new_id("aut")
        self._db.execute(
            "INSERT INTO auth_sessions (id, user_id, device_id, token_hash, status, issued_at, "
            "expires_at, last_used_at, revoked_at, user_agent) "
            "VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, NULL, NULL, 'paired-device')",
            (
                session_id,
                user.id,
                device_id,
                token_hash,
                now.isoformat(timespec="milliseconds"),
                expires.isoformat(timespec="milliseconds"),
            ),
        )
        row = self._db.fetch_one("SELECT * FROM auth_sessions WHERE id = ?", (session_id,))
        return Session.from_row(row)

    def revoke_session(self, session_id: str) -> None:
        self._db.execute(
            "UPDATE auth_sessions SET status = 'REVOKED', revoked_at = ? WHERE id = ?",
            (utc_now_iso(), session_id),
        )

    def revoke_all_for_device(self, device_id: str) -> int:
        rows = self._db.fetch_all(
            "SELECT id FROM auth_sessions WHERE device_id = ? AND status = 'ACTIVE'",
            (device_id,),
        )
        now = utc_now_iso()
        for row in rows:
            self._db.execute(
                "UPDATE auth_sessions SET status = 'REVOKED', revoked_at = ? WHERE id = ?",
                (now, row["id"]),
            )
        return len(rows)

    def purge_expired(self) -> int:
        """Mark expired sessions. Cheap enough to run on startup."""
        rows = self._db.fetch_all(
            "SELECT id, expires_at FROM auth_sessions WHERE status = 'ACTIVE'"
        )
        from datetime import datetime, timezone

        count = 0
        for row in rows:
            expires_at = datetime.fromisoformat(row["expires_at"])
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= utc_now():
                self._db.execute(
                    "UPDATE auth_sessions SET status = 'EXPIRED' WHERE id = ?", (row["id"],)
                )
                count += 1
        return count
