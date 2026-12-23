"""OpenCode adapter boundary.

Everything OpenCode-specific lives behind this interface so the rest of
Developer OS never depends on OpenCode's wire format. If OpenCode changes its
API, or is replaced, only this module changes.

Verified facts this adapter is built on (OpenCode v2.4.4, 7 Dec 2026):

* The background service listens on loopback and requires **HTTP Basic auth**:
  username ``opencode``, password from ``service.json``. The OpenAPI document
  wrongly declares ``security: []``, so the password is discovered from the
  state file, never assumed absent.
* ``GET /api/session`` lists sessions with cursor pagination.
* ``POST /api/session`` and ``POST /api/session/{id}/prompt`` both accept a
  client-supplied ``id`` and return the original item on retry — that is the
  documented idempotency mechanism, and it is used instead of inventing one.
* ``POST /api/session/{id}/interrupt`` cancels a run.
* ``PATCH /api/session/{id}`` updates the session title or archive state.
* ``GET /api/session/{id}/message``, ``/diff``, ``GET /api/event`` (SSE) provide
  output, changes and live events.

Deliberately not used: ``opencode pair --remote`` (exposes the server to the
internet), ``/api/session/{id}/shell`` (arbitrary shell), and anything requiring
a paid provider.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Iterator, Protocol
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

BASIC_USER = "opencode"
DEFAULT_TIMEOUT = 20.0


class OpenCodeUnavailableError(Exception):
    """The OpenCode service cannot be reached or is not configured."""


class OpenCodeRequestError(Exception):
    """OpenCode returned an error response."""

    def __init__(self, status: int, message: str, *, body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass(slots=True)
class OpenCodeSession:
    id: str
    title: str
    directory: str | None
    project_id: str | None
    agent: str | None
    model_id: str | None
    model_provider: str | None
    outcome: str | None
    created_at: int | None
    updated_at: int | None
    raw: dict[str, Any] = field(default_factory=dict)
    archived_at: int | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "OpenCodeSession":
        model = data.get("model") or {}
        times = data.get("time") or {}
        location = data.get("location") or {}
        return cls(
            id=data.get("id", ""),
            title=data.get("title") or "(untitled session)",
            directory=location.get("directory"),
            project_id=data.get("projectID"),
            agent=data.get("agent"),
            model_id=model.get("id"),
            model_provider=model.get("providerID"),
            outcome=data.get("outcome"),
            created_at=times.get("created"),
            updated_at=times.get("updated"),
            raw=data,
            archived_at=times.get("archived"),
        )


@dataclass(slots=True)
class ServiceCredentials:
    url: str
    password: str
    version: str | None = None


class OpenCodeAdapter(Protocol):
    """The narrow contract the rest of Developer OS depends on."""

    def close(self) -> None: ...
    def health(self) -> dict[str, Any]: ...
    def list_providers(self) -> dict[str, Any]: ...
    def list_agents(self, *, directory: str | None = None) -> list[dict[str, Any]]: ...
    def list_models(self) -> dict[str, Any]: ...
    def default_model(self) -> dict[str, Any]: ...
    def switch_session_model(self, session_id: str, *, provider_id: str, model_id: str) -> None: ...
    def switch_session_agent(self, session_id: str, *, agent_id: str) -> None: ...
    def list_sessions(self, *, limit: int = 50, archived: bool | None = None) -> list[OpenCodeSession]: ...
    def get_session(self, session_id: str) -> OpenCodeSession: ...
    def rename_session(self, session_id: str, *, title: str) -> OpenCodeSession: ...
    def set_session_archived(self, session_id: str, *, archived: bool) -> None: ...
    def create_session(self, *, session_id: str, title: str, directory: str) -> OpenCodeSession: ...
    def submit_prompt(self, session_id: str, *, message_id: str, text: str) -> dict[str, Any]: ...
    def interrupt(self, session_id: str) -> None: ...
    def list_messages(self, session_id: str, *, limit: int = 50) -> list[dict[str, Any]]: ...
    def session_diff(self, session_id: str) -> list[dict[str, Any]]: ...
    def active_sessions(self) -> dict[str, Any]: ...
    def list_permission_requests(self) -> list[dict[str, Any]]: ...
    def reply_permission_request(self, session_id: str, request_id: str, *, decision: str) -> None: ...
    def stream_events(self, types: list[str] | None = None) -> Iterator[dict[str, Any]]: ...
    def astream_events(self, types: list[str] | None = None) -> AsyncIterator[dict[str, Any]]: ...


def discover_service_credentials(explicit_path: str | Path | None = None) -> ServiceCredentials:
    """Read the running service's URL and password from its state file.

    Re-read on every connect because the service can restart on a new port.
    Raises :class:`OpenCodeUnavailableError` with an actionable message rather
    than guessing a port.
    """
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))

    env_path = os.environ.get("DEVELOPEROS_OPENCODE_SERVICE_FILE")
    if env_path:
        candidates.append(Path(env_path))

    local_state = os.environ.get("LOCALAPPDATA")
    if local_state:
        candidates.append(Path(local_state).parent / ".local" / "state" / "opencode" / "service.json")

    home = Path.home()
    candidates.append(home / ".local" / "state" / "opencode" / "service.json")

    for candidate in candidates:
        if not candidate.exists():
            continue
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            logger.warning("Could not read OpenCode service file %s: %s", candidate, exc)
            continue
        url = payload.get("url")
        password = payload.get("password")
        if url and password:
            return ServiceCredentials(url=url, password=password, version=payload.get("version"))

    raise OpenCodeUnavailableError(
        "OpenCode service is not running or service.json could not be found. "
        "Start it with 'opencode service start'."
    )


class HttpOpenCodeAdapter:
    """HTTP implementation of :class:`OpenCodeAdapter` against the v2 API."""

    def __init__(self, credentials: ServiceCredentials, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self._credentials = credentials
        auth_raw = f"{BASIC_USER}:{credentials.password}".encode("utf-8")
        self._auth_header = "Basic " + base64.b64encode(auth_raw).decode("ascii")
        self._client = httpx.Client(
            base_url=credentials.url,
            timeout=timeout,
            headers={"Authorization": self._auth_header, "Accept": "application/json"},
        )

    # ------------------------------------------------------------------ plumbing
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpOpenCodeAdapter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise OpenCodeUnavailableError(f"OpenCode is unreachable: {exc}") from exc

        if response.status_code >= 400:
            body: Any
            try:
                body = response.json()
            except ValueError:
                body = response.text[:500]
            raise OpenCodeRequestError(
                response.status_code,
                f"OpenCode returned {response.status_code} for {method} {path}",
                body=body,
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    # -------------------------------------------------------------------- health
    def health(self) -> dict[str, Any]:
        info = self._request("GET", "/api/info")
        return {
            "available": True,
            "url": self._credentials.url,
            "version": info.get("version"),
            "pid": info.get("pid"),
            "hostname": info.get("hostname"),
        }

    def list_providers(self) -> dict[str, Any]:
        """Return the running OpenCode service's active provider snapshot."""
        result = self._request("GET", "/api/provider")
        return result if isinstance(result, dict) else {}

    def list_agents(self, *, directory: str | None = None) -> list[dict[str, Any]]:
        """Read the agents OpenCode actually registers for a workspace."""
        params = {"location[directory]": directory} if directory else None
        result = self._request("GET", "/api/agent", params=params)
        if isinstance(result, list):
            return [item for item in result if isinstance(item, dict)]
        if isinstance(result, dict) and isinstance(result.get("data"), list):
            return [item for item in result["data"] if isinstance(item, dict)]
        return []

    def list_models(self) -> dict[str, Any]:
        """Return OpenCode's current model snapshot, not a hard-coded catalog."""
        result = self._request("GET", "/api/model")
        return result if isinstance(result, dict) else {}

    def default_model(self) -> dict[str, Any]:
        """Return the default provider/model reference resolved by OpenCode."""
        result = self._request("GET", "/api/model/default")
        return result if isinstance(result, dict) else {}

    def switch_session_model(
        self, session_id: str, *, provider_id: str, model_id: str
    ) -> None:
        """Switch a session's model for its next model call."""
        self._request(
            "POST",
            f"/api/session/{session_id}/model",
            json={"providerID": provider_id, "modelID": model_id},
        )

    def switch_session_agent(self, session_id: str, *, agent_id: str) -> None:
        """Select a registered OpenCode agent for this session's next model call."""
        self._request(
            "POST",
            f"/api/session/{session_id}/agent",
            json={"agent": agent_id},
        )

    # ------------------------------------------------------------------ sessions
    def list_sessions(
        self, *, limit: int = 50, archived: bool | None = None
    ) -> list[OpenCodeSession]:
        params: dict[str, str] = {"limit": str(limit)}
        if archived is not None:
            params["archived"] = "true" if archived else "false"
        data = self._request("GET", "/api/session", params=params)
        return [OpenCodeSession.from_api(item) for item in data.get("data", [])]

    def get_session(self, session_id: str) -> OpenCodeSession:
        data = self._request("GET", f"/api/session/{session_id}")
        return OpenCodeSession.from_api(data["data"])

    def rename_session(self, session_id: str, *, title: str) -> OpenCodeSession:
        """Rename a session through OpenCode's documented session update API."""
        result = self._request(
            "PATCH",
            f"/api/session/{quote(session_id, safe='')}",
            json={"title": title},
        )
        # Current OpenCode versions acknowledge session updates with 204; older
        # compatible servers may return the updated session body.
        if result is None:
            return self.get_session(session_id)
        if isinstance(result, dict) and isinstance(result.get("data"), dict):
            result = result["data"]
        if not isinstance(result, dict):
            raise OpenCodeRequestError(502, "OpenCode returned invalid session data")
        return OpenCodeSession.from_api(result)

    def set_session_archived(self, session_id: str, *, archived: bool) -> None:
        """Archive or restore a session without deleting its OpenCode history."""
        self._request(
            "PATCH",
            f"/api/session/{quote(session_id, safe='')}",
            json={"archived": archived},
        )

    def create_session(self, *, session_id: str, title: str, directory: str) -> OpenCodeSession:
        """Create (or return) a session with a client-chosen id.

        Passing our own id makes retries safe: a repeated call returns the
        existing session instead of creating a duplicate.
        """
        payload = {
            "id": session_id,
            "title": title,
            "location": {"directory": directory},
        }
        data = self._request("POST", "/api/session", json=payload)
        return OpenCodeSession.from_api(data["data"])

    def active_sessions(self) -> dict[str, Any]:
        data = self._request("GET", "/api/session/active")
        return data.get("data", {})

    def list_permission_requests(self) -> list[dict[str, Any]]:
        """Read OpenCode's pending tool-permission requests.

        OpenCode marks this endpoint experimental. Keep its wire format inside
        the adapter and fail closed when a server returns an unknown shape.
        """
        result = self._request("GET", "/api/permission/request")
        if isinstance(result, list):
            rows = result
        elif isinstance(result, dict):
            rows = next((result[key] for key in ("data", "items", "requests") if key in result), None)
        else:
            rows = None
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise OpenCodeRequestError(502, "OpenCode returned invalid permission request data")
        return rows

    def reply_permission_request(
        self, session_id: str, request_id: str, *, decision: str
    ) -> None:
        """Answer one pending permission without creating a persistent grant."""
        if decision not in {"once", "reject"}:
            raise ValueError("Only one-time approval or rejection is supported")
        self._request(
            "POST",
            f"/api/session/{quote(session_id, safe='')}/permission/"
            f"{quote(request_id, safe='')}/reply",
            json={"decision": decision},
        )

    # ------------------------------------------------------------------- prompts
    def submit_prompt(self, session_id: str, *, message_id: str, text: str) -> dict[str, Any]:
        """Submit a prompt with a client-chosen message id.

        The id gives us at-most-once delivery across network retries: sending
        the same id twice returns the original item rather than adding a second
        message.
        """
        payload = {"id": message_id, "text": text}
        return self._request("POST", f"/api/session/{session_id}/prompt", json=payload)

    def interrupt(self, session_id: str) -> None:
        self._request("POST", f"/api/session/{session_id}/interrupt")

    # ------------------------------------------------------------------- output
    def list_messages(self, session_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        data = self._request(
            "GET", f"/api/session/{session_id}/message", params={"limit": str(limit)}
        )
        return data.get("data", [])

    def session_diff(self, session_id: str) -> list[dict[str, Any]]:
        data = self._request("GET", f"/api/session/{session_id}/diff")
        return data.get("data", [])

    # -------------------------------------------------------------------- events
    def stream_events(self, types: list[str] | None = None) -> Iterator[dict[str, Any]]:
        """Yield parsed SSE events. The caller owns reconnection.

        Each yielded value is ``{"event": <type>, "data": <dict>}``.
        """
        params = {"types": ",".join(types)} if types else None
        try:
            with self._client.stream("GET", "/api/event", params=params) as response:
                if response.status_code >= 400:
                    raise OpenCodeRequestError(response.status_code, "Event stream rejected")
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    try:
                        payload = json.loads(raw)
                    except ValueError:
                        logger.debug("Ignoring non-JSON SSE payload")
                        continue
                    if isinstance(payload, dict):
                        yield payload
        except httpx.HTTPError as exc:
            raise OpenCodeUnavailableError("OpenCode event stream is unreachable") from exc

    async def astream_events(
        self, types: list[str] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Async SSE reader used by the app monitor so shutdown can cancel it."""
        params = {"types": ",".join(types)} if types else None
        timeout = httpx.Timeout(connect=5.0, read=None, write=5.0, pool=5.0)
        try:
            async with httpx.AsyncClient(
                base_url=self._credentials.url,
                timeout=timeout,
                headers={"Authorization": self._auth_header, "Accept": "application/json"},
            ) as client:
                async with client.stream("GET", "/api/event", params=params) as response:
                    if response.status_code >= 400:
                        raise OpenCodeRequestError(response.status_code, "Event stream rejected")
                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw:
                            continue
                        try:
                            payload = json.loads(raw)
                        except ValueError:
                            logger.debug("Ignoring non-JSON SSE payload")
                            continue
                        if isinstance(payload, dict):
                            yield payload
        except httpx.HTTPError as exc:
            raise OpenCodeUnavailableError("OpenCode event stream is unreachable") from exc


def build_adapter(
    service_file: str | None = None, *, timeout: float = DEFAULT_TIMEOUT
) -> HttpOpenCodeAdapter:
    """Construct an adapter from the running service, or raise."""
    return HttpOpenCodeAdapter(discover_service_credentials(service_file), timeout=timeout)
