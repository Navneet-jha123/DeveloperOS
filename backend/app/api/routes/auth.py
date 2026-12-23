"""Authentication endpoints."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import AuditDep, AuthDep, AuthServiceDep, SettingsDep
from app.models.entities import AuditEntry
from app.services.users import User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=500)
    device_platform: str = Field(default="web", max_length=20)


class TokenResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_at: str
    user: dict[str, Any]
    device_id: str | None = None


class MeResponse(BaseModel):
    user: dict[str, Any]
    session_id: str
    device_id: str | None
    expires_at: str
    is_device: bool


def _user_dict(user: User) -> dict[str, Any]:
    """Public projection of a user. Never includes the password hash."""
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "last_login_at": user.last_login_at,
    }


@router.post("/login", response_model=TokenResponse, summary="Log in and receive a bearer token")
def login(
    payload: LoginRequest,
    service: AuthServiceDep,
    settings: SettingsDep,
    request: Request,
    audit: AuditDep,
    user_agent: Annotated[str | None, Header()] = None,
) -> TokenResponse:
    token, session, user = service.login(
        payload.username,
        payload.password,
        user_agent=user_agent or request.headers.get("user-agent"),
        ttl_seconds=settings.session_ttl_seconds,
    )
    audit.record(
        AuditEntry(
            actor=user.id,
            action="auth.login",
            entity_type="user",
            entity_id=user.id,
            detail={"session_id": session.id, "platform": payload.device_platform},
        )
    )
    return TokenResponse(
        token=token,
        expires_at=session.expires_at,
        user=_user_dict(user),
        device_id=session.device_id,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current session")
def logout(auth: AuthDep, service: AuthServiceDep, audit: AuditDep) -> None:
    service.revoke_session(auth.session.id)
    audit.record(
        AuditEntry(
            actor=auth.user.id,
            action="auth.logout",
            entity_type="session",
            entity_id=auth.session.id,
        )
    )
    logger.info("Session %s logged out", auth.session.id)


@router.get("/me", response_model=MeResponse, summary="Identify the current token")
def me(auth: AuthDep) -> MeResponse:
    return MeResponse(
        user=_user_dict(auth.user),
        session_id=auth.session.id,
        device_id=auth.device_id,
        expires_at=auth.session.expires_at,
        is_device=auth.is_device,
    )
