"""Backup and restore endpoints.

Restore is the most dangerous operation in the product, so it is gated behind
both authentication and an explicit confirmation string in the body. The
service itself verifies the hash and integrity before touching the live file.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import AuthDep, BackupServiceDep, OwnerAuthDep
from app.core.errors import AppError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/backups", tags=["backups"])


class BackupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="manual", max_length=200)


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str = Field(min_length=1, max_length=40)


@router.get("", summary="List backups")
def list_backups(
    auth: AuthDep,
    service: BackupServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    items = service.list(limit=limit)
    return {"items": items, "total": len(items)}


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a verified backup snapshot",
)
def create_backup(
    payload: BackupCreate, auth: AuthDep, service: BackupServiceDep
) -> dict[str, Any]:
    result = service.create(reason=payload.reason, actor=auth.user.id)
    return result.to_dict()


@router.post("/{backup_id}/verify", summary="Verify a backup against its manifest")
def verify_backup(backup_id: str, auth: AuthDep, service: BackupServiceDep) -> dict[str, Any]:
    return service.verify(backup_id, actor=auth.user.id)


@router.post("/{backup_id}/restore", summary="Restore a verified backup (requires confirmation)")
def restore_backup(
    backup_id: str, payload: RestoreRequest, auth: OwnerAuthDep, service: BackupServiceDep
) -> dict[str, Any]:
    """Replace the live database with a snapshot.

    Restricted to a laptop session: replacing the database from a phone, with no
    keyboard in front of you, is exactly the mistake the confirmation word
    exists to prevent. A device token is refused before the body is even read
    for confirmation.
    """
    if payload.confirm.strip().upper() != "RESTORE":
        raise AppError(
            'Type "RESTORE" to confirm. This replaces the live database.',
            status_code=400,
            code="CONFIRMATION_REQUIRED",
        )
    return service.restore(backup_id, actor=auth.user.id)
