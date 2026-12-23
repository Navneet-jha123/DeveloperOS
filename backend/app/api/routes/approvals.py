"""Approval endpoints."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import ApprovalServiceDep, AuthDep
from app.core.enums import ApprovalStatus
from app.schemas.common import Page

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/approvals", tags=["approvals"])


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    operation: str | None
    action: str
    risk_level: str
    status: str
    parameters: dict
    fingerprint: str | None
    reason: str
    task_id: str | None
    project_id: str | None
    device_id: str | None
    requested_by: str
    created_at: str
    expires_at: str | None
    decided_at: str | None
    consumed_at: str | None
    cancelled_at: str | None
    decision_note: str | None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(default="", max_length=1000)


@router.get("", response_model=Page[ApprovalRead], summary="List approvals")
def list_approvals(
    auth: AuthDep,
    service: ApprovalServiceDep,
    approval_status: Annotated[
        ApprovalStatus | None, Query(alias="status")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ApprovalRead]:
    items, total = service.list(status=approval_status, limit=limit, offset=offset)
    return Page[ApprovalRead](
        items=[ApprovalRead.model_validate(a) for a in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{approval_id}", response_model=ApprovalRead, summary="Retrieve an approval")
def get_approval(approval_id: str, auth: AuthDep, service: ApprovalServiceDep) -> ApprovalRead:
    return ApprovalRead.model_validate(service.get(approval_id))


@router.post(
    "/{approval_id}/approve", response_model=ApprovalRead, summary="Approve a pending request"
)
def approve(
    approval_id: str, payload: DecisionRequest, auth: AuthDep, service: ApprovalServiceDep
) -> ApprovalRead:
    return ApprovalRead.model_validate(
        service.approve(approval_id, note=payload.note, actor=auth.user.id)
    )


@router.post(
    "/{approval_id}/reject", response_model=ApprovalRead, summary="Reject a pending request"
)
def reject(
    approval_id: str, payload: DecisionRequest, auth: AuthDep, service: ApprovalServiceDep
) -> ApprovalRead:
    return ApprovalRead.model_validate(
        service.reject(approval_id, note=payload.note, actor=auth.user.id)
    )


@router.post(
    "/{approval_id}/cancel", response_model=ApprovalRead, summary="Cancel a pending request"
)
def cancel(
    approval_id: str, payload: DecisionRequest, auth: AuthDep, service: ApprovalServiceDep
) -> ApprovalRead:
    return ApprovalRead.model_validate(
        service.cancel(approval_id, note=payload.note, actor=auth.user.id)
    )
