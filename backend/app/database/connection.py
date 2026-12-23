"""SQLite connection management.

Design notes
------------
* A single :class:`Database` instance owns the database file path and hands out
  short-lived connections. SQLite connections are cheap; per-request
  connections keep thread-safety simple under FastAPI's threadpool.
* WAL journaling is enabled so readers do not block the writer, which matters
  once the desktop app and the phone poll the same database.
* ``PRAGMA foreign_keys = ON`` is set on every connection because SQLite
  defaults to *off* and silent FK violations are a common source of rot.
* ``PRAGMA user_version`` is used as the schema version marker instead of a
  third-party migration tool.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.config import Settings
from app.core.errors import DatabaseError

logger = logging.getLogger(__name__)


class Database:
    """Owns the SQLite file and provides connection helpers."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.path: Path = settings.database_path
        self.timeout: float = settings.sqlite_timeout_seconds

    # ------------------------------------------------------------------ setup
    def ensure_parent(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        """Open a new connection with the project-wide pragmas applied."""
        self.ensure_parent()
        try:
            conn = sqlite3.connect(
                self.path,
                timeout=self.timeout,
                isolation_level=None,  # explicit transaction control
                check_same_thread=False,
            )
        except sqlite3.Error as exc:  # pragma: no cover - host dependent
            raise DatabaseError(f"Unable to open database: {exc}") from exc

        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection and always close it."""
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection inside an immediate write transaction."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            _safe_rollback(conn)
            raise DatabaseError(f"Integrity constraint failed: {exc}") from exc
        except sqlite3.Error as exc:
            _safe_rollback(conn)
            raise DatabaseError(f"Database operation failed: {exc}") from exc
        except Exception:
            _safe_rollback(conn)
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------ query
    def fetch_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute(sql, params).fetchone()

    def fetch_all(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple | dict = ()) -> None:
        with self.transaction() as conn:
            conn.execute(sql, params)

    # -------------------------------------------------------------- integrity
    def integrity_check(self) -> str:
        row = self.fetch_one("PRAGMA integrity_check")
        return str(row[0]) if row else "unknown"

    def schema_version(self) -> int:
        row = self.fetch_one("PRAGMA user_version")
        return int(row[0]) if row else 0


def _safe_rollback(conn: sqlite3.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    except sqlite3.Error:  # pragma: no cover - nothing left to roll back
        logger.debug("Rollback skipped; no active transaction")
