"""Authentication dependencies and service wiring.

Every protected route depends on :func:`require_auth`, which resolves the bearer
token to a user + session + optional device. Nothing trusts a client-supplied
identity; the device is derived from the token, never from the body.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Header, Query, Request

from app.core.config import Settings
from app.core.errors import AppError
from app.database.connection import Database
from app.services.approvals import ApprovalService
from app.services.audit import AuditService
from app.services.auth import AuthContext, AuthService
from app.services.backup import BackupService, LocalFolderTarget
from app.services.devices import DeviceService
from app.services.events import EventService
from app.services.execution import ExecutionEngine
from app.services.users import UserService
from app.services.notifications import NotificationService
from app.services.reminders import ReminderService
from app.services.projects import ProjectService
from app.task_engine.engine import TaskEngine

# ---------------------------------------------------------------- core accessors


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.db


def get_audit(request: Request) -> AuditService:
    return request.app.state.audit_service


def get_events(request: Request) -> EventService:
    return request.app.state.events


def get_workspace_roots(request: Request) -> list[str]:
    return request.app.state.workspace_roots


def get_auth_service(
    db: Annotated[Database, Depends(get_database)],
) -> AuthService:
    return AuthService(db)


def get_user_service(db: Annotated[Database, Depends(get_database)]) -> UserService:
    return UserService(db)


def get_device_service(
    db: Annotated[Database, Depends(get_database)],
    audit: Annotated[AuditService, Depends(get_audit)],
) -> DeviceService:
    return DeviceService(db, audit)


def get_approval_service(
    db: Annotated[Database, Depends(get_database)],
    audit: Annotated[AuditService, Depends(get_audit)],
    events: Annotated[EventService, Depends(get_events)],
) -> ApprovalService:
    return ApprovalService(db, audit, events)


def get_execution_engine(request: Request) -> ExecutionEngine:
    """Use the app-scoped engine so background and request events share a broker."""
    return request.app.state.execution_engine


def get_backup_service(
    db: Annotated[Database, Depends(get_database)],
    audit: Annotated[AuditService, Depends(get_audit)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> BackupService:
    return BackupService(db, audit, target=LocalFolderTarget(settings.backups_dir))


def get_notification_service(
    db: Annotated[Database, Depends(get_database)],
    audit: Annotated[AuditService, Depends(get_audit)],
) -> NotificationService:
    return NotificationService(db, audit)


def get_reminder_service(request: Request) -> ReminderService:
    return request.app.state.reminder_service


def get_opencode_adapter(request: Request) -> Iterator[Any | None]:
    """Yield a request-scoped adapter, or ``None`` when OpenCode is offline.

    Callers must handle ``None`` explicitly: pretending OpenCode is available
    and failing later is worse than reporting it unavailable up front. The
    dependency owns the client lifetime so every route closes its connection
    pool after the response, including error paths.
    """
    from app.opencode.adapter import OpenCodeUnavailableError, build_adapter

    service_file = request.app.state.settings.opencode_service_file or None
    try:
        adapter = build_adapter(service_file)
    except OpenCodeUnavailableError:
        yield None
        return

    try:
        yield adapter
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()


# ---------------------------------------------------------------- authentication


async def require_auth(
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> AuthContext:
    """Resolve ``Authorization: Bearer <token>`` to an identity."""
    from app.services.auth import AuthenticationError

    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("A bearer token is required")
    token = authorization.split(" ", 1)[1].strip()
    return auth_service.authenticate(token)


async def optional_auth(
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    authorization: Annotated[str | None, Header()] = None,
) -> AuthContext | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    try:
        return auth_service.authenticate(authorization.split(" ", 1)[1].strip())
    except AppError:
        return None


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
DatabaseDep = Annotated[Database, Depends(get_database)]
AuditDep = Annotated[AuditService, Depends(get_audit)]
EventsDep = Annotated[EventService, Depends(get_events)]
AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
DeviceServiceDep = Annotated[DeviceService, Depends(get_device_service)]
ApprovalServiceDep = Annotated[ApprovalService, Depends(get_approval_service)]
ExecutionEngineDep = Annotated[ExecutionEngine, Depends(get_execution_engine)]
BackupServiceDep = Annotated[BackupService, Depends(get_backup_service)]
NotificationServiceDep = Annotated[NotificationService, Depends(get_notification_service)]
ReminderServiceDep = Annotated[ReminderService, Depends(get_reminder_service)]
AuthDep = Annotated[AuthContext, Depends(require_auth)]


async def require_owner_session(auth: AuthDep) -> AuthContext:
    """Require a token that belongs to a person, not a paired device.

    Device management is laptop-only: if a paired phone could mint pairing codes
    or revoke siblings, one compromised phone could take over the account. The
    check lives in a dependency so a route cannot forget it.
    """
    if auth.is_device:
        raise AppError(
            "This action must be performed from the laptop, not a paired device.",
            status_code=403,
            code="DEVICE_SESSION_FORBIDDEN",
        )
    return auth


OwnerAuthDep = Annotated[AuthContext, Depends(require_owner_session)]
WorkspaceRootsDep = Annotated[list[str], Depends(get_workspace_roots)]


# ------------------------------------------------------- Phase 1 service wiring
# Retained so the Foundation routers keep working unchanged.


def get_project_service(
    db: DatabaseDep,
    audit: AuditDep,
) -> ProjectService:
    return ProjectService(db, audit)


def get_task_engine(
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> TaskEngine:
    return TaskEngine(db, audit, events)


def pagination(
    limit: Annotated[int, Query(ge=1, le=200, description="Maximum records to return")] = 50,
    offset: Annotated[int, Query(ge=0, description="Number of records to skip")] = 0,
) -> tuple[int, int]:
    return limit, offset


ProjectServiceDep = Annotated[ProjectService, Depends(get_project_service)]
TaskEngineDep = Annotated[TaskEngine, Depends(get_task_engine)]
PaginationDep = Annotated[tuple[int, int], Depends(pagination)]
