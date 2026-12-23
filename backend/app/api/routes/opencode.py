"""OpenCode status and session endpoints (read-oriented)."""

from __future__ import annotations

import json
import logging
import math
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from app.api.dependencies import (
    AuditDep,
    AuthDep,
    DatabaseDep,
    EventsDep,
    OwnerAuthDep,
    WorkspaceRootsDep,
    get_opencode_adapter,
)
from app.core.errors import AppError
from app.core.utils import utc_now_iso
from app.models.entities import AuditEntry
from app.security.paths import resolve_within
from app.opencode.adapter import (
    OpenCodeRequestError,
    OpenCodeUnavailableError,
    OpenCodeSession,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/opencode", tags=["opencode"])

_SESSION_ARCHIVE_MESSAGE_LIMIT = 200
_SESSION_ARCHIVE_CAPTURE_MAX_BYTES = 2 * 1024 * 1024
_SESSION_ARCHIVE_ITEM_MAX_BYTES = 8 * 1024 * 1024
_SESSION_ARCHIVE_TOTAL_MAX_BYTES = 256 * 1024 * 1024
_SESSION_ARCHIVE_MAX_ITEMS = 200


class OpenCodeUnavailableResponse(BaseModel):
    available: bool = False
    reason: str


def _require_adapter(adapter):
    if adapter is None:
        raise AppError(
            "OpenCode is not running. Start it with 'opencode service start'.",
            status_code=503,
            code="OPENCODE_UNAVAILABLE",
        )
    return adapter


def _close_adapter(adapter) -> None:
    close = getattr(adapter, "close", None)
    if callable(close):
        close()


def _safe_usage_number(value: Any) -> int | float | None:
    """Accept only finite, non-negative numbers from the upstream usage record."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        finite = math.isfinite(value)
    except OverflowError:
        return None
    if not finite or value < 0:
        return None
    return value


def _safe_token_count(value: Any) -> int | None:
    """Token fields are counts; discard booleans, fractions, negatives and overflow."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _session_usage(session: OpenCodeSession) -> dict[str, Any]:
    """Return the usage fields OpenCode reports, without passing through raw data."""
    raw = session.raw if isinstance(session.raw, dict) else {}
    raw_tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else {}
    cache = raw_tokens.get("cache") if isinstance(raw_tokens.get("cache"), dict) else {}
    tokens = {
        "input": _safe_token_count(raw_tokens.get("input")),
        "output": _safe_token_count(raw_tokens.get("output")),
        "reasoning": _safe_token_count(raw_tokens.get("reasoning")),
        "cache_read": _safe_token_count(cache.get("read")),
        "cache_write": _safe_token_count(cache.get("write")),
    }
    reported_cost = _safe_usage_number(raw.get("cost"))
    available = reported_cost is not None or any(value is not None for value in tokens.values())
    return {
        "session_id": session.id,
        "source": "OpenCode",
        "available": available,
        "reported_cost_usd": reported_cost,
        "tokens": tokens,
    }


def _usage_totals(db: DatabaseDep) -> dict[str, Any]:
    row = db.fetch_one(
        "SELECT COUNT(*) AS sessions, "
        "SUM(CASE WHEN usage_available=1 THEN 1 ELSE 0 END) AS sessions_with_usage, "
        "COUNT(reported_cost_usd) AS sessions_with_cost, SUM(reported_cost_usd) AS reported_cost_usd, "
        "COUNT(input_tokens) AS sessions_with_tokens, SUM(input_tokens) AS input_tokens, "
        "SUM(output_tokens) AS output_tokens, SUM(reasoning_tokens) AS reasoning_tokens, "
        "SUM(cache_read_tokens) AS cache_read_tokens, SUM(cache_write_tokens) AS cache_write_tokens, "
        "MAX(observed_at) AS last_synced_at FROM opencode_usage_snapshots"
    )
    values = dict(row) if row is not None else {}
    return {
        "sessions": int(values.get("sessions") or 0),
        "sessions_with_usage": int(values.get("sessions_with_usage") or 0),
        "sessions_with_cost": int(values.get("sessions_with_cost") or 0),
        "reported_cost_usd": values.get("reported_cost_usd"),
        "sessions_with_tokens": int(values.get("sessions_with_tokens") or 0),
        "tokens": {
            "input": values.get("input_tokens"),
            "output": values.get("output_tokens"),
            "reasoning": values.get("reasoning_tokens"),
            "cache_read": values.get("cache_read_tokens"),
            "cache_write": values.get("cache_write_tokens"),
        },
        "last_synced_at": values.get("last_synced_at"),
    }


def _usage_snapshot_values(session: OpenCodeSession, observed_at: str) -> tuple[Any, ...]:
    usage = _session_usage(session)
    return (
        session.id,
        session.model_provider,
        session.model_id,
        usage["tokens"]["input"],
        usage["tokens"]["output"],
        usage["tokens"]["reasoning"],
        usage["tokens"]["cache_read"],
        usage["tokens"]["cache_write"],
        usage["reported_cost_usd"],
        int(usage["available"]),
        observed_at,
    )


def _upsert_usage_snapshot(conn, values: tuple[Any, ...]) -> None:
    conn.execute(
        "INSERT INTO opencode_usage_snapshots("
        "session_id,model_provider,model_id,input_tokens,output_tokens,reasoning_tokens,"
        "cache_read_tokens,cache_write_tokens,reported_cost_usd,usage_available,observed_at"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET "
        "model_provider=excluded.model_provider,model_id=excluded.model_id,"
        "input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens,"
        "reasoning_tokens=excluded.reasoning_tokens,cache_read_tokens=excluded.cache_read_tokens,"
        "cache_write_tokens=excluded.cache_write_tokens,reported_cost_usd=excluded.reported_cost_usd,"
        "usage_available=excluded.usage_available,observed_at=excluded.observed_at",
        values,
    )


def _session_dict(session: OpenCodeSession) -> dict[str, Any]:
    return {
        "id": session.id,
        "title": session.title,
        "directory": session.directory,
        "project_id": session.project_id,
        "agent": session.agent,
        "model_id": session.model_id,
        "model_provider": session.model_provider,
        "outcome": session.outcome,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "archived": session.archived_at is not None,
    }


def _merge_archived_messages(previous: list[dict[str, Any]], latest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge bounded refreshes by upstream message ID, keeping upstream edits."""
    merged = list(previous)
    positions: dict[str, int] = {}
    for index, message in enumerate(merged):
        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id:
            raise AppError("Stored session snapshot is invalid", status_code=500, code="SESSION_ARCHIVE_INVALID")
        positions[message_id] = index
    for message in latest:
        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id:
            raise AppError("OpenCode returned a message without an id", status_code=502, code="SESSION_HISTORY_INVALID")
        position = positions.get(message_id)
        if position is None:
            positions[message_id] = len(merged)
            merged.append(message)
        else:
            merged[position] = message
    return merged


def _catalog_payload(provider_payload: dict[str, Any], model_payload: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Whitelist catalogue fields; never pass provider settings or headers through."""
    source = provider_payload.get("providers", provider_payload.get("all", provider_payload.get("data", [])))
    if isinstance(source, dict):
        source = [dict(value, id=value.get("id", key)) for key, value in source.items() if isinstance(value, dict)]
    providers = [item for item in source if isinstance(item, dict)] if isinstance(source, list) else []
    connected_raw = provider_payload.get("connected", [])
    connected = set()
    if isinstance(connected_raw, list):
        connected = {
            provider_id for item in connected_raw
            for provider_id in [item.get("id") if isinstance(item, dict) else item]
            if isinstance(provider_id, str)
        }
    models_source = model_payload.get("models", model_payload)
    model_groups: dict[str, list[dict[str, Any]]] = {}
    if isinstance(models_source, list):
        for model in models_source:
            if isinstance(model, dict) and isinstance(model.get("providerID"), str) and model["providerID"]:
                model_groups.setdefault(model["providerID"], []).append(model)
    elif isinstance(models_source, dict):
        for provider_id, entries in models_source.items():
            if isinstance(entries, dict) and "models" in entries:
                entries = entries["models"]
            models = [dict(item, id=item.get("id", key)) for key, item in entries.items() if isinstance(item, dict)] if isinstance(entries, dict) else entries if isinstance(entries, list) else []
            for model in models:
                if isinstance(model, dict):
                    model.setdefault("providerID", provider_id)
            model_groups[str(provider_id)] = [item for item in models if isinstance(item, dict)]
    result = []
    for provider in providers:
        provider_id = provider.get("id")
        if not isinstance(provider_id, str) or not provider_id.strip() or len(provider_id) > 120:
            continue
        safe_models = []
        for model in model_groups.get(provider_id, []):
            model_id = model.get("modelID") or model.get("id")
            if not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 200:
                continue
            cost = model.get("cost") or []
            cost = cost[0] if isinstance(cost, list) and cost and isinstance(cost[0], dict) else cost if isinstance(cost, dict) else {}
            capabilities = model.get("capabilities") if isinstance(model.get("capabilities"), dict) else {}
            limits = model.get("limit") if isinstance(model.get("limit"), dict) else {}
            enabled_value = model.get("enabled", True)
            type_value = model.get("type", "chat")
            family_value = model.get("family")
            status_value = model.get("status", "unknown")
            tools_value = capabilities.get("tools", False)
            safe_models.append({
                "id": model_id,
                "name": model.get("name") if isinstance(model.get("name"), str) and model["name"].strip() else model_id,
                "type": type_value if isinstance(type_value, str) else "chat",
                "family": family_value if isinstance(family_value, str) else None,
                "enabled": enabled_value if isinstance(enabled_value, bool) else False,
                "status": status_value if isinstance(status_value, str) else "unknown",
                "capabilities": {
                    "tools": tools_value if isinstance(tools_value, bool) else False,
                    "input": [item for item in capabilities.get("input", [])[:32] if isinstance(item, str)][:32]
                    if isinstance(capabilities.get("input"), list) else [],
                    "output": [item for item in capabilities.get("output", [])[:32] if isinstance(item, str)][:32]
                    if isinstance(capabilities.get("output"), list) else [],
                },
                "context_limit": _safe_token_count(limits.get("context")),
                "output_limit": _safe_token_count(limits.get("output")),
                "cost_usd_per_million": {
                    "input": _safe_usage_number(cost.get("input")),
                    "output": _safe_usage_number(cost.get("output")),
                },
            })
        provider_name = provider.get("name")
        activation = provider.get("activation", "unknown")
        result.append({
            "id": provider_id,
            "name": provider_name if isinstance(provider_name, str) and provider_name.strip() else provider_id,
            "activation": activation if isinstance(activation, str) else "unknown",
            "connected": provider_id in connected,
            "catalog_state": "listed by OpenCode",
            "models": safe_models,
        })
    default = provider_payload.get("default", {})
    return result, default if isinstance(default, dict) else {}


class SessionModelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_id: str = Field(min_length=1, max_length=120)
    model_id: str = Field(min_length=1, max_length=200)


class PermissionReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["once", "reject"]


class ModelTaskPolicyWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_provider_id: str = Field(min_length=1, max_length=120)
    preferred_model_id: str = Field(min_length=1, max_length=200)
    fallback_provider_id: str | None = Field(default=None, min_length=1, max_length=120)
    fallback_model_id: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def fallback_pair_is_complete(self) -> "ModelTaskPolicyWrite":
        if (self.fallback_provider_id is None) != (self.fallback_model_id is None):
            raise ValueError("fallback_provider_id and fallback_model_id must be set together")
        return self


class SessionRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def reject_control_characters(cls, value: str) -> str:
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("title cannot contain control characters")
        return value


class SessionArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archived: StrictBool


_TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")


def _policy_dict(row) -> dict[str, Any]:
    return {
        "task_type": row["task_type"],
        "preferred_provider_id": row["preferred_provider_id"],
        "preferred_model_id": row["preferred_model_id"],
        "fallback_provider_id": row["fallback_provider_id"],
        "fallback_model_id": row["fallback_model_id"],
        "updated_at": row["updated_at"],
    }


def _model_is_enabled(providers: list[dict[str, Any]], provider_id: str, model_id: str) -> bool:
    return any(
        provider["id"] == provider_id
        and any(model["id"] == model_id and model["enabled"] for model in provider["models"])
        for provider in providers
    )


def resolve_task_model(db, adapter, task_type: str) -> dict[str, str]:
    """Resolve a configured model from the live OpenCode catalogue.

    Fallback is for a missing, disabled, or disconnected catalogue entry only;
    provider inference failures are returned to the caller without retrying.
    """
    row = db.fetch_one("SELECT * FROM model_task_policies WHERE task_type=?", (task_type,))
    if row is None:
        raise AppError("No model policy is configured for this task type.", status_code=404, code="MODEL_POLICY_NOT_FOUND")
    providers_payload = adapter.list_providers()
    models_payload = adapter.list_models()
    providers, _ = _catalog_payload(providers_payload, models_payload)
    connected = {provider["id"] for provider in providers if provider["connected"]}

    def usable(provider_id: str | None, model_id: str | None) -> bool:
        return bool(
            provider_id and model_id and provider_id in connected
            and _model_is_enabled(providers, provider_id, model_id)
        )

    preferred_provider = str(row["preferred_provider_id"])
    preferred_model = str(row["preferred_model_id"])
    if usable(preferred_provider, preferred_model):
        return {"provider_id": preferred_provider, "model_id": preferred_model}
    fallback_provider = row["fallback_provider_id"]
    fallback_model = row["fallback_model_id"]
    if usable(fallback_provider, fallback_model):
        return {"provider_id": str(fallback_provider), "model_id": str(fallback_model)}
    raise AppError(
        "Neither the preferred nor fallback model is currently enabled and connected in OpenCode.",
        status_code=409,
        code="MODEL_POLICY_UNAVAILABLE",
    )


@router.get("/model-policies", summary="List task-specific model policies")
def list_model_policies(auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    rows = db.fetch_all("SELECT * FROM model_task_policies ORDER BY task_type")
    return {"items": [_policy_dict(row) for row in rows]}


@router.put("/model-policies/{task_type}", summary="Create or update a task-specific model policy")
def put_model_policy(
    task_type: Annotated[str, Path(min_length=2, max_length=32)],
    payload: ModelTaskPolicyWrite,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    if not _TASK_TYPE_PATTERN.fullmatch(task_type):
        raise AppError("Task type must be a lowercase identifier.", status_code=422, code="INVALID_MODEL_TASK_TYPE")
    adapter = _require_adapter(adapter)
    try:
        providers_payload = adapter.list_providers()
        models_payload = adapter.list_models()
        providers, _ = _catalog_payload(providers_payload, models_payload)
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        raise AppError("OpenCode model catalogue is unavailable", status_code=503, code="MODEL_CATALOG_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)
    selections = [(payload.preferred_provider_id, payload.preferred_model_id)]
    if payload.fallback_provider_id and payload.fallback_model_id:
        selections.append((payload.fallback_provider_id, payload.fallback_model_id))
    if any(not _model_is_enabled(providers, provider_id, model_id) for provider_id, model_id in selections):
        raise AppError("Policies must refer to enabled models in the current OpenCode catalogue.", status_code=422, code="MODEL_NOT_AVAILABLE")

    updated_at = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO model_task_policies(task_type,preferred_provider_id,preferred_model_id,"
            "fallback_provider_id,fallback_model_id,updated_by,updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(task_type) DO UPDATE SET preferred_provider_id=excluded.preferred_provider_id,"
            "preferred_model_id=excluded.preferred_model_id,fallback_provider_id=excluded.fallback_provider_id,"
            "fallback_model_id=excluded.fallback_model_id,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
            (task_type, payload.preferred_provider_id, payload.preferred_model_id,
             payload.fallback_provider_id, payload.fallback_model_id, auth.user.id, updated_at),
        )
    policy = _policy_dict(db.fetch_one("SELECT * FROM model_task_policies WHERE task_type=?", (task_type,)))
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.model_policy.update",
        entity_type="model_task_policy",
        entity_id=task_type,
        detail={key: policy[key] for key in (
            "preferred_provider_id", "preferred_model_id", "fallback_provider_id", "fallback_model_id"
        )},
    ))
    events.emit(channel="system", event_type="opencode.model_policy_updated", payload={"task_type": task_type})
    return policy


@router.delete("/model-policies/{task_type}", summary="Delete a task-specific model policy")
def delete_model_policy(
    task_type: Annotated[str, Path(min_length=2, max_length=32)],
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    if not _TASK_TYPE_PATTERN.fullmatch(task_type):
        raise AppError("Task type must be a lowercase identifier.", status_code=422, code="INVALID_MODEL_TASK_TYPE")
    with db.transaction() as conn:
        cursor = conn.execute("DELETE FROM model_task_policies WHERE task_type=?", (task_type,))
    if cursor.rowcount == 0:
        raise AppError("No model policy exists for this task type.", status_code=404, code="MODEL_POLICY_NOT_FOUND")
    audit.record(AuditEntry(actor=auth.user.id, action="opencode.model_policy.delete", entity_type="model_task_policy", entity_id=task_type))
    events.emit(channel="system", event_type="opencode.model_policy_deleted", payload={"task_type": task_type})
    return {"task_type": task_type, "deleted": True}


def _safe_agents(raw_agents: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Expose only public selection metadata; never return prompts or permissions."""
    safe: list[dict[str, str]] = []
    for agent in raw_agents:
        agent_id = agent.get("id")
        mode = agent.get("mode")
        if not isinstance(agent_id, str) or not agent_id or mode not in ("primary", "all"):
            continue
        if agent.get("hidden") is True or agent.get("disabled") is True:
            continue
        name = agent.get("name")
        description = agent.get("description")
        safe.append({
            "id": agent_id[:120],
            "name": str(name or agent_id)[:160],
            "description": str(description or "")[:500],
            "mode": mode,
        })
    return safe


def _active_execution_sessions(db: DatabaseDep) -> dict[str, dict[str, str]]:
    """Map only currently running Developer OS executions to their OpenCode sessions."""
    rows = db.fetch_all(
        "SELECT id,task_id,project_id,opencode_session_id FROM executions "
        "WHERE status IN ('DISPATCHED','RUNNING') AND opencode_session_id IS NOT NULL "
        "ORDER BY updated_at DESC LIMIT 32"
    )
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        session_id = row["opencode_session_id"]
        if isinstance(session_id, str) and session_id:
            result[session_id] = {
                "execution_id": str(row["id"]),
                "task_id": str(row["task_id"]),
                "project_id": str(row["project_id"]),
            }
    return result


def _safe_permission_requests(
    rows: list[dict[str, Any]], active_sessions: dict[str, dict[str, str]]
) -> list[dict[str, Any]]:
    """Return pending requests only for active Developer OS executions.

    Upstream metadata and save patterns are deliberately omitted. Action
    resources are bounded because the owner needs them to make an informed
    decision; they are never copied to audit records or activity events.
    """
    safe: list[dict[str, Any]] = []
    seen: set[str] = set()
    for request in rows:
        if len(safe) >= 200:
            break
        if not isinstance(request, dict):
            continue
        request_id = request.get("id")
        session_id = request.get("sessionID")
        action = request.get("action")
        resources_raw = request.get("resources")
        if (
            not isinstance(request_id, str) or not request_id or len(request_id) > 200
            or not isinstance(session_id, str) or session_id not in active_sessions
            or not isinstance(action, str) or not action.strip() or len(action) > 120
            or request_id in seen
        ):
            continue
        resources = [
            value[:1000] for value in resources_raw[:64]
            if isinstance(value, str)
        ] if isinstance(resources_raw, list) else []
        message = request.get("message")
        scope = active_sessions[session_id]
        safe.append({
            "id": request_id,
            "session_id": session_id,
            "execution_id": scope["execution_id"],
            "task_id": scope["task_id"],
            "project_id": scope["project_id"],
            "action": action[:120],
            "resources": resources,
            "message": message[:1000] if isinstance(message, str) and message else None,
        })
        seen.add(request_id)
    return safe


def _open_code_permission_requests(adapter) -> list[dict[str, Any]]:
    reader = getattr(adapter, "list_permission_requests", None)
    if not callable(reader):
        raise AppError(
            "This OpenCode service does not expose permission requests.",
            status_code=503,
            code="OPENCODE_PERMISSION_API_UNAVAILABLE",
        )
    rows = reader()
    if not isinstance(rows, list) or any(not isinstance(item, dict) for item in rows):
        raise AppError(
            "OpenCode returned invalid permission request data.",
            status_code=502,
            code="OPENCODE_PERMISSION_RESPONSE_INVALID",
        )
    return rows


@router.get("/permissions", summary="Pending tool permissions for Developer OS executions")
def pending_tool_permissions(
    auth: AuthDep,
    db: DatabaseDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        rows = _open_code_permission_requests(adapter)
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode permission requests are unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    except OpenCodeRequestError as exc:
        status_code = 503 if exc.status in {404, 405, 501} else 502
        code = "OPENCODE_PERMISSION_API_UNAVAILABLE" if status_code == 503 else "OPENCODE_PERMISSION_ERROR"
        raise AppError("OpenCode permission requests are unavailable", status_code=status_code, code=code) from exc
    finally:
        _close_adapter(adapter)
    items = _safe_permission_requests(rows, _active_execution_sessions(db))
    return {"items": items, "total": len(items), "source": "OpenCode", "checked_at": utc_now_iso()}


@router.post("/permissions/{request_id}/reply", summary="Approve once or reject an OpenCode tool permission")
def reply_tool_permission(
    request_id: Annotated[str, Path(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.:-]+$")],
    payload: PermissionReply,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        rows = _open_code_permission_requests(adapter)
        active_sessions = _active_execution_sessions(db)
        item = next((
            candidate for candidate in _safe_permission_requests(rows, active_sessions)
            if candidate["id"] == request_id
        ), None)
        if item is None:
            raise AppError(
                "Pending permission request not found for an active Developer OS execution.",
                status_code=404,
                code="OPENCODE_PERMISSION_NOT_FOUND",
            )
        reply = getattr(adapter, "reply_permission_request", None)
        if not callable(reply):
            raise AppError(
                "This OpenCode service does not support permission replies.",
                status_code=503,
                code="OPENCODE_PERMISSION_API_UNAVAILABLE",
            )
        reply(item["session_id"], request_id, decision=payload.decision)
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode permission reply could not be delivered", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError("Permission request is no longer pending", status_code=409, code="OPENCODE_PERMISSION_STALE") from exc
        status_code = 503 if exc.status in {405, 501} else 502
        code = "OPENCODE_PERMISSION_API_UNAVAILABLE" if status_code == 503 else "OPENCODE_PERMISSION_ERROR"
        raise AppError("OpenCode permission reply could not be delivered", status_code=status_code, code=code) from exc
    finally:
        _close_adapter(adapter)

    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.permission.reply",
        entity_type="opencode_permission_request",
        entity_id=request_id,
        detail={"execution_id": item["execution_id"], "decision": payload.decision},
    ))
    events.emit(
        channel="system",
        event_type="opencode.permission_decided",
        execution_id=item["execution_id"],
        task_id=item["task_id"],
        device_id=auth.device_id,
        payload={"request_id": request_id, "decision": payload.decision},
    )
    return {"request_id": request_id, "execution_id": item["execution_id"], "decision": payload.decision, "replied": True}


@router.get("/agents", summary="Read registered OpenCode agents")
def agent_catalog(
    auth: AuthDep,
    roots: WorkspaceRootsDep,
    workspace_path: Annotated[str | None, Query(max_length=500)] = None,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        directory = str(resolve_within(workspace_path, roots)) if workspace_path else None
        agents = _safe_agents(adapter.list_agents(directory=directory))
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        raise AppError("OpenCode agent catalogue is unavailable", status_code=503, code="AGENT_CATALOG_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)
    from app.core.utils import utc_now_iso
    return {"items": agents, "source": "OpenCode", "checked_at": utc_now_iso()}


@router.get("/providers/models", summary="Read OpenCode provider and model catalogue")
def provider_model_catalog(auth: AuthDep, adapter=Depends(get_opencode_adapter)) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        provider_payload = adapter.list_providers()
        model_payload = adapter.list_models()
        default = adapter.default_model()
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        raise AppError("OpenCode model catalogue is unavailable", status_code=503, code="MODEL_CATALOG_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)
    providers, _ = _catalog_payload(provider_payload, model_payload)
    safe_default = {key: default[key] for key in ("providerID", "modelID", "variant") if key in default}
    from app.core.utils import utc_now_iso
    return {"providers": providers, "default": safe_default, "source": "OpenCode", "checked_at": utc_now_iso()}


@router.post("/sessions/{session_id}/model", summary="Switch an OpenCode session model")
def switch_session_model(session_id: str, payload: SessionModelSelection, auth: AuthDep, adapter=Depends(get_opencode_adapter)) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        providers_payload = adapter.list_providers()
        models_payload = adapter.list_models()
        providers, _ = _catalog_payload(providers_payload, models_payload)
        allowed = any(provider["id"] == payload.provider_id and any(model["id"] == payload.model_id and model["enabled"] for model in provider["models"]) for provider in providers)
        if not allowed:
            raise AppError("Select an enabled model from the current OpenCode catalogue", status_code=422, code="MODEL_NOT_AVAILABLE")
        active = adapter.active_sessions()
        if isinstance(active, dict) and session_id in active:
            raise AppError("A running session cannot change models", status_code=409, code="SESSION_BUSY")
        adapter.switch_session_model(session_id, provider_id=payload.provider_id, model_id=payload.model_id)
    except AppError:
        raise
    except OpenCodeRequestError as exc:
        code = "SESSION_NOT_FOUND" if exc.status == 404 else "MODEL_SWITCH_FAILED"
        raise AppError("OpenCode could not switch the session model", status_code=exc.status if exc.status == 404 else 502, code=code) from exc
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode is unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)
    return {"session_id": session_id, "provider_id": payload.provider_id, "model_id": payload.model_id, "changed": True}


@router.get("/status", summary="OpenCode service availability")
def status(auth: AuthDep, adapter=Depends(get_opencode_adapter)) -> dict[str, Any]:
    if adapter is None:
        return {
            "available": False,
            "reason": "The OpenCode service is not running or service.json is missing.",
        }
    try:
        health = adapter.health()
        health["available"] = True
        return health
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        return {"available": False, "reason": str(exc)}


@router.get("/sessions", summary="List OpenCode sessions")
def list_sessions(
    auth: AuthDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    archived: bool | None = None,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        if archived is None:
            sessions = adapter.list_sessions(limit=limit)
        else:
            sessions = adapter.list_sessions(limit=limit, archived=archived)
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        raise AppError(str(exc), status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    return {"items": [_session_dict(s) for s in sessions], "total": len(sessions)}


@router.get("/sessions/{session_id}", summary="Retrieve an OpenCode session")
def get_session(
    session_id: str, auth: AuthDep, adapter=Depends(get_opencode_adapter)
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        return _session_dict(adapter.get_session(session_id))
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError(
                "Session not found in OpenCode", status_code=404, code="SESSION_NOT_FOUND"
            ) from exc
        raise AppError(str(exc), status_code=502, code="OPENCODE_ERROR") from exc
    except OpenCodeUnavailableError as exc:
        raise AppError(str(exc), status_code=503, code="OPENCODE_UNAVAILABLE") from exc


@router.patch("/sessions/{session_id}", summary="Rename an OpenCode session")
def rename_session(
    session_id: str,
    payload: SessionRenameRequest,
    auth: AuthDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    """Rename a session without storing its title in Developer OS audit/events."""
    adapter = _require_adapter(adapter)
    try:
        if session_id in adapter.active_sessions():
            raise AppError(
                "A running session cannot be renamed",
                status_code=409,
                code="SESSION_BUSY",
            )
        session = adapter.rename_session(session_id, title=payload.title)
    except AppError:
        raise
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError(
                "Session not found in OpenCode", status_code=404, code="SESSION_NOT_FOUND"
            ) from exc
        raise AppError(
            "OpenCode could not rename the session",
            status_code=502,
            code="SESSION_RENAME_FAILED",
        ) from exc
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode is unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)

    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.session.rename",
        entity_type="opencode_session",
        entity_id=session_id,
        detail={"title_length": len(payload.title)},
    ))
    events.emit(
        channel="system",
        event_type="opencode.session_renamed",
        payload={"session_id": session_id},
    )
    return {**_session_dict(session), "changed": True}


@router.patch("/sessions/{session_id}/archive", summary="Archive or restore an OpenCode session")
def set_session_archived(
    session_id: str,
    payload: SessionArchiveRequest,
    auth: AuthDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    """Archive or restore a session; the upstream history remains intact."""
    adapter = _require_adapter(adapter)
    try:
        if session_id in adapter.active_sessions():
            raise AppError(
                "A running session cannot be archived",
                status_code=409,
                code="SESSION_BUSY",
            )
        adapter.set_session_archived(session_id, archived=payload.archived)
    except AppError:
        raise
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError(
                "Session not found in OpenCode", status_code=404, code="SESSION_NOT_FOUND"
            ) from exc
        raise AppError(
            "OpenCode could not update the session archive state",
            status_code=502,
            code="SESSION_ARCHIVE_FAILED",
        ) from exc
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode is unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)

    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.session.archive" if payload.archived else "opencode.session.unarchive",
        entity_type="opencode_session",
        entity_id=session_id,
        detail={"archived": payload.archived},
    ))
    events.emit(
        channel="system",
        event_type="opencode.session_archived" if payload.archived else "opencode.session_unarchived",
        payload={"session_id": session_id, "archived": payload.archived},
    )
    return {"session_id": session_id, "archived": payload.archived, "changed": True}


@router.get("/sessions/{session_id}/usage", summary="Read OpenCode-reported session usage")
def session_usage(
    session_id: str, auth: AuthDep, adapter=Depends(get_opencode_adapter)
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        session = adapter.get_session(session_id)
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError(
                "Session not found in OpenCode", status_code=404, code="SESSION_NOT_FOUND"
            ) from exc
        raise AppError("OpenCode usage could not be read", status_code=502, code="OPENCODE_ERROR") from exc
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode is unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)
    return _session_usage(session)


@router.get("/usage", summary="Read persisted OpenCode session usage snapshots")
def list_usage_snapshots(
    auth: AuthDep,
    db: DatabaseDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict[str, Any]:
    count = db.fetch_one("SELECT COUNT(*) AS total FROM opencode_usage_snapshots")
    rows = db.fetch_all(
        "SELECT session_id,model_provider,model_id,input_tokens,output_tokens,reasoning_tokens,"
        "cache_read_tokens,cache_write_tokens,reported_cost_usd,usage_available,observed_at "
        "FROM opencode_usage_snapshots ORDER BY observed_at DESC,session_id LIMIT ? OFFSET ?",
        (limit, offset),
    )
    total = int(count["total"]) if count else 0
    items = []
    for row in rows:
        item = dict(row)
        item["usage_available"] = bool(item["usage_available"])
        item["tokens"] = {
            "input": item.pop("input_tokens"),
            "output": item.pop("output_tokens"),
            "reasoning": item.pop("reasoning_tokens"),
            "cache_read": item.pop("cache_read_tokens"),
            "cache_write": item.pop("cache_write_tokens"),
        }
        items.append(item)
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total_count": total,
        "truncated": offset + len(items) < total,
        "totals": _usage_totals(db),
    }


@router.post("/usage/sync", summary="Persist current OpenCode session usage snapshots")
def sync_usage_snapshots(
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        sessions = adapter.list_sessions(limit=limit)
    except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
        raise AppError("OpenCode session usage is unavailable", status_code=503, code="USAGE_SYNC_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)

    observed_at = utc_now_iso()
    valid_sessions = [session for session in sessions if isinstance(session.id, str) and session.id]
    values = [_usage_snapshot_values(session, observed_at) for session in valid_sessions]
    with db.transaction() as conn:
        for item in values:
            _upsert_usage_snapshot(conn, item)
        event = events.append_in_transaction(
            conn,
            channel="system",
            event_type="opencode.usage_synced",
            payload={"sessions_seen": len(valid_sessions), "observed_at": observed_at},
        )
    events.publish(event)
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.usage.sync",
        entity_type="opencode_usage_snapshot",
        entity_id=None,
        detail={"sessions_seen": len(valid_sessions), "observed_at": observed_at},
    ))
    return {
        "synced_sessions": len(valid_sessions),
        "sessions_with_usage": sum(1 for item in values if item[9]),
        "observed_at": observed_at,
        "totals": _usage_totals(db),
    }


@router.get("/sessions/{session_id}/messages", summary="Retrieve session messages")
def session_messages(
    session_id: str,
    auth: AuthDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        messages = adapter.list_messages(session_id, limit=limit)
    except OpenCodeUnavailableError as exc:
        raise AppError(str(exc), status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    except OpenCodeRequestError as exc:
        raise AppError(str(exc), status_code=502, code="OPENCODE_ERROR") from exc
    return {"items": messages, "total": len(messages)}


@router.post("/sessions/{session_id}/history-archive", summary="Capture a bounded local message snapshot")
def capture_session_history(
    session_id: str,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    adapter=Depends(get_opencode_adapter),
) -> dict[str, Any]:
    """Accumulate bounded upstream messages after an explicit owner action.

    Transcript text stays in the local database and API response; audit and event
    records contain only counts and byte lengths. The OpenCode message endpoint
    has no verified cursor contract, so this snapshot is explicitly bounded and
    does not claim to be a complete transcript. Repeated captures merge by
    OpenCode message id, retaining earlier messages that have scrolled out of the
    upstream window and replacing messages that OpenCode has updated.
    """
    adapter = _require_adapter(adapter)
    try:
        session = adapter.get_session(session_id)
        messages = adapter.list_messages(session_id, limit=_SESSION_ARCHIVE_MESSAGE_LIMIT)
    except OpenCodeRequestError as exc:
        if exc.status == 404:
            raise AppError("Session not found in OpenCode", status_code=404, code="SESSION_NOT_FOUND") from exc
        raise AppError("OpenCode session history could not be read", status_code=502, code="SESSION_HISTORY_UNAVAILABLE") from exc
    except OpenCodeUnavailableError as exc:
        raise AppError("OpenCode is unavailable", status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    finally:
        _close_adapter(adapter)

    if not isinstance(messages, list) or any(not isinstance(item, dict) for item in messages):
        raise AppError("OpenCode returned invalid session history", status_code=502, code="SESSION_HISTORY_INVALID")
    try:
        incoming_json = json.dumps(messages, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        incoming_bytes = len(incoming_json.encode("utf-8"))
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise AppError("OpenCode returned invalid session history", status_code=502, code="SESSION_HISTORY_INVALID") from exc
    if incoming_bytes > _SESSION_ARCHIVE_CAPTURE_MAX_BYTES:
        raise AppError("Session history capture exceeds the 2 MiB limit", status_code=413, code="SESSION_ARCHIVE_TOO_LARGE")

    captured_at = utc_now_iso()
    title = session.title[:512] if isinstance(session.title, str) else ""
    with db.transaction() as conn:
        current = conn.execute(
            "SELECT payload_bytes,messages_json FROM opencode_session_archives WHERE session_id=?", (session_id,)
        ).fetchone()
        previous_messages = json.loads(current["messages_json"]) if current else []
        if not isinstance(previous_messages, list) or any(not isinstance(item, dict) for item in previous_messages):
            raise AppError("Stored session snapshot is invalid", status_code=500, code="SESSION_ARCHIVE_INVALID")
        archived_messages = _merge_archived_messages(previous_messages, messages)
        messages_json = json.dumps(archived_messages, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        payload_bytes = len(messages_json.encode("utf-8"))
        if payload_bytes > _SESSION_ARCHIVE_ITEM_MAX_BYTES:
            raise AppError("Accumulated session history exceeds the 8 MiB per-session limit", status_code=413, code="SESSION_ARCHIVE_TOO_LARGE")
        totals = conn.execute(
            "SELECT COUNT(*) AS item_count, COALESCE(SUM(payload_bytes),0) AS total_bytes "
            "FROM opencode_session_archives"
        ).fetchone()
        old_payload_bytes = int(current["payload_bytes"] or 0) if current else 0
        total_bytes = int(totals["total_bytes"] or 0) - old_payload_bytes
        item_count = int(totals["item_count"] or 0)
        if current is None and item_count >= _SESSION_ARCHIVE_MAX_ITEMS:
            raise AppError("Local session history archive is at capacity; delete an old snapshot first", status_code=409, code="SESSION_ARCHIVE_CAPACITY")
        if total_bytes + payload_bytes > _SESSION_ARCHIVE_TOTAL_MAX_BYTES:
            raise AppError("Local session history archive is at its 256 MiB capacity", status_code=409, code="SESSION_ARCHIVE_CAPACITY")
        conn.execute(
            "INSERT INTO opencode_session_archives(session_id,title,messages_json,message_count,payload_bytes,captured_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET title=excluded.title,"
            "messages_json=excluded.messages_json,message_count=excluded.message_count,"
            "payload_bytes=excluded.payload_bytes,captured_at=excluded.captured_at",
            (session_id, title, messages_json, len(archived_messages), payload_bytes, captured_at),
        )
        event = events.append_in_transaction(
            conn,
            channel="system",
            event_type="opencode.session_history_captured",
            payload={"session_id": session_id, "message_count": len(archived_messages), "captured_messages": len(messages), "payload_bytes": payload_bytes},
        )
    events.publish(event)
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.session_history.capture",
        entity_type="opencode_session_archive",
        entity_id=session_id,
        detail={"message_count": len(archived_messages), "captured_messages": len(messages), "payload_bytes": payload_bytes},
    ))
    return {
        "session_id": session_id,
        "title": title,
        "message_count": len(archived_messages),
        "payload_bytes": payload_bytes,
        "captured_at": captured_at,
        "complete": False,
        "items": archived_messages,
    }


@router.get("/history-archives", summary="List local OpenCode history snapshots")
def list_session_history_archives(
    auth: AuthDep,
    db: DatabaseDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> dict[str, Any]:
    count = db.fetch_one("SELECT COUNT(*) AS total FROM opencode_session_archives")
    rows = db.fetch_all(
        "SELECT session_id,title,message_count,payload_bytes,captured_at FROM opencode_session_archives "
        "ORDER BY captured_at DESC,session_id LIMIT ? OFFSET ?", (limit, offset)
    )
    return {"items": [dict(row) for row in rows], "total": int(count["total"] or 0) if count else 0}


@router.get("/history-archives/{session_id}", summary="Read a local OpenCode history snapshot")
def get_session_history_archive(session_id: str, auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    row = db.fetch_one(
        "SELECT session_id,title,messages_json,message_count,payload_bytes,captured_at "
        "FROM opencode_session_archives WHERE session_id=?", (session_id,)
    )
    if row is None:
        raise AppError("Local session history snapshot not found", status_code=404, code="SESSION_ARCHIVE_NOT_FOUND")
    return {
        "session_id": row["session_id"],
        "title": row["title"],
        "message_count": row["message_count"],
        "payload_bytes": row["payload_bytes"],
        "captured_at": row["captured_at"],
        "complete": False,
        "items": json.loads(row["messages_json"]),
    }


@router.delete("/history-archives/{session_id}", summary="Delete a local OpenCode history snapshot")
def delete_session_history_archive(
    session_id: str,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    row = db.fetch_one(
        "SELECT message_count,payload_bytes FROM opencode_session_archives WHERE session_id=?", (session_id,)
    )
    if row is None:
        raise AppError("Local session history snapshot not found", status_code=404, code="SESSION_ARCHIVE_NOT_FOUND")
    db.execute("DELETE FROM opencode_session_archives WHERE session_id=?", (session_id,))
    detail = {"message_count": int(row["message_count"]), "payload_bytes": int(row["payload_bytes"])}
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="opencode.session_history.delete",
        entity_type="opencode_session_archive",
        entity_id=session_id,
        detail=detail,
    ))
    events.emit(
        channel="system",
        event_type="opencode.session_history_deleted",
        payload={"session_id": session_id, **detail},
    )
    return {"session_id": session_id, "deleted": True}


@router.get("/sessions/{session_id}/diff", summary="Session file changes")
def session_diff(
    session_id: str, auth: AuthDep, adapter=Depends(get_opencode_adapter)
) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        diff = adapter.session_diff(session_id)
    except OpenCodeUnavailableError as exc:
        raise AppError(str(exc), status_code=503, code="OPENCODE_UNAVAILABLE") from exc
    except OpenCodeRequestError as exc:
        raise AppError(str(exc), status_code=502, code="OPENCODE_ERROR") from exc
    return {"items": diff, "total": len(diff)}


@router.get("/active", summary="Sessions currently running")
def active(auth: AuthDep, adapter=Depends(get_opencode_adapter)) -> dict[str, Any]:
    adapter = _require_adapter(adapter)
    try:
        return {"sessions": adapter.active_sessions()}
    except OpenCodeUnavailableError as exc:
        raise AppError(str(exc), status_code=503, code="OPENCODE_UNAVAILABLE") from exc
