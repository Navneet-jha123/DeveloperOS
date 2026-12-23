"""Approval workflow for controlled autonomy.

Lifecycle::

    PENDING ──approve──> APPROVED ──consume──> (consumed_at set, single use)
       │                    │
       ├──reject──> REJECTED
       ├──cancel──> CANCELLED
       └──expire──> EXPIRED

Rules enforced here, not in the client:

* An approval is bound to ``fingerprint = sha256(operation, parameters)``.
* It expires. After ``expires_at`` it can never be approved or consumed.
* It is **single-use**: consuming sets ``consumed_at``, and a second consume
  fails. This is what stops a replayed request from executing twice.
* A rejected, cancelled or expired approval can never be consumed, whatever
  the request claims.
* Creating an identical pending approval twice returns the existing one instead
  of stacking duplicates.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.enums import ApprovalStatus, RiskLevel
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.security.permissions import (
    classify,
    operation_fingerprint,
    requires_approval,
)
from app.services.audit import AuditService
from app.services.events import EventService

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 15 * 60


class ApprovalExpiredError(AppError):
    status_code = 409
    code = "APPROVAL_EXPIRED"


class ApprovalNotUsableError(AppError):
    status_code = 409
    code = "APPROVAL_NOT_USABLE"


@dataclass(slots=True)
class Approval:
    id: str
    task_id: str | None
    project_id: str | None
    action: str
    risk_level: str
    status: str
    requested_by: str
    reason: str
    payload: dict[str, Any]
    decision_note: str | None
    created_at: str
    updated_at: str
    expires_at: str | None
    decided_at: str | None
    operation: str | None
    parameters: dict[str, Any]
    fingerprint: str | None
    device_id: str | None
    requested_by_user: str | None
    consumed_at: str | None
    cancelled_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Approval":
        from app.core.utils import loads

        return cls(
            id=row["id"],
            task_id=row["task_id"],
            project_id=row["project_id"],
            action=row["action"],
            risk_level=row["risk_level"],
            status=row["status"],
            requested_by=row["requested_by"],
            reason=row["reason"],
            payload=loads(row["payload"], {}),
            decision_note=row["decision_note"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            decided_at=row["decided_at"],
            operation=row["operation"],
            parameters=loads(row["parameters"], {}),
            fingerprint=row["fingerprint"],
            device_id=row["device_id"],
            requested_by_user=row["requested_by_user"],
            consumed_at=row["consumed_at"],
            cancelled_at=row["cancelled_at"],
        )

    @property
    def is_expired(self) -> bool:
        if not self.expires_at:
            return False
        return _parse(self.expires_at) <= utc_now()


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class ApprovalService:
    def __init__(self, db: Database, audit: AuditService, events: EventService | None = None) -> None:
        self._db = db
        self._audit = audit
        self._events = events

    # ----------------------------------------------------------------- create
    def create(
        self,
        *,
        operation: str,
        parameters: dict[str, Any],
        reason: str = "",
        task_id: str | None = None,
        project_id: str | None = None,
        device_id: str | None = None,
        user_id: str | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> Approval:
        fingerprint = operation_fingerprint(operation, parameters)
        risk = classify(operation)

        existing = self._db.fetch_one(
            "SELECT * FROM approvals WHERE fingerprint = ? AND status = 'PENDING'",
            (fingerprint,),
        )
        if existing is not None:
            approval = Approval.from_row(existing)
            if not approval.is_expired:
                return approval
            self._expire(approval.id)

        now = utc_now()
        approval_id = new_id("apr")
        expires_at = (
            (now + timedelta(seconds=ttl_seconds)).isoformat(timespec="milliseconds")
            if ttl_seconds > 0
            else None
        )
        self._db.execute(
            "INSERT INTO approvals (id, task_id, project_id, action, risk_level, status, "
            "requested_by, reason, payload, decision_note, created_at, updated_at, expires_at, "
            "decided_at, operation, parameters, fingerprint, device_id, requested_by_user, "
            "consumed_at, cancelled_at) "
            "VALUES (?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, NULL, ?, ?, ?, NULL, ?, ?, ?, ?, ?, "
            "NULL, NULL)",
            (
                approval_id,
                task_id,
                project_id,
                operation,
                risk.value,
                user_id or "system",
                reason,
                json.dumps(parameters, ensure_ascii=False, separators=(",", ":")),
                now.isoformat(timespec="milliseconds"),
                now.isoformat(timespec="milliseconds"),
                expires_at,
                operation,
                json.dumps(parameters, ensure_ascii=False, separators=(",", ":")),
                fingerprint,
                device_id,
                user_id,
            ),
        )
        logger.info("Approval %s requested for %s (risk %s)", approval_id, operation, risk.value)
        self._audit.record(
            AuditEntry(
                actor=user_id or "system",
                action="approval.request",
                entity_type="approval",
                entity_id=approval_id,
                detail={"operation": operation, "risk": risk.value, "task_id": task_id},
            )
        )
        if self._events is not None:
            self._events.emit(
                channel="approval",
                event_type="approval.requested",
                payload={"approval_id": approval_id, "operation": operation, "risk_level": risk.value},
            )
        return self.get(approval_id)

    def request_if_needed(
        self,
        *,
        operation: str,
        parameters: dict[str, Any],
        **kwargs: Any,
    ) -> Approval | None:
        """Create an approval only when the operation requires one."""
        if not requires_approval(operation):
            return None
        return self.create(operation=operation, parameters=parameters, **kwargs)

    # ------------------------------------------------------------------- read
    def get(self, approval_id: str) -> Approval:
        row = self._db.fetch_one("SELECT * FROM approvals WHERE id = ?", (approval_id,))
        if row is None:
            raise NotFoundError(f"Approval {approval_id} not found", code="APPROVAL_NOT_FOUND")
        return Approval.from_row(row)

    def list(
        self, *, status: ApprovalStatus | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Approval], int]:
        params: list[object] = []
        where = ""
        if status is not None:
            where = "WHERE status = ?"
            params.append(status.value)

        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM approvals {where}", tuple(params))
        rows = self._db.fetch_all(
            f"SELECT * FROM approvals {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        return [Approval.from_row(row) for row in rows], int(total_row["n"]) if total_row else 0

    # --------------------------------------------------------------- decisions
    def approve(self, approval_id: str, *, note: str = "", actor: str = "user") -> Approval:
        approval = self.get(approval_id)
        self._assert_pending(approval, "approved")

        now = utc_now_iso()
        self._db.execute(
            "UPDATE approvals SET status = 'APPROVED', decision_note = ?, decided_at = ?, "
            "updated_at = ? WHERE id = ?",
            (note, now, now, approval_id),
        )
        logger.info("Approval %s approved", approval_id)
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="approval.approve",
                entity_type="approval",
                entity_id=approval_id,
                detail={"operation": approval.operation, "note": note},
            )
        )
        return self.get(approval_id)

    def reject(self, approval_id: str, *, note: str = "", actor: str = "user") -> Approval:
        approval = self.get(approval_id)
        self._assert_pending(approval, "rejected")

        now = utc_now_iso()
        self._db.execute(
            "UPDATE approvals SET status = 'REJECTED', decision_note = ?, decided_at = ?, "
            "updated_at = ? WHERE id = ?",
            (note, now, now, approval_id),
        )
        logger.warning("Approval %s rejected", approval_id)
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="approval.reject",
                entity_type="approval",
                entity_id=approval_id,
                detail={"operation": approval.operation, "note": note},
            )
        )
        return self.get(approval_id)

    def cancel(self, approval_id: str, *, note: str = "", actor: str = "user") -> Approval:
        approval = self.get(approval_id)
        if approval.status in (ApprovalStatus.APPROVED.value, ApprovalStatus.REJECTED.value):
            raise ConflictError(f"Approval is already {approval.status.lower()}", code="APPROVAL_FINAL")

        now = utc_now_iso()
        self._db.execute(
            "UPDATE approvals SET status = 'CANCELLED', cancelled_at = ?, decision_note = ?, "
            "updated_at = ? WHERE id = ?",
            (now, note, now, approval_id),
        )
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="approval.cancel",
                entity_type="approval",
                entity_id=approval_id,
                detail={"operation": approval.operation},
            )
        )
        return self.get(approval_id)

    # ---------------------------------------------------------------- consume
    def consume(self, approval_id: str, fingerprint: str) -> Approval:
        """Validate and burn an approval immediately before execution.

        This is the only gate between "approved" and "ran". Everything that
        could make the approval wrong is re-checked here rather than trusted
        from the earlier part of the request.
        """
        approval = self.get(approval_id)

        if approval.status != ApprovalStatus.APPROVED.value:
            raise ApprovalNotUsableError(
                f"Approval is {approval.status.lower()}, not approved",
                details={"status": approval.status},
            )
        if approval.consumed_at:
            raise ApprovalNotUsableError("Approval has already been used")
        if approval.is_expired:
            self._expire(approval_id)
            raise ApprovalExpiredError("Approval has expired", details={"expires_at": approval.expires_at})
        if approval.fingerprint != fingerprint:
            raise ApprovalNotUsableError(
                "Approval does not match this operation", details={"operation": approval.operation}
            )

        now = utc_now_iso()
        self._db.execute(
            "UPDATE approvals SET consumed_at = ?, updated_at = ? WHERE id = ?",
            (now, now, approval_id),
        )
        self._audit.record(
            AuditEntry(
                actor="system",
                action="approval.consume",
                entity_type="approval",
                entity_id=approval_id,
                detail={"operation": approval.operation},
            )
        )
        return self.get(approval_id)

    # --------------------------------------------------------------- housekeep
    def expire_pending(self) -> int:
        rows = self._db.fetch_all("SELECT id, expires_at FROM approvals WHERE status = 'PENDING'")
        count = 0
        for row in rows:
            if row["expires_at"] and _parse(row["expires_at"]) <= utc_now():
                self._expire(row["id"])
                count += 1
        if count:
            logger.info("Expired %s pending approval(s)", count)
        return count

    def _expire(self, approval_id: str) -> None:
        self._db.execute(
            "UPDATE approvals SET status = 'EXPIRED', updated_at = ? WHERE id = ?",
            (utc_now_iso(), approval_id),
        )

    def _assert_pending(self, approval: Approval, action: str) -> None:
        if approval.is_expired and approval.status == ApprovalStatus.PENDING.value:
            self._expire(approval.id)
            raise ApprovalExpiredError(
                f"Approval expired before it could be {action}",
                details={"expires_at": approval.expires_at},
            )
        if approval.status != ApprovalStatus.PENDING.value:
            raise ConflictError(
                f"Approval is already {approval.status.lower()}", code="APPROVAL_NOT_PENDING"
            )
