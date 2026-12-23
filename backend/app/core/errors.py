"""Application error types.

Every error the API returns uses the same JSON shape::

    {"error": {"code": "...", "message": "...", "details": ...}}

``code`` is a stable machine-readable string, ``message`` is human readable and
``details`` carries optional structured context (validation issues, conflicting
state, ...).
"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class for errors that map to a predictable HTTP response."""

    status_code: int = 500
    code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        details: Any = None,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details is not None:
            payload["details"] = self.details
        return {"error": payload}


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"


class InvalidTransitionError(ConflictError):
    code = "INVALID_TRANSITION"


class ProjectArchivedError(ConflictError):
    code = "PROJECT_ARCHIVED"


class ProjectHasActiveTasksError(ConflictError):
    code = "PROJECT_HAS_ACTIVE_TASKS"


class RequestValidationError(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"


class DatabaseError(AppError):
    status_code = 500
    code = "DATABASE_ERROR"
