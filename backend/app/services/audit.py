"""Append-only audit trail.

The foundation only records actions; it does not yet enforce policy from it.
Phase 2 will read this table when implementing the approval workflow, so the
interface is kept deliberately small and free of business rules.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app.core.utils import utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry

logger = logging.getLogger(__name__)


class AuditService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(self, entry: AuditEntry) -> None:
        """Persist an audit entry.

        Auditing must never break a successful business operation, so failures
        are logged and swallowed here rather than propagated.
        """
        try:
            self._db.execute(
                "INSERT INTO audit_logs "
                "(actor, action, entity_type, entity_id, outcome, detail, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.actor,
                    entry.action,
                    entry.entity_type,
                    entry.entity_id,
                    entry.outcome,
                    json.dumps(entry.detail, ensure_ascii=False, separators=(",", ":")),
                    entry.source,
                    utc_now_iso(),
                ),
            )
        except Exception:  # pragma: no cover - defensive
            logger.exception("Failed to write audit entry for %s/%s", entry.entity_type, entry.action)

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.fetch_all(
            "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]
