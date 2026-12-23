"""Bounded, explicit refresh of Hack Club's public upcoming-events feed."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

SOURCE_ID = "hackclub-hackathons"
SOURCE_NAME = "Hack Club Hackathons"
SOURCE_API_URL = "https://hackathons.hackclub.com/api/events/upcoming/"
SOURCE_DOCS_URL = "https://hackathons.hackclub.com/data/"
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_SOURCE_ITEMS = 1000
_CACHE_TTL_SECONDS = 300
_RETRY_DELAY_SECONDS = 30
_LOCK = threading.Lock()
_CACHE: list[dict[str, Any]] | None = None
_CACHE_AT: str | None = None
_CACHE_UNTIL = 0.0
_RETRY_AFTER = 0.0


def _safe_https_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value.strip())
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or not hostname or parts.username or parts.password:
        return None
    netloc = hostname.lower() + (f":{port}" if port else "")
    return urlunsplit(("https", netloc, parts.path, parts.query, ""))


def _text(value: object, max_length: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:max_length] or None


def _timestamp(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC).isoformat(timespec="seconds")


def _normalise_items(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("The public opportunity source returned an unexpected response")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in payload[:_MAX_SOURCE_ITEMS]:
        if not isinstance(raw, dict):
            continue
        source_id = _text(raw.get("id"), 100)
        title = _text(raw.get("name"), 200)
        url = _safe_https_url(raw.get("website"))
        if not source_id or not title or not url or source_id in seen:
            continue
        seen.add(source_id)
        items.append({
            "source_id": source_id,
            "title": title,
            "url": url,
            "start_at": _timestamp(raw.get("start")),
            "end_at": _timestamp(raw.get("end")),
            "city": _text(raw.get("city")),
            "state": _text(raw.get("state")),
            "country": _text(raw.get("country")),
            "country_code": _text(raw.get("countryCode"), 8),
            "virtual": raw.get("virtual") if isinstance(raw.get("virtual"), bool) else None,
            "hybrid": raw.get("hybrid") if isinstance(raw.get("hybrid"), bool) else None,
            "apac": raw.get("apac") if isinstance(raw.get("apac"), bool) else None,
            "mlh_associated": raw.get("mlhAssociated") if isinstance(raw.get("mlhAssociated"), bool) else None,
            "application_deadline": None,
            "eligibility": None,
        })
    return items


def _download_events() -> list[dict[str, Any]]:
    """Fetch the fixed public endpoint with strict bounds and no redirects."""
    timeout = httpx.Timeout(connect=4.0, read=6.0, write=4.0, pool=4.0)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        with client.stream(
            "GET",
            SOURCE_API_URL,
            headers={"Accept": "application/json", "User-Agent": "DeveloperOS local opportunity reader"},
        ) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").casefold()
            if "json" not in content_type:
                raise ValueError("The public opportunity source did not return JSON")
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                    raise ValueError("The public opportunity response exceeded the size limit")
                body.extend(chunk)
    return _normalise_items(json.loads(body))


def discover_hackathons(*, query: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Return attributed live results, falling back to a short-lived memory cache."""
    global _CACHE, _CACHE_AT, _CACHE_UNTIL, _RETRY_AFTER
    now_mono = time.monotonic()
    requested_at = datetime.now(UTC).isoformat(timespec="seconds")
    attempted_at: str | None = None
    refreshed = False
    status = "AVAILABLE"
    with _LOCK:
        if _CACHE is not None and now_mono < _CACHE_UNTIL:
            items = [dict(item) for item in _CACHE]
            checked_at = _CACHE_AT
        elif now_mono < _RETRY_AFTER:
            items = [dict(item) for item in (_CACHE or [])]
            checked_at = _CACHE_AT
            status = "STALE" if _CACHE is not None else "UNAVAILABLE"
        else:
            attempted_at = requested_at
            try:
                items = _download_events()
            except (httpx.HTTPError, ValueError, json.JSONDecodeError):
                _RETRY_AFTER = now_mono + _RETRY_DELAY_SECONDS
                items = [dict(item) for item in (_CACHE or [])]
                checked_at = _CACHE_AT
                status = "STALE" if _CACHE is not None else "UNAVAILABLE"
            else:
                _CACHE = [dict(item) for item in items]
                _CACHE_AT = requested_at
                _CACHE_UNTIL = now_mono + _CACHE_TTL_SECONDS
                _RETRY_AFTER = 0.0
                checked_at = _CACHE_AT
                refreshed = True

    query_text = (query or "").strip().casefold()
    filtered = [
        item for item in items
        if not query_text or query_text in " ".join(
            str(item.get(key) or "") for key in ("title", "city", "state", "country", "country_code")
        ).casefold()
    ]
    total = len(filtered)
    page = filtered[offset:offset + limit]
    return {
        "status": status,
        "source": {
            "id": SOURCE_ID,
            "name": SOURCE_NAME,
            "api_url": SOURCE_API_URL,
            "documentation_url": SOURCE_DOCS_URL,
            "attribution_required": True,
        },
        "requested_at": requested_at,
        "attempted_at": attempted_at,
        "checked_at": checked_at,
        "refreshed": refreshed,
        "items": page,
        "limit": limit,
        "offset": offset,
        "total": total,
        "truncated": offset + len(page) < total,
    }
