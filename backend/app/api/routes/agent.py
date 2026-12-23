"""Agent health and status endpoints.

The agent is not a separate process: it is the backend's execution surface.
These endpoints exist so a phone can answer "is the laptop reachable and is
OpenCode alive?" with one cheap request, without submitting anything.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep, OwnerAuthDep, get_opencode_adapter
from app.core.utils import utc_now_iso
from app.database.migrations import LATEST_VERSION, current_version
from app.models.entities import AuditEntry
from app.opencode.adapter import OpenCodeRequestError, OpenCodeUnavailableError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agent", tags=["agent"])
MAX_AGENT_CONCURRENCY = 8


class AgentSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_concurrency: int = Field(ge=1, le=MAX_AGENT_CONCURRENCY)


@router.get("/health", summary="Agent liveness")
def health(db: DatabaseDep) -> dict[str, Any]:
    """Unauthenticated liveness probe.

    Deliberately carries no secret material: version, schema state and
    integrity only. It is what a load balancer or the phone's connection test
    would call.
    """
    return {
        "status": "ok",
        "service": "developer-os-agent",
        "time": utc_now_iso(),
        "schema_version": current_version(db),
        "expected_schema_version": LATEST_VERSION,
    }


@router.get("/status", summary="Agent, OpenCode and queue status")
def status(
    auth: AuthDep,
    db: DatabaseDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    """Everything a controller needs in one call."""
    opencode: dict[str, Any]
    if adapter is None:
        opencode = {"available": False, "reason": "service not running or service.json missing"}
    else:
        try:
            info = adapter.health()
            opencode = {
                "available": True,
                "version": info.get("version"),
                "url": info.get("url"),
                "pid": info.get("pid"),
            }
        except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
            opencode = {"available": False, "reason": str(exc)}
        finally:
            close = getattr(adapter, "close", None)
            if callable(close):
                close()

    counts: dict[str, int] = {}
    for name, sql in (
        ("executions_running", "SELECT COUNT(*) AS n FROM executions WHERE status IN ('PENDING','DISPATCHED','RUNNING')"),
        ("executions_total", "SELECT COUNT(*) AS n FROM executions"),
        ("approvals_pending", "SELECT COUNT(*) AS n FROM approvals WHERE status = 'PENDING'"),
        ("devices_active", "SELECT COUNT(*) AS n FROM devices WHERE status = 'ACTIVE'"),
        ("events_latest_seq", "SELECT COALESCE(MAX(seq), 0) AS n FROM events"),
    ):
        row = db.fetch_one(sql)
        counts[name] = int(row["n"]) if row else 0

    max_concurrency = max(1, _setting_int(db, "agent.max_concurrency", 1))
    running = counts["executions_running"]

    return {
        "status": "ok",
        "time": utc_now_iso(),
        "agent": {
            "enabled": _setting_int(db, "agent.enabled", 0) == 1,
            "max_concurrency": max_concurrency,
            "running": running,
            "accepting_work": running < max_concurrency,
        },
        "opencode": opencode,
        "counts": counts,
        "schema_version": current_version(db),
    }


@router.get("/settings", summary="Read local agent execution settings")
def agent_settings(auth: AuthDep, db: DatabaseDep) -> dict[str, int]:
    return {"max_concurrency": max(1, _setting_int(db, "agent.max_concurrency", 1))}


@router.patch("/settings", summary="Update local agent execution settings")
def update_agent_settings(
    payload: AgentSettingsUpdate,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, int]:
    previous = max(1, _setting_int(db, "agent.max_concurrency", 1))
    now = utc_now_iso()
    db.execute(
        "INSERT INTO settings(key,value,updated_at) VALUES('agent.max_concurrency',?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (str(payload.max_concurrency), now),
    )
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="agent.settings.update",
        entity_type="agent_settings",
        entity_id="agent.max_concurrency",
        detail={"previous": previous, "max_concurrency": payload.max_concurrency},
    ))
    events.emit(
        channel="system",
        event_type="agent.settings_updated",
        payload={"max_concurrency": payload.max_concurrency},
    )
    return {"max_concurrency": payload.max_concurrency}


def _setting_int(db: DatabaseDep, key: str, default: int) -> int:
    row = db.fetch_one("SELECT value FROM settings WHERE key = ?", (key,))
    if row is None:
        return default
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return default
