"""Execution engine: the bridge between a Developer OS task and an OpenCode run.

One execution row owns one prompt submission. The flow is deliberately
sequenced so that every failure mode is recoverable and nothing runs twice:

1. **Reserve** — insert ``executions`` with a unique ``idempotency_key`` inside
   a transaction. A duplicate key raises here, before any side effect.
2. **Task** — create the Developer OS task in ``DISPATCHED`` and append its
   event, in the same transaction as the reservation.
3. **Authorise** — verify the approval fingerprint (done by the caller) and
   consume the approval. A consumed approval cannot be consumed again.
4. **Dispatch** — ask OpenCode to create/return the session and accept the
   prompt. Both calls carry client-chosen ids, so a network retry is harmless.
5. **Track** — status transitions and output events are appended as they arrive.

If the process dies between 3 and 4, the task is ``DISPATCHED`` with no session:
startup reconciliation moves it to ``INTERRUPTED`` and it is never retried
automatically.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.core.enums import TaskEventType, TaskPriority, TaskStatus
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database
from app.models.entities import AuditEntry
from app.opencode.adapter import (
    OpenCodeAdapter,
    OpenCodeRequestError,
    OpenCodeUnavailableError,
)
from app.security.paths import resolve_within
from app.services.audit import AuditService
from app.services.events import EventService
from app.task_engine.state_machine import validate_transition

logger = logging.getLogger(__name__)

MAX_PROMPT_CHARS = 32_000


class DuplicateExecutionError(ConflictError):
    code = "DUPLICATE_EXECUTION"


class ExecutionFailedError(AppError):
    status_code = 502
    code = "OPENCODE_FAILED"


class ExecutionCapacityError(ConflictError):
    """The configured local execution concurrency is already occupied."""

    code = "AGENT_AT_CAPACITY"


@dataclass(slots=True)
class Execution:
    id: str
    task_id: str
    project_id: str
    opencode_session_id: str | None
    opencode_message_id: str | None
    workspace_path: str
    agent: str | None
    model_task_type: str | None
    model_id: str | None
    model_provider: str | None
    prompt_text: str
    prompt_sha256: str
    idempotency_key: str
    status: str
    exit_reason: str | None
    output_text: str
    output_tokens: int
    changes_summary: dict[str, Any]
    created_at: str
    updated_at: str
    dispatched_at: str | None
    started_at: str | None
    finished_at: str | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Execution":
        from app.core.utils import loads

        return cls(
            id=row["id"],
            task_id=row["task_id"],
            project_id=row["project_id"],
            opencode_session_id=row["opencode_session_id"],
            opencode_message_id=row["opencode_message_id"],
            workspace_path=row["workspace_path"],
            agent=row["agent"],
            model_task_type=row["model_task_type"],
            model_id=row["model_id"],
            model_provider=row["model_provider"],
            prompt_text=row["prompt_text"],
            prompt_sha256=row["prompt_sha256"],
            idempotency_key=row["idempotency_key"],
            status=row["status"],
            exit_reason=row["exit_reason"],
            output_text=row["output_text"],
            output_tokens=int(row["output_tokens"]),
            changes_summary=loads(row["changes_summary"], {}),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            dispatched_at=row["dispatched_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )


@dataclass(slots=True)
class SubmitRequest:
    project_id: str
    workspace_path: str
    prompt: str
    idempotency_key: str
    title: str = ""
    session_id: str | None = None
    agent: str | None = None
    model_task_type: str | None = None
    model_id: str | None = None
    model_provider: str | None = None


class ExecutionEngine:
    def __init__(
        self,
        db: Database,
        audit: AuditService,
        events: EventService,
        *,
        workspace_roots: list[str] | None = None,
    ) -> None:
        self._db = db
        self._audit = audit
        self._events = events
        self._roots = workspace_roots or []

    # ------------------------------------------------------------------ read
    def get(self, execution_id: str) -> Execution:
        row = self._db.fetch_one("SELECT * FROM executions WHERE id = ?", (execution_id,))
        if row is None:
            raise NotFoundError(
                f"Execution {execution_id} not found", code="EXECUTION_NOT_FOUND"
            )
        return Execution.from_row(row)

    def find_by_idempotency(self, key: str) -> Execution | None:
        row = self._db.fetch_one(
            "SELECT * FROM executions WHERE idempotency_key = ?", (key,)
        )
        return Execution.from_row(row) if row else None

    def ensure_capacity(self) -> None:
        """Fail early when the configured number of execution slots is full."""
        with self._db.connection() as conn:
            self._check_capacity(conn)

    @staticmethod
    def _check_capacity(conn: sqlite3.Connection) -> None:
        setting = conn.execute(
            "SELECT value FROM settings WHERE key='agent.max_concurrency'"
        ).fetchone()
        try:
            capacity = max(1, int(setting["value"])) if setting else 1
        except (TypeError, ValueError):
            capacity = 1
        running = conn.execute(
            "SELECT COUNT(*) AS n FROM executions WHERE status IN ('PENDING','DISPATCHED','RUNNING')"
        ).fetchone()
        count = int(running["n"]) if running else 0
        if count >= capacity:
            raise ExecutionCapacityError(
                "The local execution limit is full; work remains queued.",
                details={"running": count, "max_concurrency": capacity},
            )

    def list(
        self, *, project_id: str | None = None, status: str | None = None,
        limit: int = 50, offset: int = 0
    ) -> tuple[list[Execution], int]:
        clauses: list[str] = []
        params: list[object] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        total_row = self._db.fetch_one(f"SELECT COUNT(*) AS n FROM executions {where}", tuple(params))
        rows = self._db.fetch_all(
            f"SELECT * FROM executions {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple([*params, limit, offset]),
        )
        return [Execution.from_row(r) for r in rows], int(total_row["n"]) if total_row else 0

    def list_in_flight(self, *, limit: int = 16) -> list[Execution]:
        """Return bounded work that still needs OpenCode status reconciliation."""
        rows = self._db.fetch_all(
            "SELECT * FROM executions WHERE status IN ('PENDING','DISPATCHED','RUNNING') "
            "AND opencode_session_id IS NOT NULL ORDER BY updated_at ASC LIMIT ?",
            (limit,),
        )
        return [Execution.from_row(row) for row in rows]

    # ----------------------------------------------------------------- submit
    def submit(
        self,
        request: SubmitRequest,
        adapter: OpenCodeAdapter,
        *,
        actor: str = "user",
        device_id: str | None = None,
    ) -> Execution:
        self._validate_request(request)

        # 1. Idempotency: an identical key returns the original execution and
        #    never dispatches again.
        existing = self.find_by_idempotency(request.idempotency_key)
        if existing is not None:
            logger.info(
                "Idempotent replay for key %s -> execution %s",
                request.idempotency_key,
                existing.id,
            )
            self._audit.record(
                AuditEntry(
                    actor=actor,
                    action="execution.replay",
                    entity_type="execution",
                    entity_id=existing.id,
                    detail={"idempotency_key": request.idempotency_key},
                )
            )
            return existing

        workspace = resolve_within(request.workspace_path, self._roots)
        prompt_sha = hashlib.sha256(request.prompt.encode("utf-8")).hexdigest()
        now = utc_now_iso()

        execution_id = new_id("exc")
        task_id = new_id("tsk")
        session_id = request.session_id or new_id("ses")
        message_id = new_id("msg")

        # 2. Reserve execution + task atomically. The UNIQUE constraint on
        #    idempotency_key is the real guard: a concurrent duplicate loses
        #    here rather than both proceeding.
        try:
            with self._db.transaction() as conn:
                # BEGIN IMMEDIATE serializes this check with every other
                # reservation, so concurrent execution paths cannot overbook.
                self._check_capacity(conn)
                conn.execute(
                    "INSERT INTO tasks (id, project_id, module_key, title, description, priority, "
                    "status, assigned_agent, attempts, error_code, error_message, result, metadata, "
                    "created_at, updated_at, started_at, finished_at, cancelled_at) "
                    "VALUES (?, ?, 'remote_opencode_controller', ?, ?, ?, ?, ?, 0, NULL, NULL, "
                    "'{}', ?, ?, ?, ?, NULL, NULL)",
                    (
                        task_id,
                        request.project_id,
                        request.title or _title_from_prompt(request.prompt),
                        request.prompt[:8000],
                        TaskPriority.HIGH.value,
                        TaskStatus.DISPATCHED.value,
                        request.agent,
                        json.dumps(
                            {
                                "execution_id": execution_id,
                                "workspace": str(workspace),
                                **({"model_task_type": request.model_task_type} if request.model_task_type else {}),
                            },
                            separators=(",", ":"),
                        ),
                        now,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "INSERT INTO task_events (task_id, event_type, from_status, to_status, actor, "
                    "message, payload, created_at) VALUES (?, ?, NULL, ?, ?, ?, ?, ?)",
                    (
                        task_id,
                        TaskEventType.CREATED.value,
                        TaskStatus.DISPATCHED.value,
                        actor,
                        "Execution submitted",
                        json.dumps({"execution_id": execution_id}, separators=(",", ":")),
                        now,
                    ),
                )
                conn.execute(
                    "INSERT INTO executions (id, task_id, project_id, opencode_session_id, "
                    "opencode_message_id, workspace_path, agent, model_task_type, model_id, model_provider, "
                    "prompt_text, prompt_sha256, idempotency_key, status, exit_reason, output_text, "
                    "output_tokens, changes_summary, created_at, updated_at, dispatched_at, "
                    "started_at, finished_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, '', 0, '{}', "
                    "?, ?, NULL, NULL, NULL)",
                    (
                        execution_id,
                        task_id,
                        request.project_id,
                        session_id,
                        message_id,
                        str(workspace),
                        request.agent,
                        request.model_task_type,
                        request.model_id,
                        request.model_provider,
                        request.prompt,
                        prompt_sha,
                        request.idempotency_key,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE projects SET updated_at = ? WHERE id = ?", (now, request.project_id)
                )
        except sqlite3.IntegrityError as exc:
            if "idempotency_key" in str(exc) or "UNIQUE" in str(exc).upper():
                raise DuplicateExecutionError(
                    "An execution with this idempotency key already exists",
                    details={"idempotency_key": request.idempotency_key},
                ) from exc
            raise

        self._events.emit(
            channel="execution",
            event_type="execution.created",
            execution_id=execution_id,
            task_id=task_id,
            device_id=device_id,
            payload={"prompt_sha256": prompt_sha, "workspace": str(workspace)},
        )
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="execution.submit",
                entity_type="execution",
                entity_id=execution_id,
                detail={
                    "task_id": task_id,
                    "project_id": request.project_id,
                    "workspace": str(workspace),
                    "idempotency_key": request.idempotency_key,
                },
            )
        )

        # 3. Dispatch to OpenCode. Failure here is recorded, not retried.
        try:
            adapter.create_session(
                session_id=session_id,
                title=request.title or _title_from_prompt(request.prompt),
                directory=str(workspace),
            )
            if request.model_provider and request.model_id:
                adapter.switch_session_model(
                    session_id,
                    provider_id=request.model_provider,
                    model_id=request.model_id,
                )
            if request.agent:
                adapter.switch_session_agent(session_id, agent_id=request.agent)
            adapter.submit_prompt(session_id, message_id=message_id, text=request.prompt)
        except OpenCodeUnavailableError as exc:
            self._fail(execution_id, task_id, "OPENCODE_UNAVAILABLE", str(exc))
            raise ExecutionFailedError(str(exc)) from exc
        except OpenCodeRequestError as exc:
            self._fail(execution_id, task_id, "OPENCODE_REJECTED", str(exc))
            raise ExecutionFailedError(
                f"OpenCode rejected the prompt: {exc}", details={"status": exc.status}
            ) from exc

        # 4. Mark running and let the task engine own the lifecycle. OpenCode has
        #    accepted the prompt, so the execution is genuinely in progress;
        #    ``DISPATCHED`` only describes the instant before acceptance.
        now = utc_now_iso()
        self._db.execute(
            "UPDATE executions SET status = 'RUNNING', dispatched_at = ?, started_at = ?, "
            "updated_at = ? WHERE id = ?",
            (now, now, now, execution_id),
        )
        self._transition_task(
            task_id, TaskStatus.RUNNING, actor="system", message="OpenCode accepted the prompt"
        )
        self._events.emit(
            channel="execution",
            event_type="execution.dispatched",
            execution_id=execution_id,
            task_id=task_id,
            payload={"session_id": session_id, "message_id": message_id, "status": "RUNNING"},
        )
        logger.info("Execution %s dispatched to session %s", execution_id, session_id)
        return self.get(execution_id)

    # ----------------------------------------------------------------- cancel
    def cancel(self, execution_id: str, adapter: OpenCodeAdapter, *, actor: str = "user") -> Execution:
        execution = self.get(execution_id)
        if execution.status in ("COMPLETED", "FAILED", "CANCELLED"):
            raise ConflictError(
                f"Execution is already {execution.status.lower()}", code="EXECUTION_FINAL"
            )

        interrupted_ok = True
        if execution.opencode_session_id:
            try:
                adapter.interrupt(execution.opencode_session_id)
            except (OpenCodeUnavailableError, OpenCodeRequestError) as exc:
                # The session may already be idle; that is not a failure to cancel.
                logger.warning("Interrupt failed for %s: %s", execution.opencode_session_id, exc)
                interrupted_ok = False

        now = utc_now_iso()
        self._db.execute(
            "UPDATE executions SET status = 'CANCELLED', exit_reason = 'user_cancelled', "
            "finished_at = ?, updated_at = ? WHERE id = ?",
            (now, now, execution_id),
        )
        self._transition_task(
            execution.task_id, TaskStatus.CANCELLED, actor=actor, message="Execution cancelled by user"
        )
        self._events.emit(
            channel="execution",
            event_type="execution.cancelled",
            execution_id=execution_id,
            task_id=execution.task_id,
            payload={"opencode_interrupt": interrupted_ok},
        )
        self._audit.record(
            AuditEntry(
                actor=actor,
                action="execution.cancel",
                entity_type="execution",
                entity_id=execution_id,
                detail={"opencode_interrupt": interrupted_ok},
            )
        )
        return self.get(execution_id)

    def sync_from_opencode(self, execution_id: str, adapter: OpenCodeAdapter) -> Execution:
        """Refresh one in-flight execution from OpenCode's authoritative session.

        The authenticated UI route and the backend monitor may both call this.
        It replaces the persisted assistant transcript with the current
        OpenCode snapshot, then applies a terminal result only when the session
        itself reports one and is no longer active.
        """
        execution = self.get(execution_id)
        if execution.status not in ("PENDING", "DISPATCHED", "RUNNING"):
            return execution
        if not execution.opencode_session_id:
            return execution

        session = adapter.get_session(execution.opencode_session_id)
        messages = adapter.list_messages(execution.opencode_session_id, limit=200)
        output = _assistant_text(messages)[:100_000]
        if output != execution.output_text:
            now = utc_now_iso()
            with self._db.transaction() as conn:
                cursor = conn.execute(
                    "UPDATE executions SET output_text=?,updated_at=? "
                    "WHERE id=? AND status IN ('PENDING','DISPATCHED','RUNNING')",
                    (output, now, execution_id),
                )
                changed = cursor.rowcount == 1
                if changed:
                    event = self._events.append_in_transaction(
                        conn,
                        channel="execution",
                        event_type="execution.output_updated",
                        execution_id=execution_id,
                        task_id=execution.task_id,
                        payload={"output_chars": len(output)},
                    )
                else:
                    event = None
            if event is not None:
                self._events.publish(event)

        active = adapter.active_sessions()
        if _session_is_active(active, execution.opencode_session_id):
            return self.get(execution_id)

        outcome = _session_outcome(session.outcome)
        if outcome in {"success", "succeeded", "completed"}:
            return self.apply_completion(execution_id, output_text=output, outcome="succeeded")
        if outcome in {"failure", "failed", "error"}:
            return self.apply_completion(execution_id, output_text=output, outcome="failed")
        if outcome in {"interrupted", "cancelled", "canceled"}:
            self.mark_interrupted(execution_id, f"opencode_{outcome}")
        return self.get(execution_id)

    # ------------------------------------------------------- status ingestion
    def apply_completion(
        self,
        execution_id: str,
        *,
        output_text: str = "",
        outcome: str = "succeeded",
        changes: list[dict[str, Any]] | None = None,
    ) -> Execution:
        """Record the terminal state reported by the agent/event stream."""
        execution = self.get(execution_id)
        if execution.status in ("COMPLETED", "FAILED", "CANCELLED"):
            return execution

        now = utc_now_iso()
        success = outcome == "succeeded"
        new_status = "COMPLETED" if success else "FAILED"
        changed = False
        with self._db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE executions SET status = ?, output_text = ?, changes_summary = ?, "
                "finished_at = ?, updated_at = ?, exit_reason = ? "
                "WHERE id = ? AND status IN ('PENDING','DISPATCHED','RUNNING')",
                (
                    new_status,
                    output_text[:100_000],
                    json.dumps(changes or [], separators=(",", ":")),
                    now,
                    now,
                    outcome,
                    execution_id,
                ),
            )
            changed = cursor.rowcount == 1
        if not changed:
            return self.get(execution_id)
        target = TaskStatus.COMPLETED if success else TaskStatus.FAILED
        self._transition_task(
            execution.task_id,
            target,
            actor="agent",
            message=f"OpenCode finished with outcome '{outcome}'",
            error_code=None if success else "OPENCODE_FAILED",
            error_message=None if success else f"OpenCode reported '{outcome}'",
        )
        self._events.emit(
            channel="execution",
            event_type="execution.completed" if success else "execution.failed",
            execution_id=execution_id,
            task_id=execution.task_id,
            payload={"outcome": outcome, "output_chars": len(output_text)},
        )
        self._audit.record(
            AuditEntry(
                actor="agent",
                action="execution.complete",
                entity_type="execution",
                entity_id=execution_id,
                outcome="SUCCESS" if success else "FAILURE",
                detail={"outcome": outcome},
            )
        )
        return self.get(execution_id)

    def mark_interrupted(self, execution_id: str, reason: str = "process_interrupted") -> None:
        execution = self.get(execution_id)
        if execution.status in ("COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"):
            return
        now = utc_now_iso()
        with self._db.transaction() as conn:
            changed = conn.execute(
                "UPDATE executions SET status = 'INTERRUPTED', exit_reason = ?, finished_at = ?, "
                "updated_at = ? WHERE id = ? AND status IN ('PENDING','DISPATCHED','RUNNING')",
                (reason, now, now, execution_id),
            ).rowcount == 1
        if not changed:
            return
        self._transition_task(
            execution.task_id,
            TaskStatus.INTERRUPTED,
            actor="agent",
            message=f"OpenCode execution interrupted ({reason})",
        )
        self._events.emit(
            channel="execution",
            event_type="execution.interrupted",
            execution_id=execution_id,
            task_id=execution.task_id,
            payload={"reason": reason},
        )

    def reconcile_on_startup(self) -> list[str]:
        """Find executions left mid-flight and mark them interrupted.

        Never resumes them: a partially applied run may have written files, and
        replaying it could duplicate those writes.
        """
        rows = self._db.fetch_all(
            "SELECT id FROM executions WHERE status IN ('PENDING', 'DISPATCHED', 'RUNNING')"
        )
        ids = [str(row["id"]) for row in rows]
        for execution_id in ids:
            self.mark_interrupted(execution_id, "backend_restarted")
        if ids:
            logger.warning("Startup: marked %s execution(s) INTERRUPTED", len(ids))
            self._audit.record(
                AuditEntry(
                    actor="system",
                    action="execution.reconcile",
                    entity_type="execution",
                    entity_id=None,
                    detail={"execution_ids": ids},
                    source="startup",
                )
            )
        return ids

    # ----------------------------------------------------------------- helpers
    def _validate_request(self, request: SubmitRequest) -> None:
        if not request.idempotency_key or len(request.idempotency_key) < 8:
            raise AppError(
                "An Idempotency-Key of at least 8 characters is required",
                status_code=400,
                code="IDEMPOTENCY_KEY_REQUIRED",
            )
        if len(request.idempotency_key) > 200:
            raise AppError("Idempotency-Key is too long", status_code=400, code="IDEMPOTENCY_KEY_INVALID")
        if not request.prompt or not request.prompt.strip():
            raise AppError("Prompt must not be empty", status_code=400, code="PROMPT_EMPTY")
        if len(request.prompt) > MAX_PROMPT_CHARS:
            raise AppError(
                f"Prompt exceeds {MAX_PROMPT_CHARS} characters",
                status_code=413,
                code="PROMPT_TOO_LARGE",
            )
        row = self._db.fetch_one("SELECT status FROM projects WHERE id = ?", (request.project_id,))
        if row is None:
            raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
        if row["status"] != "ACTIVE":
            raise ConflictError("Project is archived", code="PROJECT_ARCHIVED")

    def _transition_task(
        self,
        task_id: str,
        target: TaskStatus,
        *,
        actor: str,
        message: str,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        row = self._db.fetch_one("SELECT status FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return
        current = TaskStatus(row["status"])
        try:
            validate_transition(current, target)
        except Exception:
            # The task may already be terminal (e.g. user cancelled first).
            logger.debug("Skipping task transition %s -> %s", current.value, target.value)
            return

        now = utc_now_iso()
        assignments = ["status = ?", "updated_at = ?"]
        params: list[Any] = [target.value, now]
        if target is TaskStatus.RUNNING:
            assignments.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
            assignments.append("attempts = attempts + 1")
        if target in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            assignments.append("finished_at = ?")
            params.append(now)
        if error_code:
            assignments.append("error_code = ?")
            params.append(error_code)
        if error_message:
            assignments.append("error_message = ?")
            params.append(error_message)
        params.append(task_id)

        with self._db.transaction() as conn:
            conn.execute(f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?", tuple(params))
            conn.execute(
                "INSERT INTO task_events (task_id, event_type, from_status, to_status, actor, "
                "message, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, '{}', ?)",
                (
                    task_id,
                    TaskEventType.STATUS_CHANGED.value,
                    current.value,
                    target.value,
                    actor,
                    message,
                    now,
                ),
            )

    def _fail(self, execution_id: str, task_id: str, code: str, message: str) -> None:
        now = utc_now_iso()
        self._db.execute(
            "UPDATE executions SET status = 'FAILED', exit_reason = ?, finished_at = ?, "
            "updated_at = ? WHERE id = ?",
            (code, now, now, execution_id),
        )
        self._transition_task(
            task_id, TaskStatus.FAILED, actor="system", message=message,
            error_code=code, error_message=message[:4000],
        )
        self._events.emit(
            channel="execution",
            event_type="execution.failed",
            execution_id=execution_id,
            task_id=task_id,
            payload={"code": code, "message": message},
        )


def _assistant_text(messages: list[dict[str, Any]]) -> str:
    """Extract only user-visible assistant text, excluding prompts and tools."""
    chunks: list[str] = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        parts = message.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                chunks.append(part["text"])
    return "\n".join(chunk for chunk in chunks if chunk)


def _session_is_active(active: Any, session_id: str) -> bool:
    sessions = active.get("sessions", active) if isinstance(active, dict) else active
    if isinstance(sessions, dict):
        return session_id in sessions
    if isinstance(sessions, list):
        return any(
            isinstance(item, dict)
            and (item.get("id") == session_id or item.get("sessionID") == session_id)
            for item in sessions
        )
    return False


def _session_outcome(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get("status") or value.get("outcome")
    return value.strip().lower() if isinstance(value, str) and value.strip() else None


def _title_from_prompt(prompt: str) -> str:
    first_line = prompt.strip().splitlines()[0] if prompt.strip() else "OpenCode task"
    return (first_line[:80] + "…") if len(first_line) > 80 else first_line
