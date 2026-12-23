"""Workspace path validation.

Every path that reaches the filesystem flows through :func:`resolve_within`.
The rules are deliberately strict:

* The candidate is resolved to an absolute, normalised path (``..`` collapsed,
  symlinks followed).
* It must sit inside one of the approved workspace roots.
* A path equal to the root itself is allowed; a sibling prefix
  (``C:\\work-evil`` vs ``C:\\work``) is not.
* Nothing is created or read here; this is pure validation.
"""

from __future__ import annotations

import os
from pathlib import Path

from app.core.errors import AppError


class PathViolationError(AppError):
    status_code = 400
    code = "PATH_NOT_ALLOWED"


def _normalise(candidate: str | os.PathLike[str]) -> Path:
    return Path(candidate).expanduser().resolve(strict=False)


def resolve_within(candidate: str | os.PathLike[str], roots: list[str]) -> Path:
    """Resolve ``candidate`` and assert it lives under one of ``roots``.

    Raises :class:`PathViolationError` when it does not.
    """
    if not roots:
        raise PathViolationError("No workspace roots are configured")

    target = _normalise(candidate)
    for root in roots:
        root_path = _normalise(root)
        if target == root_path or root_path in target.parents:
            return target

    raise PathViolationError(
        "Path is outside the approved workspaces",
        details={"path": str(target), "roots": [str(_normalise(r)) for r in roots]},
    )


def is_within(candidate: str | os.PathLike[str], roots: list[str]) -> bool:
    try:
        resolve_within(candidate, roots)
    except PathViolationError:
        return False
    return True


def normalise_root(root: str) -> str:
    """Canonical string form used for comparisons in configuration."""
    return str(_normalise(root))
