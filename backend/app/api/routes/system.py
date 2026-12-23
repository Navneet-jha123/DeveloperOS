"""Health and readiness endpoints."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.dependencies import (
    AuditDep,
    AuthDep,
    BackupServiceDep,
    DatabaseDep,
    EventsDep,
    OwnerAuthDep,
    SettingsDep,
)
from app.core.errors import AppError, NotFoundError
from app.core.utils import utc_now_iso
from app.models.entities import AuditEntry
from app.services.resources import record_resource_sample as persist_resource_sample
from app.services.resources import resource_snapshot, resource_thresholds, update_resource_thresholds

logger = logging.getLogger(__name__)
router = APIRouter(tags=["system"])
_ERROR_FEED_SOURCES = (
    (
        "task",
        "tasks",
        "status IN ('FAILED','INTERRUPTED')",
        "updated_at",
    ),
    (
        "execution",
        "executions",
        "status IN ('FAILED','INTERRUPTED')",
        "updated_at",
    ),
    (
        "quality",
        "quality_runs",
        "status IN ('FAILED','TIMED_OUT','UNAVAILABLE')",
        "started_at",
    ),
    (
        "release",
        "releases",
        "status IN ('FAILED','TIMED_OUT','UNAVAILABLE')",
        "started_at",
    ),
    (
        "agent_workflow_attempt",
        "agent_workflow_attempts",
        "status IN ('FAILED','INTERRUPTED','REJECTED','EXPIRED')",
        "updated_at",
    ),
)

_ERROR_SOURCE_STATUS_SQL = {
    "task": "SELECT status,updated_at AS occurred_at FROM tasks WHERE id=? AND status IN ('FAILED','INTERRUPTED')",
    "execution": "SELECT status,updated_at AS occurred_at FROM executions WHERE id=? AND status IN ('FAILED','INTERRUPTED')",
    "quality": "SELECT status,started_at AS occurred_at FROM quality_runs WHERE id=? AND status IN ('FAILED','TIMED_OUT','UNAVAILABLE')",
    "release": "SELECT status,started_at AS occurred_at FROM releases WHERE id=? AND status IN ('FAILED','TIMED_OUT','UNAVAILABLE')",
    "agent_workflow_attempt": "SELECT status,updated_at AS occurred_at FROM agent_workflow_attempts WHERE id=? AND status IN ('FAILED','INTERRUPTED','REJECTED','EXPIRED')",
}


class ResourceThresholdPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_used_percent: float | None = Field(default=None, ge=5, le=100)
    disk_used_percent: float | None = Field(default=None, ge=5, le=100)

    @field_validator("memory_used_percent", "disk_used_percent")
    @classmethod
    def validate_finite_threshold(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("Resource thresholds must be finite percentages")
        return value

    @model_validator(mode="after")
    def require_a_metric(self):
        if not self.model_fields_set.intersection({"memory_used_percent", "disk_used_percent"}):
            raise ValueError("At least one resource metric must be supplied")
        return self


class RecoveryDrillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str = Field(min_length=1, max_length=40)


@router.get("/health", summary="Liveness probe")
def health(settings: SettingsDep) -> dict[str, object]:
    """Cheap check that the process is up. Never touches the database."""
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "environment": settings.environment,
    }


@router.get("/health/ready", summary="Readiness probe")
def readiness(db: DatabaseDep, settings: SettingsDep) -> dict[str, object]:
    """Deeper check: the database must be reachable and structurally sound."""
    integrity = db.integrity_check()
    return {
        "status": "ok" if integrity == "ok" else "degraded",
        "database": {
            "path": str(db.path),
            "exists": db.path.exists(),
            "schema_version": db.schema_version(),
            "integrity": integrity,
        },
        "version": settings.version,
    }


@router.get("/system/services", summary="Current backend and worker liveness")
def service_status(auth: AuthDep, request: Request, db: DatabaseDep) -> dict[str, Any]:
    """Report current-process worker liveness without exposing OS details.

    This is a point-in-time task-state report. It does not claim that an
    external service is healthy; OpenCode connectivity remains available from
    its dedicated status endpoint.
    """
    try:
        integrity = db.integrity_check()
        database_status = "HEALTHY" if integrity == "ok" else "DEGRADED"
    except Exception:  # Return bounded status even if the readiness check fails.
        integrity = "unavailable"
        database_status = "DEGRADED"

    worker_tasks = getattr(request.app.state, "background_workers", {})
    workers: list[dict[str, str]] = []
    for name, task in sorted(worker_tasks.items()):
        if not task.done():
            worker_state = "RUNNING"
        elif task.cancelled():
            worker_state = "STOPPED"
        else:
            try:
                worker_state = "FAILED" if task.exception() is not None else "STOPPED"
            except Exception:
                worker_state = "FAILED"
        workers.append({"name": name, "status": worker_state})

    workers_status = (
        "HEALTHY"
        if workers and all(worker["status"] == "RUNNING" for worker in workers)
        else "DEGRADED"
    )
    overall = "HEALTHY" if database_status == "HEALTHY" and workers_status == "HEALTHY" else "DEGRADED"
    return {
        "status": overall,
        "checked_at": utc_now_iso(),
        "database": {"status": database_status, "integrity": integrity},
        "workers": {"status": workers_status, "items": workers},
        "opencode_status_endpoint": "/api/v1/opencode/status",
    }


@router.post(
    "/system/recovery/drill",
    status_code=status.HTTP_201_CREATED,
    summary="Create and verify a local recovery snapshot",
)
def recovery_drill(
    payload: RecoveryDrillRequest,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    backups: BackupServiceDep,
) -> dict[str, Any]:
    """Run a non-destructive local recovery drill.

    The owner must explicitly confirm the disk write. The backup service checks
    the snapshot integrity and proves that it can be restored into a scratch
    database. This endpoint never replaces the live database or retries work.
    """
    if payload.confirm.strip().upper() != "RUN DRILL":
        raise AppError(
            'Type "RUN DRILL" to confirm. This creates a local backup snapshot.',
            status_code=400,
            code="CONFIRMATION_REQUIRED",
        )

    snapshot = backups.create(reason="recovery-drill", actor=auth.user.id)
    database_integrity = db.integrity_check()
    task_row = db.fetch_one("SELECT COUNT(*) AS total FROM tasks WHERE status='INTERRUPTED'")
    execution_row = db.fetch_one(
        "SELECT COUNT(*) AS total FROM executions WHERE status='INTERRUPTED'"
    )
    workflow_row = db.fetch_one(
        "SELECT COUNT(*) AS total FROM agent_workflows WHERE status='PAUSED'"
    )
    interrupted = {
        "tasks": int(task_row["total"]) if task_row else 0,
        "executions": int(execution_row["total"]) if execution_row else 0,
        "paused_workflows": int(workflow_row["total"]) if workflow_row else 0,
    }
    interrupted_total = sum(interrupted.values())
    backup_passed = snapshot.status == "VERIFIED" and snapshot.integrity_check == "ok"
    checks = [
        {
            "id": "live_database_integrity",
            "status": "PASS" if database_integrity == "ok" else "FAILED",
            "detail": database_integrity,
        },
        {
            "id": "backup_restore_proof",
            "status": "PASS" if backup_passed else "FAILED",
            "detail": "Snapshot integrity and scratch restore passed"
            if backup_passed
            else "Snapshot verification did not pass",
        },
        {
            "id": "interrupted_operations",
            "status": "PASS" if interrupted_total == 0 else "REVIEW_REQUIRED",
            "detail": "No interrupted operations found"
            if interrupted_total == 0
            else "Review each interrupted or paused operation before retrying",
        },
    ]
    failed = any(item["status"] == "FAILED" for item in checks)
    review_required = any(item["status"] == "REVIEW_REQUIRED" for item in checks)
    return {
        "status": "FAILED" if failed else "REVIEW_REQUIRED" if review_required else "PASS",
        "created_at": utc_now_iso(),
        "backup": {
            "id": snapshot.id,
            "status": snapshot.status,
            "bytes": snapshot.bytes,
            "integrity_check": snapshot.integrity_check,
            "restore_verified": backup_passed,
            "verified_at": snapshot.verified_at,
        },
        "checks": checks,
        "interrupted_operations": interrupted,
        "live_database_replaced": False,
        "next_action": (
            "Review interrupted items in GET /api/v1/system/errors; retry each item manually."
            if interrupted_total
            else "Keep this verified snapshot available before attempting a recovery."
        ),
    }


@router.get("/system/resources", summary="Local memory and storage snapshot")
def resources(auth: AuthDep, db: DatabaseDep, settings: SettingsDep) -> dict[str, Any]:
    """Return an on-demand local snapshot."""
    return resource_snapshot(db, settings)


@router.get("/system/resources/thresholds", summary="Configured local resource alerts")
def get_resource_thresholds(auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    return resource_thresholds(db)


@router.patch("/system/resources/thresholds", summary="Configure local resource alert thresholds")
def patch_resource_thresholds(
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    payload: ResourceThresholdPatch,
) -> dict[str, Any]:
    updates = {
        metric: getattr(payload, metric)
        for metric in payload.model_fields_set
    }
    return update_resource_thresholds(
        db, audit, events, actor=auth.user.id, changes=updates
    )


@router.post("/system/resources/samples", status_code=status.HTTP_201_CREATED)
def record_resource_sample(
    auth: AuthDep,
    db: DatabaseDep,
    settings: SettingsDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    """Persist one explicit sample and retain only the newest 1,000 records."""
    return persist_resource_sample(db, settings, audit, events, actor=auth.user.id)


@router.get("/system/resources/samples")
def list_resource_samples(
    auth: AuthDep,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    count = db.fetch_one("SELECT COUNT(*) AS total FROM system_resource_samples")
    rows = db.fetch_all(
        "SELECT id,sampled_at,memory_total_bytes,memory_available_bytes,memory_used_percent,"
        "disk_total_bytes,disk_used_bytes,disk_free_bytes,disk_used_percent,runtime_bytes,"
        "database_bytes,database_wal_bytes,backup_bytes FROM system_resource_samples "
        "ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    total = int(count["total"]) if count else 0
    return {
        "items": [dict(row) for row in rows],
        "limit": limit,
        "total_count": total,
        "truncated": total > limit,
    }


@router.get("/system/audit", summary="Bounded security audit review")
def list_audit_records(
    auth: OwnerAuthDep,
    db: DatabaseDep,
    action: str | None = Query(default=None, min_length=1, max_length=120),
    entity_type: str | None = Query(default=None, min_length=1, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Review audit metadata from a laptop session without exposing details."""
    clauses: list[str] = []
    params: list[Any] = []
    if action is not None:
        clauses.append("action=?")
        params.append(action)
    if entity_type is not None:
        clauses.append("entity_type=?")
        params.append(entity_type)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    count = db.fetch_one(f"SELECT COUNT(*) AS total FROM audit_logs {where}", tuple(params))
    rows = db.fetch_all(
        "SELECT id,actor,action,entity_type,entity_id,outcome,source,created_at "
        f"FROM audit_logs {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    total = int(count["total"]) if count else 0
    return {
        "items": [dict(row) for row in rows],
        "limit": limit,
        "offset": offset,
        "total_count": total,
        "truncated": offset + len(rows) < total,
    }


@router.get("/system/priorities/today", summary="Project today's actual task and reminder priorities")
def daily_priorities(auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    """Build a bounded local-day view from saved tasks and scheduled reminders.

    Task priority and deadlines are user-supplied. Failed/interrupted tasks are
    separated for deliberate review. Tasks and reminders are included in the
    due list when overdue or due before the next local midnight. This projection
    does not generate or mutate work.
    """
    limit = 100
    local_now = datetime.now().astimezone()
    local_day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    next_local_midnight = local_day_start + timedelta(days=1)
    local_day_start_utc = local_day_start.astimezone(UTC).isoformat(timespec="milliseconds")
    next_midnight_utc = next_local_midnight.astimezone(UTC).isoformat(timespec="milliseconds")
    now_utc_text = datetime.now(UTC).isoformat(timespec="milliseconds")
    local_date = local_now.date().isoformat()

    attention_count = db.fetch_one(
        "SELECT COUNT(*) AS total FROM tasks WHERE status IN ('FAILED','INTERRUPTED')"
    )
    attention_rows = db.fetch_all(
        "SELECT task.id,task.project_id,project.name AS project_name,task.title,task.status,"
        "task.priority,task.assigned_agent,task.updated_at,task.due_at FROM tasks AS task "
        "LEFT JOIN projects AS project ON project.id=task.project_id "
        "WHERE task.status IN ('FAILED','INTERRUPTED') "
        "ORDER BY task.updated_at DESC,task.id LIMIT ?",
        (limit + 1,),
    )
    priority_count = db.fetch_one(
        "SELECT COUNT(*) AS total FROM tasks "
        "WHERE status NOT IN ('COMPLETED','CANCELLED','FAILED','INTERRUPTED')"
    )
    priority_rows = db.fetch_all(
        "SELECT task.id,task.project_id,project.name AS project_name,task.title,task.status,"
        "task.priority,task.assigned_agent,task.updated_at,task.due_at FROM tasks AS task "
        "LEFT JOIN projects AS project ON project.id=task.project_id "
        "WHERE task.status NOT IN ('COMPLETED','CANCELLED','FAILED','INTERRUPTED') "
        "ORDER BY CASE task.priority WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 "
        "WHEN 'MEDIUM' THEN 2 ELSE 3 END,task.created_at,task.id LIMIT ?",
        (limit + 1,),
    )
    due_task_count = db.fetch_one(
        "SELECT COUNT(*) AS total FROM tasks WHERE due_at IS NOT NULL AND due_at<? "
        "AND status NOT IN ('COMPLETED','CANCELLED','FAILED','INTERRUPTED')",
        (next_midnight_utc,),
    )
    due_task_rows = db.fetch_all(
        "SELECT task.id,task.project_id,project.name AS project_name,task.title,task.status,"
        "task.priority,task.assigned_agent,task.updated_at,task.due_at FROM tasks AS task "
        "LEFT JOIN projects AS project ON project.id=task.project_id "
        "WHERE task.due_at IS NOT NULL AND task.due_at<? "
        "AND task.status NOT IN ('COMPLETED','CANCELLED','FAILED','INTERRUPTED') "
        "ORDER BY task.due_at,task.id LIMIT ?",
        (next_midnight_utc, limit + 1),
    )
    reminder_count = db.fetch_one(
        "SELECT COUNT(*) AS total FROM reminders WHERE status='SCHEDULED' AND due_at<?",
        (next_midnight_utc,),
    )
    reminder_rows = db.fetch_all(
        "SELECT reminder.id,reminder.project_id,project.name AS project_name,reminder.task_id,"
        "reminder.title,reminder.due_at FROM reminders AS reminder "
        "LEFT JOIN projects AS project ON project.id=reminder.project_id "
        "WHERE reminder.status='SCHEDULED' AND reminder.due_at<? "
        "ORDER BY reminder.due_at,reminder.id LIMIT ?",
        (next_midnight_utc, limit + 1),
    )
    calendar_count = db.fetch_one(
        "SELECT COUNT(*) AS total FROM calendar_events WHERE status='SCHEDULED' "
        "AND starts_at<? AND ends_at>?",
        (next_midnight_utc, local_day_start_utc),
    )
    calendar_rows = db.fetch_all(
        "SELECT event.id,event.project_id,project.name AS project_name,event.title,event.starts_at,"
        "event.ends_at,event.timezone_name FROM calendar_events event "
        "LEFT JOIN projects project ON project.id=event.project_id "
        "WHERE event.status='SCHEDULED' AND event.starts_at<? AND event.ends_at>? "
        "ORDER BY event.starts_at,event.id LIMIT ?",
        (next_midnight_utc, local_day_start_utc, limit + 1),
    )

    attention_total = int(attention_count["total"]) if attention_count else 0
    priority_total = int(priority_count["total"]) if priority_count else 0
    due_task_total = int(due_task_count["total"]) if due_task_count else 0
    reminder_total = int(reminder_count["total"]) if reminder_count else 0
    calendar_total = int(calendar_count["total"]) if calendar_count else 0

    def task_item(row: Any) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "project_id": str(row["project_id"]),
            "project_name": row["project_name"],
            "title": str(row["title"]),
            "status": str(row["status"]),
            "priority": str(row["priority"]),
            "assigned_agent": row["assigned_agent"],
            "updated_at": str(row["updated_at"]),
            "due_at": row["due_at"],
        }

    return {
        "local_date": local_date,
        "timezone": str(local_now.tzinfo),
        "generated_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "attention_tasks": [task_item(row) for row in attention_rows[:limit]],
        "tasks_by_priority": [task_item(row) for row in priority_rows[:limit]],
        "tasks_due": [
            {
                **task_item(row),
                "state": "OVERDUE" if str(row["due_at"]) < now_utc_text else "DUE_TODAY",
            }
            for row in due_task_rows[:limit]
        ],
        "reminders_due": [
            {
                "id": str(row["id"]),
                "project_id": row["project_id"],
                "project_name": row["project_name"],
                "task_id": row["task_id"],
                "title": str(row["title"]),
                "due_at": str(row["due_at"]),
                "state": "OVERDUE" if str(row["due_at"]) < now_utc_text else "DUE_TODAY",
            }
            for row in reminder_rows[:limit]
        ],
        "calendar_events": [
            {
                "id": str(row["id"]),
                "project_id": row["project_id"],
                "project_name": row["project_name"],
                "title": str(row["title"]),
                "starts_at": str(row["starts_at"]),
                "ends_at": str(row["ends_at"]),
                "timezone_name": str(row["timezone_name"]),
                "state": (
                    "IN_PROGRESS" if str(row["starts_at"]) <= now_utc_text < str(row["ends_at"])
                    else "OVERDUE" if str(row["ends_at"]) <= now_utc_text
                    else "UPCOMING"
                ),
            }
            for row in calendar_rows[:limit]
        ],
        "counts": {
            "attention_tasks": attention_total,
            "tasks_by_priority": priority_total,
            "tasks_due": due_task_total,
            "reminders_due": reminder_total,
            "calendar_events": calendar_total,
        },
        "truncated": {
            "attention_tasks": attention_total > limit,
            "tasks_by_priority": priority_total > limit,
            "tasks_due": due_task_total > limit,
            "reminders_due": reminder_total > limit,
            "calendar_events": calendar_total > limit,
        },
    }


@router.get("/system/errors", summary="Recent actionable local failures")
def system_errors(
    auth: AuthDep,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=200),
    unacknowledged_only: bool = False,
) -> dict[str, Any]:
    """Return safe failure metadata without prompts, outputs, logs or messages."""
    items: list[dict[str, Any]] = []
    total_count = 0
    for kind, table, failure_filter, timestamp_column in _ERROR_FEED_SOURCES:
        count_statement = (
            "SELECT COUNT(*) AS total FROM {table} AS record "
            "LEFT JOIN system_error_acknowledgements AS ack "
            "ON ack.source_kind=? AND ack.source_id=record.id AND ack.failure_at=record.{timestamp} "
            "WHERE {failure_filter} AND (?=0 OR ack.source_id IS NULL)"
        ).format(table=table, timestamp=timestamp_column, failure_filter=failure_filter)
        count = db.fetch_one(count_statement, (kind, int(unacknowledged_only)))
        total_count += int(count["total"]) if count else 0
        statement = (
            "SELECT record.id,record.status,record.{timestamp} AS occurred_at,"
            "ack.acknowledged_by,ack.acknowledged_at "
            "FROM {table} AS record LEFT JOIN system_error_acknowledgements AS ack "
            "ON ack.source_kind=? AND ack.source_id=record.id AND ack.failure_at=record.{timestamp} "
            "WHERE {failure_filter} AND (?=0 OR ack.source_id IS NULL) "
            "ORDER BY record.{timestamp} DESC LIMIT ?"
        ).format(table=table, timestamp=timestamp_column, failure_filter=failure_filter)
        rows = db.fetch_all(statement, (kind, int(unacknowledged_only), limit + 1))
        for row in rows[:limit]:
            items.append({
                "id": str(row["id"]),
                "kind": kind,
                "status": str(row["status"]),
                "occurred_at": str(row["occurred_at"]),
                "acknowledged_by": row["acknowledged_by"],
                "acknowledged_at": row["acknowledged_at"],
            })
    items.sort(key=lambda item: item["occurred_at"], reverse=True)
    return {
        "items": items[:limit],
        "limit": limit,
        "total_count": total_count,
        "truncated": total_count > limit,
        "generated_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }


@router.post("/system/errors/{source_kind}/{source_id}/acknowledge", summary="Acknowledge a local failure")
def acknowledge_system_error(
    source_kind: Literal["task", "execution", "quality", "release", "agent_workflow_attempt"],
    source_id: str,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    """Persist a review acknowledgement for a current actionable failure."""
    statement = _ERROR_SOURCE_STATUS_SQL[source_kind]
    event: dict[str, object] | None = None
    with db.transaction() as conn:
        source = conn.execute(statement, (source_id,)).fetchone()
        if source is None:
            raise NotFoundError("Current system failure not found", code="SYSTEM_ERROR_NOT_FOUND")
        failure_at = str(source["occurred_at"])
        existing = conn.execute(
            "SELECT source_kind,source_id,failure_at,acknowledged_by,acknowledged_at "
            "FROM system_error_acknowledgements WHERE source_kind=? AND source_id=?",
            (source_kind, source_id),
        ).fetchone()
        if existing is None or str(existing["failure_at"]) != failure_at:
            acknowledged_at = utc_now_iso()
            conn.execute(
                "INSERT INTO system_error_acknowledgements(source_kind,source_id,failure_at,acknowledged_by,acknowledged_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(source_kind,source_id) DO UPDATE SET "
                "failure_at=excluded.failure_at,acknowledged_by=excluded.acknowledged_by,"
                "acknowledged_at=excluded.acknowledged_at",
                (source_kind, source_id, failure_at, auth.user.id, acknowledged_at),
            )
            event = events.append_in_transaction(
                conn,
                channel="system",
                event_type="system.error.acknowledged",
                payload={"source_kind": source_kind, "source_id": source_id, "status": str(source["status"]), "failure_at": failure_at},
            )
        row = conn.execute(
            "SELECT source_kind,source_id,failure_at,acknowledged_by,acknowledged_at "
            "FROM system_error_acknowledgements WHERE source_kind=? AND source_id=?",
            (source_kind, source_id),
        ).fetchone()

    if event is not None:
        events.publish(event)
        audit.record(AuditEntry(
            actor=auth.user.id,
            action="system.error.acknowledge",
            entity_type=source_kind,
            entity_id=source_id,
        ))
    return {**dict(row), "created": event is not None}
