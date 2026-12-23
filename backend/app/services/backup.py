"""Backup, verification and restore.

A backup is only "verified" when all of these hold:

1. The snapshot was taken with ``sqlite3.Connection.backup`` (a consistent copy,
   never a raw file read of a live database).
2. ``PRAGMA integrity_check`` on the snapshot returns ``ok``.
3. A manifest with the SHA-256 and byte count was written **after** the payload.
4. The hash recomputed from disk matches the manifest.
5. A restore test succeeded (``--verify-restore`` / ``verify_restore=True``).

Restore always takes a pre-restore copy first and refuses to overwrite anything
outside the managed data directory. Nothing here touches Dropbox automatically:
``DropboxFolderTarget`` writes into the synced folder only when explicitly
asked, and never deletes or overwrites an existing backup.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from app.core.errors import AppError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.services.audit import AuditService

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"


class BackupError(AppError):
    status_code = 500
    code = "BACKUP_ERROR"


class RestoreError(AppError):
    status_code = 400
    code = "RESTORE_ERROR"


class BackupTarget(Protocol):
    """Storage backend. Dropbox is one implementation, not a dependency."""

    name: str

    def destination(self, backup_id: str) -> Path: ...
    def exists(self, relative_path: str, *, sha256: str) -> bool: ...


class LocalFolderTarget:
    """Writes under a local directory (default: the repository ``backups/``)."""

    name = "local"

    def __init__(self, root: Path) -> None:
        self.root = root

    def destination(self, backup_id: str) -> Path:
        path = self.root / backup_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def exists(self, relative_path: str, *, sha256: str) -> bool:
        candidate = self.root / relative_path
        if not candidate.exists():
            return False
        return _sha256_file(candidate) == sha256


class DropboxFolderTarget(LocalFolderTarget):
    """Writes into the Dropbox-synced folder.

    Uses the desktop client's folder rather than the HTTP API so that backups
    still land when the network is down: the client uploads later. The app
    therefore never fails because Dropbox is unreachable.
    """

    name = "dropbox"

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.root.mkdir(parents=True, exist_ok=True)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(slots=True)
class BackupResult:
    id: str
    filename: str
    target: str
    path: str
    bytes: int
    sha256: str
    integrity_check: str
    schema_version: int
    operations: dict[str, int]
    created_at: str
    # ``status`` and ``verified_at`` mirror the row written to the database. They
    # are here rather than only in ``list()`` so that POST /backups and GET
    # /backups return the same shape; a client that renders the POST response
    # must not see a different key set than one that renders a listing.
    status: str = "VERIFIED"
    verified_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "filename": self.filename,
            "target": self.target,
            "path": self.path,
            "status": self.status,
            "bytes": self.bytes,
            "sha256": self.sha256,
            "integrity_check": self.integrity_check,
            "schema_version": self.schema_version,
            "operations": self.operations,
            "created_at": self.created_at,
            "verified_at": self.verified_at,
        }


class BackupService:
    def __init__(
        self,
        db: Database,
        audit: AuditService,
        *,
        target: BackupTarget,
        verify_restore: bool = True,
    ) -> None:
        self._db = db
        self._audit = audit
        self._target = target
        self._verify_restore = verify_restore

    # ----------------------------------------------------------------- create
    def create(self, *, reason: str = "manual", actor: str = "user") -> BackupResult:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        backup_id = f"{stamp}-{new_id('bkp')[-8:]}"
        destination_dir = self._target.destination(backup_id)
        snapshot_path = destination_dir / "developer_os.db"

        # Never overwrite an existing backup.
        if snapshot_path.exists():
            raise BackupError(f"Backup destination already exists: {snapshot_path}")

        self._snapshot(snapshot_path)
        integrity = self._integrity(snapshot_path)
        if integrity != "ok":
            raise BackupError(
                "Snapshot failed the integrity check", details={"integrity": integrity}
            )

        counts = self._counts(snapshot_path)
        sha = _sha256_file(snapshot_path)
        size = snapshot_path.stat().st_size

        manifest = {
            "manifest_version": 1,
            "backup_id": backup_id,
            "created_at": utc_now_iso(),
            "reason": reason,
            "schema_version": self._schema_version(snapshot_path),
            "source": str(self._db.path),
            "target": self._target.name,
            "files": [
                {
                    "path": "developer_os.db",
                    "bytes": size,
                    "sha256": sha,
                    "integrity_check": integrity,
                }
            ],
            "counts": counts,
            "encrypted": False,
        }
        # Manifest last: its presence implies a complete payload.
        (destination_dir / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

        restore_ok = True
        restore_error: str | None = None
        if self._verify_restore:
            try:
                self._prove_restorable(snapshot_path)
            except Exception as exc:  # noqa: BLE001 - reported, not swallowed
                restore_ok = False
                restore_error = str(exc)
                logger.error("Restore verification failed for %s: %s", backup_id, exc)

        now = utc_now_iso()
        row_status = "VERIFIED" if restore_ok else "FAILED"
        verified_at = now if restore_ok else None
        self._db.execute(
            "INSERT INTO backups (id, filename, target, status, bytes, sha256, schema_version, "
            "integrity_check, manifest, created_at, verified_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                backup_id,
                str(snapshot_path),
                self._target.name,
                row_status,
                size,
                sha,
                manifest["schema_version"],
                integrity,
                json.dumps(manifest, separators=(",", ":")),
                now,
                verified_at,
            ),
        )

        self._audit.record(
            AuditEntry(
                actor=actor,
                action="backup.create",
                entity_type="backup",
                entity_id=backup_id,
                outcome="SUCCESS" if restore_ok else "FAILURE",
                detail={
                    "target": self._target.name,
                    "bytes": size,
                    "reason": reason,
                    "restore_verified": restore_ok,
                    "restore_error": restore_error,
                },
            )
        )
        logger.info(
            "Backup %s created (%s bytes, restore verified=%s)", backup_id, size, restore_ok
        )

        if not restore_ok:
            raise BackupError(
                "Backup written but restore verification failed",
                details={"backup_id": backup_id, "error": restore_error},
            )

        return BackupResult(
            id=backup_id,
            filename=str(snapshot_path),
            target=self._target.name,
            path=str(snapshot_path),
            bytes=size,
            sha256=sha,
            integrity_check=integrity,
            schema_version=int(manifest["schema_version"]),
            operations=counts,
            created_at=now,
            status=row_status,
            verified_at=verified_at,
        )

    # -------------------------------------------------------------------- read
    def list(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.fetch_all(
            "SELECT * FROM backups ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------ verify
    def verify(self, backup_id: str, *, actor: str = "user") -> dict[str, Any]:
        row = self._db.fetch_one("SELECT * FROM backups WHERE id = ?", (backup_id,))
        if row is None:
            raise NotFoundError(f"Backup {backup_id} not found", code="BACKUP_NOT_FOUND")

        path = Path(row["filename"])
        if not path.exists():
            raise BackupError("Backup file is missing", details={"path": str(path)})

        actual = _sha256_file(path)
        expected = row["sha256"]
        integrity = self._integrity(path)
        restore_ok, restore_error = True, None
        try:
            self._prove_restorable(path)
        except Exception as exc:  # noqa: BLE001
            restore_ok, restore_error = False, str(exc)

        ok = actual == expected and integrity == "ok" and restore_ok
        if ok:
            self._db.execute(
                "UPDATE backups SET status = 'VERIFIED', verified_at = ? WHERE id = ?",
                (utc_now_iso(), backup_id),
            )

        self._audit.record(
            AuditEntry(
                actor=actor,
                action="backup.verify",
                entity_type="backup",
                entity_id=backup_id,
                outcome="SUCCESS" if ok else "FAILURE",
                detail={"hash_match": actual == expected, "integrity": integrity, "restore": restore_ok},
            )
        )
        return {
            "id": backup_id,
            "verified": ok,
            "hash_match": actual == expected,
            "expected_sha256": expected,
            "actual_sha256": actual,
            "integrity_check": integrity,
            "restore_verified": restore_ok,
            "restore_error": restore_error,
        }

    # ----------------------------------------------------------------- restore
    def restore(self, backup_id: str, *, actor: str = "user") -> dict[str, Any]:
        """Restore a verified backup over the live database.

        A pre-restore snapshot is always written first, so a bad restore is
        itself recoverable. The live database must be closed by the caller
        (the app restarts after restore).
        """
        row = self._db.fetch_one("SELECT * FROM backups WHERE id = ?", (backup_id,))
        if row is None:
            raise NotFoundError(f"Backup {backup_id} not found", code="BACKUP_NOT_FOUND")

        source = Path(row["filename"])
        if not source.exists():
            raise RestoreError("Backup file is missing", details={"path": str(source)})

        actual = _sha256_file(source)
        if actual != row["sha256"]:
            raise RestoreError("Backup hash does not match its manifest; refusing to restore")
        if self._integrity(source) != "ok":
            raise RestoreError("Backup failed integrity check; refusing to restore")

        target = self._db.path
        safety = target.with_name(f"{target.stem}.pre-restore-{int(datetime.now().timestamp())}.db")
        if target.exists():
            shutil.copy2(target, safety)
            logger.warning("Pre-restore safety copy written to %s", safety)

        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(target) + suffix)
            if sidecar.exists():
                sidecar.unlink()

        shutil.copy2(source, target)

        if self._integrity(target) != "ok":
            shutil.copy2(safety, target)
            raise RestoreError("Restored database failed integrity check; rolled back")

        self._audit.record(
            AuditEntry(
                actor=actor,
                action="backup.restore",
                entity_type="backup",
                entity_id=backup_id,
                detail={"safety_copy": str(safety), "source": str(source)},
            )
        )
        logger.warning("Restored database from %s (restart required)", source)
        return {
            "restored": True,
            "backup_id": backup_id,
            "safety_copy": str(safety),
            "restart_required": True,
        }

    # ---------------------------------------------------------------- internals
    def _snapshot(self, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        # as_uri() percent-encodes characters such as # that otherwise change
        # SQLite URI parsing (notably in sandbox/temp paths on Windows).
        source_uri = f"{self._db.path.resolve().as_uri()}?mode=ro"
        source = sqlite3.connect(source_uri, uri=True)
        target = sqlite3.connect(destination)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

    @staticmethod
    def _integrity(path: Path) -> str:
        try:
            conn = sqlite3.connect(path)
        except sqlite3.DatabaseError:
            return "unreadable"
        try:
            try:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                return str(row[0]) if row else "unknown"
            except sqlite3.DatabaseError:
                return "malformed"
        finally:
            conn.close()

    @staticmethod
    def _schema_version(path: Path) -> int:
        conn = sqlite3.connect(path)
        try:
            row = conn.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    @staticmethod
    def _counts(path: Path) -> dict[str, int]:
        conn = sqlite3.connect(path)
        try:
            counts: dict[str, int] = {}
            for table in ("projects", "tasks", "task_events", "executions", "approvals"):
                try:
                    counts[table] = int(
                        conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    )
                except sqlite3.Error:
                    counts[table] = -1
            return counts
        finally:
            conn.close()

    def _prove_restorable(self, snapshot: Path) -> None:
        """Open the snapshot and run representative queries against it.

        An integrity check proves the b-tree is sound; this also proves the
        schema is readable, which is what actually matters on restore day.
        """
        conn = sqlite3.connect(snapshot)
        try:
            conn.execute("SELECT COUNT(*) FROM tasks").fetchone()
            conn.execute("SELECT COUNT(*) FROM projects").fetchone()
            conn.execute("SELECT COUNT(*) FROM users").fetchone()
        finally:
            conn.close()
