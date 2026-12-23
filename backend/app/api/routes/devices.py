"""Device pairing and management endpoints."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import (
    AuthDep,
    AuthServiceDep,
    DeviceServiceDep,
    OwnerAuthDep,
    SettingsDep,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["devices"])


class PairingCodeResponse(BaseModel):
    code: str
    expires_at: str
    instructions: str


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=4, max_length=24)
    device_name: str = Field(min_length=1, max_length=80)
    platform: str = Field(default="android", pattern="^(android|windows|web|unknown)$")


class DeviceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    platform: str
    token_preview: str
    status: str
    paired_at: str
    last_seen_at: str | None
    revoked_at: str | None


class PairResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: str
    device: DeviceRead


@router.post(
    "/pairing/code",
    response_model=PairingCodeResponse,
    summary="Create a short-lived pairing code (authenticated, laptop only)",
)
def create_pairing_code(
    auth: OwnerAuthDep,
    devices: DeviceServiceDep,
    settings: SettingsDep,
) -> PairingCodeResponse:
    code, expires_at = devices.create_pairing_code(
        auth.user.id, ttl_seconds=settings.pairing_code_ttl_seconds
    )
    return PairingCodeResponse(
        code=code,
        expires_at=expires_at,
        instructions=(
            "Enter this code on the device you want to pair. It is valid once and "
            "expires shortly. Never share it."
        ),
    )


@router.post(
    "/pairing/redeem",
    response_model=PairResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Redeem a pairing code for a device token",
)
def redeem_pairing_code(
    payload: PairRequest,
    devices: DeviceServiceDep,
    service: AuthServiceDep,
    settings: SettingsDep,
    request: Request,
) -> PairResponse:
    """Redeem a pairing code for a device-bound token.

    This endpoint is unauthenticated by necessity — the device has no token yet —
    but it only accepts a code that an authenticated laptop session created, and
    the code is single-use, short-lived and attempt-limited.
    """
    token, token_hash, device = devices.redeem_pairing_code(
        payload.code,
        payload.device_name,
        payload.platform,
        ip=request.client.host if request.client else None,
    )
    session = service.register_prehashed_session(
        device.user_id,
        device.id,
        token_hash=token_hash,
        ttl_seconds=settings.device_token_ttl_seconds,
    )
    refreshed = devices.get(device.id)
    return PairResponse(
        token=token,
        expires_at=session.expires_at,
        device=DeviceRead.model_validate(refreshed),
    )


@router.get("/devices", response_model=list[DeviceRead], summary="List paired devices")
def list_devices(auth: OwnerAuthDep, devices: DeviceServiceDep) -> list[DeviceRead]:
    return [DeviceRead.model_validate(d) for d in devices.list(auth.user.id)]


@router.delete(
    "/devices/{device_id}",
    response_model=DeviceRead,
    summary="Revoke a paired device",
)
def revoke_device(
    device_id: str,
    auth: OwnerAuthDep,
    devices: DeviceServiceDep,
) -> DeviceRead:
    device = devices.revoke(device_id, actor=auth.user.id)
    return DeviceRead.model_validate(device)
