"""FastAPI application factory.

Layering
--------
``create_app`` wires settings, logging, the database, migrations, the startup
reconciliation pass and the routers. Nothing here performs work at import time,
which keeps the app importable from tests and from a WSGI/ASGI server alike.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_exception_handlers
from app.api.router import api_router
from app.api.routes.agent_workflows import reconcile_stranded_workflows
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.connection import Database
from app.database.migrations import LATEST_VERSION, apply_migrations, current_version
from app.services.audit import AuditService
from app.services.auth import AuthService
from app.services.backup import BackupService, LocalFolderTarget
from app.services.events import EventService
from app.services.execution import ExecutionEngine
from app.services.reminders import ReminderService
from app.services.resources import record_resource_sample
from app.opencode.adapter import OpenCodeRequestError, OpenCodeUnavailableError, build_adapter
from app.services.users import bootstrap_owner
from app.task_engine.engine import TaskEngine

logger = logging.getLogger(__name__)

_LOCAL_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "tauri://localhost",
]

_REMINDER_POLL_SECONDS = 15
_EXECUTION_MONITOR_POLL_SECONDS = 5
_RESOURCE_MONITOR_POLL_SECONDS = 15 * 60


async def _run_reminder_scheduler(service: ReminderService) -> None:
    """Deliver durable one-shot reminders without blocking ASGI requests."""
    while True:
        try:
            delivered = await asyncio.to_thread(service.deliver_due)
            if delivered:
                logger.info("Delivered %s due reminder(s)", delivered)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Reminder delivery pass failed; due reminders will be retried")
        await asyncio.sleep(_REMINDER_POLL_SECONDS)


async def _run_resource_monitor(
    db: Database,
    settings: Settings,
    audit: AuditService,
    events: EventService,
    *,
    poll_seconds: float = _RESOURCE_MONITOR_POLL_SECONDS,
) -> None:
    """Persist low-frequency local resource history while the backend runs."""
    while True:
        # Delay the first full directory-size scan until after startup, then
        # keep the cadence low to avoid competing with interactive work.
        await asyncio.sleep(poll_seconds)
        try:
            sample = await asyncio.to_thread(
                record_resource_sample, db, settings, audit, events, actor="system"
            )
            logger.debug("Recorded scheduled resource sample %s", sample["id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Scheduled resource sample failed; it will be retried")


def _sync_active_executions_once(engine: ExecutionEngine, service_file: str | None) -> int:
    """Refresh every bounded in-flight execution from OpenCode once.

    This uses the same idempotent session snapshot reconciliation as the
    authenticated manual sync route. It never resubmits prompts.
    """
    executions = engine.list_in_flight(limit=16)
    if not executions:
        return 0
    try:
        adapter = build_adapter(service_file, timeout=5.0)
    except OpenCodeUnavailableError:
        return 0

    refreshed = 0
    try:
        for execution in executions:
            try:
                engine.sync_from_opencode(execution.id, adapter)
                refreshed += 1
            except OpenCodeRequestError as exc:
                if exc.status == 404:
                    engine.mark_interrupted(execution.id, "opencode_session_missing")
                else:
                    logger.debug(
                        "OpenCode monitor could not refresh execution %s (status %s)",
                        execution.id,
                        exc.status,
                    )
            except OpenCodeUnavailableError:
                logger.debug("OpenCode became unavailable during execution reconciliation")
                break
            except Exception:
                logger.exception("Execution monitor failed for execution %s", execution.id)
    finally:
        adapter.close()
    return refreshed


def _opencode_event_session_id(event: Any) -> str | None:
    """Read only a bounded session identifier from known OpenCode event shapes."""
    if not isinstance(event, dict):
        return None
    payload = event.get("payload")
    roots = [event, payload] if isinstance(payload, dict) else [event]
    for root in roots:
        properties = root.get("properties") if isinstance(root, dict) else None
        containers = [root]
        if isinstance(properties, dict):
            containers.append(properties)
            containers.extend(
                value
                for key in ("info", "message", "part", "session")
                if isinstance((value := properties.get(key)), dict)
            )
        for container in containers:
            if not isinstance(container, dict):
                continue
            for key in ("sessionID", "sessionId", "session_id"):
                value = container.get(key)
                if isinstance(value, str) and 0 < len(value) <= 120:
                    return value
    return None


def _sync_opencode_event(
    engine: ExecutionEngine, adapter: Any, event: Any
) -> int:
    """Use an upstream event only as a wake-up; session snapshots stay authoritative."""
    session_id = _opencode_event_session_id(event)
    if session_id is None:
        return 0
    executions = [
        execution
        for execution in engine.list_in_flight(limit=16)
        if execution.opencode_session_id == session_id
    ]
    for execution in executions:
        engine.sync_from_opencode(execution.id, adapter)
    return len(executions)


async def _run_opencode_event_monitor(
    engine: ExecutionEngine, service_file: str | None
) -> None:
    """Reconcile active runs on OpenCode SSE events, reconnecting after failures.

    The five-second snapshot monitor remains the recovery path for dropped SSE
    connections and events that do not contain a session identifier.
    """
    event_types = ["session.status", "message.updated", "message.part.updated"]
    last_part_sync: dict[str, float] = {}
    while True:
        try:
            if not engine.list_in_flight(limit=16):
                await asyncio.sleep(1)
                continue
            adapter = build_adapter(service_file, timeout=5.0)
        except OpenCodeUnavailableError:
            await asyncio.sleep(2)
            continue
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not prepare the OpenCode event monitor")
            await asyncio.sleep(2)
            continue

        try:
            async for event in adapter.astream_events(types=event_types):
                session_id = _opencode_event_session_id(event)
                if session_id is None:
                    continue
                payload = event.get("payload") if isinstance(event, dict) else None
                event_body = payload if isinstance(payload, dict) else event
                event_kind = event_body.get("type") if isinstance(event_body, dict) else None
                if event_kind == "message.part.updated":
                    now = asyncio.get_running_loop().time()
                    previous = last_part_sync.get(session_id)
                    if previous is not None and now - previous < 0.5:
                        continue
                    last_part_sync[session_id] = now
                    if len(last_part_sync) > 64:
                        oldest = next(iter(last_part_sync))
                        last_part_sync.pop(oldest, None)
                try:
                    await asyncio.to_thread(_sync_opencode_event, engine, adapter, event)
                except OpenCodeRequestError as exc:
                    if exc.status == 404:
                        for execution in engine.list_in_flight(limit=16):
                            if execution.opencode_session_id == session_id:
                                engine.mark_interrupted(
                                    execution.id, "opencode_session_missing"
                                )
                    else:
                        logger.debug(
                            "OpenCode event reconciliation returned status %s", exc.status
                        )
                except OpenCodeUnavailableError:
                    logger.debug("OpenCode became unavailable during event reconciliation")
                    break
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("OpenCode event reconciliation failed")
                if not engine.list_in_flight(limit=16):
                    break
        except OpenCodeRequestError as exc:
            logger.debug("OpenCode event stream rejected with status %s", exc.status)
        except OpenCodeUnavailableError:
            logger.debug("OpenCode event stream disconnected; it will reconnect")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("OpenCode event stream failed; it will reconnect")
        finally:
            adapter.close()
        await asyncio.sleep(1)


async def _run_execution_monitor(engine: ExecutionEngine, service_file: str | None) -> None:
    """Keep local execution state current without requiring an open dashboard."""
    while True:
        try:
            refreshed = await asyncio.to_thread(
                _sync_active_executions_once, engine, service_file
            )
            if refreshed:
                logger.debug("Reconciled %s active OpenCode execution(s)", refreshed)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Execution monitor pass failed; runs will be checked again")
        await asyncio.sleep(_EXECUTION_MONITOR_POLL_SECONDS)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the application.

    ``settings`` is injectable so tests can point at a temporary runtime
    directory without touching the user's real data.
    """
    settings = settings or get_settings()
    settings.ensure_directories()
    configure_logging(settings)

    db = Database(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting %s v%s (env=%s, db=%s)",
            settings.app_name,
            settings.version,
            settings.environment,
            db.path,
        )
        applied = apply_migrations(db)
        if applied:
            logger.info("Applied migrations: %s", applied)
        if current_version(db) != LATEST_VERSION:  # pragma: no cover - defensive
            logger.warning(
                "Schema version %s does not match expected %s",
                current_version(db),
                LATEST_VERSION,
            )

        boundary = app.state.audit_service
        events = app.state.events
        try:
            events.broker.bind_loop(asyncio.get_running_loop())
        except RuntimeError:  # pragma: no cover - no running loop (sync context)
            logger.debug("No running event loop; broker will bind lazily")

        # The owner account exists before any route can authenticate. The
        # generated password is written once to a local file outside Dropbox.
        try:
            bootstrap_owner(db, settings)
        except Exception:
            logger.exception("Owner bootstrap failed; logins will be unavailable")

        if settings.recover_interrupted_tasks:
            try:
                interrupted = TaskEngine(db, boundary, events).reconcile_interrupted()
                if interrupted:
                    logger.warning("Reconciled %s task(s) as INTERRUPTED", len(interrupted))
            except Exception:
                logger.exception("Startup reconciliation failed; continuing")
            try:
                stranded = ExecutionEngine(
                    db, boundary, events, workspace_roots=[]
                ).reconcile_on_startup()
                if stranded:
                    logger.warning("Reconciled %s execution(s) as INTERRUPTED", len(stranded))
            except Exception:
                logger.exception("Execution reconciliation failed; continuing")
            try:
                stranded_workflows = reconcile_stranded_workflows(db, boundary, events)
                if stranded_workflows:
                    logger.warning("Paused %s workflow(s) interrupted before execution reservation", len(stranded_workflows))
            except Exception:
                logger.exception("Agent workflow reconciliation failed; continuing")

        try:
            AuthService(db).purge_expired()
        except Exception:
            logger.exception("Expired-session purge failed; continuing")

        logger.info("Startup complete; schema version %s", current_version(db))
        reminder_worker = asyncio.create_task(
            _run_reminder_scheduler(app.state.reminder_service),
            name="developer-os-reminder-scheduler",
        )
        execution_worker = asyncio.create_task(
            _run_execution_monitor(
                app.state.execution_engine,
                settings.opencode_service_file or None,
            ),
            name="developer-os-execution-monitor",
        )
        opencode_event_worker = asyncio.create_task(
            _run_opencode_event_monitor(
                app.state.execution_engine,
                settings.opencode_service_file or None,
            ),
            name="developer-os-opencode-event-monitor",
        )
        resource_worker = asyncio.create_task(
            _run_resource_monitor(db, settings, boundary, events),
            name="developer-os-resource-monitor",
        )
        app.state.background_workers = {
            "reminder_scheduler": reminder_worker,
            "execution_monitor": execution_worker,
            "opencode_event_monitor": opencode_event_worker,
            "resource_monitor": resource_worker,
        }
        try:
            yield
        finally:
            for worker in (reminder_worker, execution_worker, opencode_event_worker, resource_worker):
                worker.cancel()
            for worker in (reminder_worker, execution_worker, opencode_event_worker, resource_worker):
                try:
                    await worker
                except asyncio.CancelledError:
                    pass
            app.state.background_workers = {}
            logger.info("Shutting down %s", settings.app_name)

    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description="Local-first developer operating platform. Foundation milestone.",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )

    app.state.settings = settings
    app.state.db = db
    app.state.background_workers = {}
    app.state.audit_service = AuditService(db)
    app.state.events = EventService(db)
    app.state.reminder_service = ReminderService(db, app.state.audit_service, app.state.events)
    app.state.workspace_roots = list(settings.workspace_roots)
    app.state.execution_engine = ExecutionEngine(
        db,
        app.state.audit_service,
        app.state.events,
        workspace_roots=app.state.workspace_roots,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_LOCAL_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Idempotency-Key"],
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_prefix)

    @app.get("/", tags=["system"], summary="Service banner")
    def root() -> dict[str, Any]:
        return {
            "name": settings.app_name,
            "version": settings.version,
            "docs": "/docs",
            "api": settings.api_prefix,
        }

    return app


app = create_app()
