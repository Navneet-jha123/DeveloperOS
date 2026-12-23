"""Small shared helpers."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp that sorts lexicographically."""
    return utc_now().isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    """Return a prefixed random identifier, e.g. ``prj_1f0c...``."""
    return f"{prefix}_{uuid.uuid4().hex}"


def slugify(value: str, *, max_length: int = 60) -> str:
    slug = _SLUG_STRIP.sub("-", value.strip().lower()).strip("-")
    if not slug:
        slug = "project"
    return slug[:max_length].strip("-") or "project"


def dumps(value: Any) -> str:
    """Serialise a value to compact JSON for storage in a TEXT column."""
    return json.dumps(value if value is not None else {}, ensure_ascii=False, separators=(",", ":"))


def loads(value: str | None, default: Any = None) -> Any:
    """Deserialise a JSON TEXT column, tolerating legacy or empty values."""
    if not value:
        return default if default is not None else {}
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default if default is not None else {}
