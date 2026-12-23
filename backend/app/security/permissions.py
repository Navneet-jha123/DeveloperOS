"""Permission and risk classification.

Every state-changing operation is classified *before* it can run. The
classification is a pure function of the operation name and its parameters, so
the same decision is reproduced at request time, at approval time and at
execution time.

Binding an approval to an operation
-----------------------------------
An approval is bound to ``sha256(canonical(operation, parameters))``. If the
client changes any parameter after approval (a different path, a different
prompt, a different session) the hash differs and the approval no longer
matches. A stale approval can therefore never authorise a modified operation.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any

from app.core.errors import AppError


class Risk(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


# Operations that may run without an approval, because they are read-only or
# trivially reversible. Anything not listed here is treated as MEDIUM and needs
# an approval. This is a positive allowlist: silence means "ask".
AUTO_ALLOWED: frozenset[str] = frozenset(
    {
        "opencode.session.list",
        "opencode.session.get",
        "opencode.session.messages",
        "opencode.session.diff",
        "opencode.status",
        "project.read",
        "task.read",
        "agent.health",
    }
)

# Explicitly dangerous operations. These never auto-run and always require a
# fresh, unexpired, parameter-bound approval.
RISK_TABLE: dict[str, Risk] = {
    "opencode.prompt.submit": Risk.MEDIUM,
    "opencode.session.create": Risk.LOW,
    "opencode.session.interrupt": Risk.LOW,
    "opencode.permission.reply": Risk.HIGH,
    "filesystem.write": Risk.HIGH,
    "filesystem.delete": Risk.CRITICAL,
    "git.commit": Risk.HIGH,
    "git.push": Risk.CRITICAL,
    "system.config.change": Risk.CRITICAL,
    "system.software.install": Risk.CRITICAL,
    "security.permissions.change": Risk.CRITICAL,
    "account.settings.change": Risk.CRITICAL,
    "content.publish": Risk.HIGH,
    "release.publish": Risk.CRITICAL,
    "backup.restore": Risk.CRITICAL,
}

DEFAULT_RISK = Risk.MEDIUM

# Risk levels that require an approval record. LOW is still gated for anything
# not in AUTO_ALLOWED, which keeps the default conservative.
APPROVAL_REQUIRED: frozenset[Risk] = frozenset(
    {Risk.LOW, Risk.MEDIUM, Risk.HIGH, Risk.CRITICAL}
)


class PermissionDeniedError(AppError):
    status_code = 403
    code = "PERMISSION_DENIED"


class ApprovalRequiredError(AppError):
    status_code = 428  # Precondition Required
    code = "APPROVAL_REQUIRED"


def classify(operation: str) -> Risk:
    return RISK_TABLE.get(operation, DEFAULT_RISK)


def requires_approval(operation: str) -> bool:
    """True when the operation must be covered by an approval record."""
    if operation in AUTO_ALLOWED:
        return False
    return classify(operation) in APPROVAL_REQUIRED


def canonical_payload(operation: str, parameters: dict[str, Any]) -> str:
    """Stable canonical form of an operation and its parameters.

    Keys are sorted and separators fixed so the digest is reproducible across
    processes and platforms.
    """
    return json.dumps(
        {"operation": operation, "parameters": parameters},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def operation_fingerprint(operation: str, parameters: dict[str, Any]) -> str:
    """SHA-256 binding an approval to one exact invocation."""
    return hashlib.sha256(canonical_payload(operation, parameters).encode("utf-8")).hexdigest()


def assert_permitted(
    operation: str,
    parameters: dict[str, Any],
    *,
    approval_fingerprint: str | None,
) -> None:
    """Raise unless this exact invocation is authorised.

    ``approval_fingerprint`` must be the fingerprint of a *validated, approved*
    approval. Merely sending ``approved: true`` from a client never reaches
    this function, because the fingerprint is produced server-side from the
    approval row, not from request input.
    """
    if not requires_approval(operation):
        return
    expected = operation_fingerprint(operation, parameters)
    if not approval_fingerprint:
        raise ApprovalRequiredError(
            f"Operation '{operation}' requires an approval",
            details={"operation": operation, "risk": classify(operation).value},
        )
    if approval_fingerprint != expected:
        raise PermissionDeniedError(
            "Approval does not match the requested operation",
            details={"operation": operation},
        )
