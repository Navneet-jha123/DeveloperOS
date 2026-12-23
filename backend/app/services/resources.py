"""Bounded local resource snapshots and audit/event-backed history."""

from __future__ import annotations

import ctypes
import math
import os
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.services.audit import AuditService
from app.services.events import EventService

MAX_RESOURCE_SAMPLES = 1000
RESOURCE_THRESHOLD_METRICS = ("memory_used_percent", "disk_used_percent")
RESOURCE_THRESHOLD_MIN_PERCENT = 5.0
RESOURCE_RECOVERY_GAP_PERCENT = 2.0


def memory_snapshot() -> dict[str, int | float | None]:
    """Read total/available physical memory using only platform APIs."""
    if sys.platform == "win32":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {"total_bytes": None, "available_bytes": None, "used_percent": None}
        total, available = int(status.ullTotalPhys), int(status.ullAvailPhys)
    elif hasattr(os, "sysconf"):
        try:
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
            total = page_size * int(os.sysconf("SC_PHYS_PAGES"))
            available = page_size * int(os.sysconf("SC_AVPHYS_PAGES"))
        except (OSError, ValueError):
            return {"total_bytes": None, "available_bytes": None, "used_percent": None}
    else:
        return {"total_bytes": None, "available_bytes": None, "used_percent": None}
    percent = round((total - available) * 100 / total, 1) if total else None
    return {"total_bytes": total, "available_bytes": available, "used_percent": percent}


def directory_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    try:
        for item in path.rglob("*"):
            try:
                if item.is_file() and not item.is_symlink():
                    total += item.stat().st_size
            except OSError:
                continue
    except OSError:
        return total
    return total


