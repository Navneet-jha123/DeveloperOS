"""Event log and fan-out.

Every interesting state change writes a row to ``events`` with an
auto-incrementing ``seq``. That gives:

* **Replay** — a client that reconnects asks for ``since=<last seq>`` and gets
  exactly what it missed. This is what makes a dropped WebSocket survivable on
  a bad Wi-Fi link.
* **Ordering** — a single monotonic sequence across all executions and channels.
* **Small payloads** — status deltas are a few hundred bytes, so a phone on a
  weak connection can poll cheaply.

The in-process subscriber registry is only for latency; correctness never
depends on it, because a missed in-process event is recovered from the table.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable

from app.core.utils import new_id, utc_now_iso
from app.database.connection import Database

logger = logging.getLogger(__name__)


def _notification_for_event(
    event_type: str, payload: dict[str, Any], execution_id: str | None, task_id: str | None
) -> tuple[str, str, str, str, str, str | None] | None:
    """Return safe, static inbox copy for actionable/high-signal events.

    Notification text never interpolates event payloads, prompts, logs or
    exception messages. Raw events remain available through the authenticated
    activity API when a user needs more detail.
    """
    if event_type == "approval.requested":
        return ("approval", "warn", "Approval waiting", "A protected action is waiting for your decision.", "approval", _text(payload.get("approval_id")))
    if event_type == "agent.workflow.approval_requested":
        return ("approval", "warn", "Workflow approval needed", "An agent workflow is paused until you review its next step.", "workflow", _text(payload.get("workflow_id")))
    if event_type == "agent.workflow.paused":
        return ("execution", "warn", "Workflow needs review", "An agent workflow stopped and requires an explicit review before retry.", "workflow", _text(payload.get("workflow_id")))
    if event_type == "creator.publish_review_requested":
        return ("approval", "warn", "Publish review needed", "A content item is waiting for approval.", "content", _text(payload.get("content_id")))
    if event_type == "execution.completed":
        return ("execution", "ok", "Execution completed", "An OpenCode execution finished successfully.", "execution", execution_id)
    if event_type == "execution.failed":
        return ("execution", "danger", "Execution failed", "An OpenCode execution failed and needs review.", "execution", execution_id)
    if event_type == "execution.interrupted":
        return ("execution", "warn", "Execution interrupted", "An OpenCode execution stopped before completion.", "execution", execution_id)
    if event_type == "task.failed":
        return ("task", "danger", "Task failed", "A task failed and needs review.", "task", task_id)
    if event_type == "task.interrupted":
        return ("task", "warn", "Task interrupted", "A task was interrupted and needs review.", "task", task_id)
    if event_type == "quality.finished" and str(payload.get("status", "")).upper() != "PASSED":
        return ("quality", "danger", "Quality checks failed", "A local quality run did not pass.", "quality", _text(payload.get("run_id")))
    if event_type == "release.finished" and str(payload.get("status", "")).upper() in {
        "FAILED", "TIMED_OUT", "UNAVAILABLE"
    }:
        return ("release", "danger", "Release build needs review", "A local release build did not complete successfully.", "release", _text(payload.get("release_id")))
    if event_type == "system.resource_threshold.exceeded":
        return ("system", "danger", "Resource threshold exceeded", "A configured local resource limit has been reached.", "resource_threshold", _text(payload.get("metric")))
    if event_type == "system.resource_threshold.recovered":
        return ("system", "ok", "Resource usage recovered", "A configured local resource reading returned below its recovery level.", "resource_threshold", _text(payload.get("metric")))
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


@dataclass(slots=True)
class Event:
    seq: int
    channel: str
    event_type: str
    execution_id: str | None
    task_id: str | None
    device_id: str | None
    payload: dict[str, Any]
    created_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "Event":
        from app.core.utils import loads

        return cls(
            seq=int(row["seq"]),
            channel=row["channel"],
            event_type=row["event_type"],
            execution_id=row["execution_id"],
            task_id=row["task_id"],
            device_id=row["device_id"],
            payload=loads(row["payload"], {}),
            created_at=row["created_at"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "channel": self.channel,
            "type": self.event_type,
            "execution_id": self.execution_id,
            "task_id": self.task_id,
            "device_id": self.device_id,
            "payload": self.payload,
            "created_at": self.created_at,
        }


class EventBroker:
    """In-process pub/sub for connected WebSocket clients.

    Each subscriber gets its own bounded queue. A slow client is dropped from
    the live stream rather than being allowed to consume unbounded memory; it
    recovers by replaying from the database on reconnect.
    """

    def __init__(self, *, queue_size: int = 200) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._queue_size = queue_size
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, payload: dict[str, Any]) -> None:
        """Schedule delivery to every subscriber. Safe from sync code."""
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                current = asyncio.get_running_loop()
            except RuntimeError:
                current = None
            if current is loop:
                self._publish_in_loop(payload)
            else:
                try:
                    loop.call_soon_threadsafe(self._publish_in_loop, payload)
                except RuntimeError:  # loop closed between is_running and scheduling
                    self._publish_in_loop(payload)
            return
        self._publish_in_loop(payload)

    def _publish_in_loop(self, payload: dict[str, Any]) -> None:
        """Touch asyncio queues and subscriber state only on the bound loop."""
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # Drop the slow consumer; it will replay from the database.
                self._subscribers.discard(queue)
                logger.warning("Dropped a slow event subscriber; it must replay from the log")

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


class EventService:
    def __init__(self, db: Database, broker: EventBroker | None = None) -> None:
        self._db = db
        self.broker = broker or EventBroker()

    def emit(
        self,
        *,
        channel: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        execution_id: str | None = None,
        task_id: str | None = None,
        device_id: str | None = None,
    ) -> int:
        """Append an event and push it to live subscribers. Returns the seq."""
        with self._db.transaction() as conn:
            event = self.append_in_transaction(
                conn,
                channel=channel,
                event_type=event_type,
                payload=payload,
                execution_id=execution_id,
                task_id=task_id,
                device_id=device_id,
            )
        self.publish(event)
        return int(event["seq"])

    def append_in_transaction(
        self,
        conn: sqlite3.Connection,
        *,
        channel: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        execution_id: str | None = None,
        task_id: str | None = None,
        device_id: str | None = None,
        notification_override: tuple[str, str, str, str, str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Append an event and inbox row inside a caller-owned transaction.

        The returned transport payload must be published only after the caller
        commits, so a live event can never describe rolled-back state.
        """
        event_payload = payload or {}
        created_at = utc_now_iso()
        cursor = conn.execute(
            "INSERT INTO events (channel,event_type,execution_id,task_id,device_id,payload,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                channel,
                event_type,
                execution_id,
                task_id,
                device_id,
                json.dumps(event_payload, ensure_ascii=False, separators=(",", ":")),
                created_at,
            ),
        )
        seq = int(cursor.lastrowid)
        notice = notification_override
        if notice is None:
            notice = _notification_for_event(event_type, event_payload, execution_id, task_id)
        if notice is not None:
            category, tone, title, body, source_type, source_id = notice
            conn.execute(
                "INSERT INTO notifications "
                "(id,event_seq,category,tone,title,body,source_type,source_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (new_id("ntf"), seq, category, tone, title, body, source_type, source_id, created_at),
            )
        return {
            "seq": seq,
            "channel": channel,
            "type": event_type,
            "execution_id": execution_id,
            "task_id": task_id,
            "device_id": device_id,
            "payload": event_payload,
            "created_at": created_at,
        }

    def publish(self, event: dict[str, Any]) -> None:
        """Publish a committed event without changing the live frame contract."""
        self.broker.publish({key: event[key] for key in (
            "seq", "channel", "type", "execution_id", "task_id", "device_id", "payload"
        )})

    def replay(
        self, *, since: int = 0, channel: str | None = None, limit: int = 500
    ) -> list[Event]:
        """Return events with ``seq > since`` in order."""
        if channel:
            rows = self._db.fetch_all(
                "SELECT * FROM events WHERE seq > ? AND channel = ? ORDER BY seq ASC LIMIT ?",
                (since, channel, limit),
            )
        else:
            rows = self._db.fetch_all(
                "SELECT * FROM events WHERE seq > ? ORDER BY seq ASC LIMIT ?",
                (since, limit),
            )
        return [Event.from_row(row) for row in rows]

    def latest_seq(self) -> int:
        row = self._db.fetch_one("SELECT COALESCE(MAX(seq), 0) AS s FROM events")
        return int(row["s"]) if row else 0

    def for_execution(self, execution_id: str, *, limit: int = 500) -> list[Event]:
        rows = self._db.fetch_all(
            "SELECT * FROM events WHERE execution_id = ? ORDER BY seq ASC LIMIT ?",
            (execution_id, limit),
        )
        return [Event.from_row(row) for row in rows]