def resource_snapshot(db: Database, settings: Settings) -> dict[str, Any]:
    usage = shutil.disk_usage(settings.runtime_root)
    database_size = db.path.stat().st_size if db.path.exists() else 0
    wal_path = Path(f"{db.path}-wal")
    return {
        "platform": sys.platform,
        "memory": memory_snapshot(),
        "storage": {
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "used_percent": round(usage.used * 100 / usage.total, 1) if usage.total else None,
            "developer_os_bytes": directory_bytes(settings.runtime_root),
            "database_bytes": database_size,
            "database_wal_bytes": wal_path.stat().st_size if wal_path.exists() else 0,
            "backup_bytes": directory_bytes(settings.backups_dir),
        },
        "sampled_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }


def resource_thresholds(db: Database) -> dict[str, Any]:
    """Return configured local thresholds and their current sampled state."""
    rows = db.fetch_all(
        "SELECT metric,threshold_percent,recovery_percent,breached,observed_percent,"
        "configured_at,last_transition_at FROM system_resource_thresholds ORDER BY metric"
    )
    configured = {str(row["metric"]): dict(row) for row in rows}
    metrics: dict[str, dict[str, Any] | None] = {}
    for metric in RESOURCE_THRESHOLD_METRICS:
        row = configured.get(metric)
        if row is None:
            metrics[metric] = None
            continue
        metrics[metric] = {
            "threshold_percent": float(row["threshold_percent"]),
            "recovery_percent": float(row["recovery_percent"]),
            "breached": bool(row["breached"]),
            "observed_percent": (
                float(row["observed_percent"])
                if row["observed_percent"] is not None
                else None
            ),
            "configured_at": str(row["configured_at"]),
            "last_transition_at": row["last_transition_at"],
        }
    return {"metrics": metrics, "configured_count": len(configured)}


def update_resource_thresholds(
    db: Database,
    audit: AuditService,
    events: EventService,
    *,
    actor: str,
    changes: dict[str, float | None],
) -> dict[str, Any]:
    """Set or disable selected thresholds; omitted metrics are unchanged."""
    invalid = set(changes) - set(RESOURCE_THRESHOLD_METRICS)
    if invalid:
        raise ValueError(f"Unsupported resource metrics: {', '.join(sorted(invalid))}")

    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    changed: dict[str, float | None] = {}
    event: dict[str, Any] | None = None
    with db.transaction() as conn:
        for metric, value in changes.items():
            existing = conn.execute(
                "SELECT threshold_percent FROM system_resource_thresholds WHERE metric=?",
                (metric,),
            ).fetchone()
            if value is None:
                if existing is not None:
                    conn.execute("DELETE FROM system_resource_thresholds WHERE metric=?", (metric,))
                    changed[metric] = None
                continue

            threshold = float(value)
            if (
                not math.isfinite(threshold)
                or threshold < RESOURCE_THRESHOLD_MIN_PERCENT
                or threshold > 100.0
            ):
                raise ValueError("Resource thresholds must be finite percentages from 5 to 100")
            if existing is not None and math.isclose(
                float(existing["threshold_percent"]), threshold, rel_tol=0.0, abs_tol=1e-9
            ):
                continue

            recovery = max(0.0, threshold - RESOURCE_RECOVERY_GAP_PERCENT)
            conn.execute(
                "INSERT INTO system_resource_thresholds(metric,threshold_percent,recovery_percent,"
                "configured_at,configured_by) VALUES(?,?,?,?,?) "
                "ON CONFLICT(metric) DO UPDATE SET threshold_percent=excluded.threshold_percent,"
                "recovery_percent=excluded.recovery_percent,configured_at=excluded.configured_at,"
                "configured_by=excluded.configured_by",
                (metric, threshold, recovery, now, actor),
            )
            changed[metric] = threshold

        if changed:
            event = events.append_in_transaction(
                conn,
                channel="system",
                event_type="system.resource_thresholds.updated",
                payload={"metrics": changed},
            )

    if changed and event is not None:
        events.publish(event)
        audit.record(AuditEntry(
            actor=actor,
            action="system.resources.thresholds.update",
            entity_type="system_resource_threshold",
            entity_id=None,
            detail={"metrics": changed},
        ))
    return {**resource_thresholds(db), "changed": bool(changed)}


def record_resource_sample(
    db: Database,
    settings: Settings,
    audit: AuditService,
    events: EventService,
    *,
    actor: str,
) -> dict[str, Any]:
    """Persist one safe sample and retain only the newest bounded history."""
    snapshot = resource_snapshot(db, settings)
    memory, storage = snapshot["memory"], snapshot["storage"]
    transitions: list[dict[str, Any]] = []
    published_events: list[dict[str, Any]] = []
    sampled_at = str(snapshot["sampled_at"])
    with db.transaction() as conn:
        cursor = conn.execute(
            "INSERT INTO system_resource_samples("
            "sampled_at,actor,memory_total_bytes,memory_available_bytes,memory_used_percent,"
            "disk_total_bytes,disk_used_bytes,disk_free_bytes,disk_used_percent,runtime_bytes,"
            "database_bytes,database_wal_bytes,backup_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                snapshot["sampled_at"], actor,
                memory["total_bytes"], memory["available_bytes"], memory["used_percent"],
                storage["total_bytes"], storage["used_bytes"], storage["free_bytes"],
                storage["used_percent"], storage["developer_os_bytes"],
                storage["database_bytes"], storage["database_wal_bytes"], storage["backup_bytes"],
            ),
        )
        sample_id = int(cursor.lastrowid)
        conn.execute(
            "DELETE FROM system_resource_samples WHERE id NOT IN "
            "(SELECT id FROM system_resource_samples ORDER BY id DESC LIMIT ?)",
            (MAX_RESOURCE_SAMPLES,),
        )
        sample_event = events.append_in_transaction(
            conn,
            channel="system",
            event_type="system.resources_sampled",
            payload={"sample_id": sample_id, "sampled_at": sampled_at},
        )
        published_events.append(sample_event)

        threshold_rows = conn.execute(
            "SELECT metric,threshold_percent,recovery_percent,breached "
            "FROM system_resource_thresholds ORDER BY metric"
        ).fetchall()
        observed_values = {
            "memory_used_percent": memory["used_percent"],
            "disk_used_percent": storage["used_percent"],
        }
        for row in threshold_rows:
            metric = str(row["metric"])
            observed = observed_values[metric]
            if observed is None:
                continue
            value = float(observed)
            threshold = float(row["threshold_percent"])
            recovery = float(row["recovery_percent"])
            was_breached = bool(row["breached"])
            is_breached = (
                value >= threshold
                if not was_breached
                else value > recovery
            )
            transitioned = is_breached != was_breached
            conn.execute(
                "UPDATE system_resource_thresholds SET observed_percent=?,breached=?,"
                "last_transition_at=CASE WHEN ? THEN ? ELSE last_transition_at END WHERE metric=?",
                (value, int(is_breached), int(transitioned), sampled_at, metric),
            )
            if not transitioned:
                continue
            state = "EXCEEDED" if is_breached else "RECOVERED"
            transition = {
                "metric": metric,
                "state": state,
                "observed_percent": value,
                "threshold_percent": threshold,
                "recovery_percent": recovery,
            }
            transitions.append(transition)
            published_events.append(events.append_in_transaction(
                conn,
                channel="system",
                event_type=(
                    "system.resource_threshold.exceeded"
                    if is_breached
                    else "system.resource_threshold.recovered"
                ),
                payload={**transition, "sample_id": sample_id, "transitioned_at": sampled_at},
            ))

    audit.record(AuditEntry(
        actor=actor,
        action="system.resources.sample",
        entity_type="system_resource_sample",
        entity_id=str(sample_id),
        detail={"sampled_at": snapshot["sampled_at"]},
        source="scheduler" if actor == "system" else "backend",
    ))
    for transition in transitions:
        audit.record(AuditEntry(
            actor=actor,
            action=(
                "system.resources.threshold.exceeded"
                if transition["state"] == "EXCEEDED"
                else "system.resources.threshold.recovered"
            ),
            entity_type="system_resource_threshold",
            entity_id=str(transition["metric"]),
            detail={
                "sample_id": sample_id,
                "observed_percent": transition["observed_percent"],
                "threshold_percent": transition["threshold_percent"],
            },
            source="scheduler" if actor == "system" else "backend",
        ))
    for event in published_events:
        events.publish(event)
    return {"id": sample_id, **snapshot, "alerts": transitions}
