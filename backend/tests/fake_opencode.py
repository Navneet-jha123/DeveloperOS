"""A fake OpenCode service for deterministic adapter and execution tests.

This is a small ASGI application that reproduces only the parts of the OpenCode
v2 HTTP API that Developer OS uses, with the same shape of responses and the
same HTTP Basic auth requirement. It exists because the tests must never touch
the user's real OpenCode service, real sessions or real money-spending models.

Behaviour that matters and is deliberately reproduced:

* ``401`` without ``Authorization: Basic opencode:<password>``.
* ``POST /api/session`` and ``POST /api/session/{id}/prompt`` accept a
  client-supplied ``id`` and return the existing item on a repeat, which is the
  idempotency contract the adapter relies on.
* ``POST /api/session/{id}/interrupt`` marks the session interrupted.
* Messages echo back a text payload so output can be asserted.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from fastapi import Response

BASIC_USER = "opencode"
PASSWORD = "test-password"


class FakeOpenCode:
    """Mutable server state, one instance per test."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.prompts: dict[str, dict[str, Any]] = {}
        self.interrupted: list[str] = []
        self.active_sessions: dict[str, Any] = {}
        self.prompt_calls = 0
        self.session_calls = 0
        self.fail_prompt_with: tuple[int, str] | None = None
        self.unavailable = False
        self.connected_providers = ["fake"]
        self.selected_models: dict[str, tuple[str, str]] = {}
        self.selected_agents: dict[str, str] = {}
        self.event_payloads: list[dict[str, Any]] = []
        self.permission_requests: list[dict[str, Any]] = []
        self.permission_decisions: list[dict[str, str]] = []

    def add_session(self, session_id: str, *, title: str = "Existing session") -> dict[str, Any]:
        session = {
            "id": session_id,
            "projectID": "fake-project",
            "title": title,
            "location": {"directory": "C:\\fake\\workspace"},
            "agent": "build",
            "model": {"id": "fake-model", "providerID": "fake"},
            "outcome": None,
            "time": {"created": 1_700_000_000_000, "updated": 1_700_000_001_000},
        }
        self.sessions[session_id] = session
        return session


def create_fake_app(state: FakeOpenCode):
    """Build the ASGI app bound to ``state``."""
    from fastapi import Body, FastAPI, Header, HTTPException, Request
    from fastapi.responses import JSONResponse, StreamingResponse

    app = FastAPI()

    def _authorised(authorization: str | None) -> bool:
        if not authorization or not authorization.startswith("Basic "):
            return False
        try:
            decoded = base64.b64decode(authorization[6:]).decode("utf-8")
        except Exception:
            return False
        return decoded == f"{BASIC_USER}:{PASSWORD}"

    @app.middleware("http")
    async def enforce_auth(request: Request, call_next):  # type: ignore[no-untyped-def]
        if state.unavailable:
            return JSONResponse({"error": "down"}, status_code=503)
        if not _authorised(request.headers.get("authorization")):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.get("/api/info")
    def info() -> dict[str, Any]:
        return {
            "version": "0.0.0-fake",
            "pid": 4242,
            "hostname": "fake-host",
            "urls": ["http://fake"],
            "paths": {"tmp": "C:\\fake\\tmp"},
            "capabilities": {"persistentPty": False},
        }

    @app.get("/api/provider")
    def providers() -> dict[str, Any]:
        return {
            "all": [
                {"id": "fake", "name": "Fake Provider", "activation": "enabled", "headers": {"authorization": "must-not-leak"}},
                {"id": "backup", "name": "Backup Provider", "activation": "enabled"},
            ],
            "connected": state.connected_providers,
        }

    @app.get("/api/agent")
    def agents() -> list[dict[str, Any]]:
        return [
            {"id": "build", "name": "Build", "description": "Build agent", "mode": "primary", "hidden": False, "system": "private prompt", "permissions": [{"action": "*"}]},
            {"id": "plan", "name": "Plan", "description": "Plan safely", "mode": "primary", "hidden": False},
            {"id": "explore", "name": "Explore", "description": "Read only", "mode": "subagent", "hidden": False},
            {"id": "secret", "name": "Hidden", "description": "hidden", "mode": "primary", "hidden": True},
        ]

    @app.get("/api/model")
    def models() -> dict[str, Any]:
        return {
            "fake": {"fake-model": {"id": "fake/fake-model", "modelID": "fake-model", "providerID": "fake", "name": "Fake Model", "enabled": True, "status": "active", "capabilities": {"tools": True, "input": ["text"], "output": ["text"]}, "limit": {"context": 8192, "output": 2048}, "cost": [{"input": 0, "output": 0}]}},
            "backup": {"backup-model": {"id": "backup/backup-model", "modelID": "backup-model", "providerID": "backup", "name": "Backup Model", "enabled": True, "status": "active", "capabilities": {"tools": True, "input": ["text"], "output": ["text"]}, "limit": {"context": 8192, "output": 2048}, "cost": [{"input": 0, "output": 0}]}},
        }

    @app.get("/api/model/default")
    def default_model() -> dict[str, Any]:
        return {"providerID": "fake", "modelID": "fake-model"}

    @app.post("/api/session/{session_id}/model")
    def switch_model(session_id: str, payload: dict[str, Any] = Body(...)) -> None:
        if session_id not in state.sessions:
            raise HTTPException(status_code=404, detail="not found")
        state.selected_models[session_id] = (payload["providerID"], payload["modelID"])
        return None

    @app.post("/api/session/{session_id}/agent")
    def switch_agent(session_id: str, payload: dict[str, Any] = Body(...)) -> None:
        if session_id not in state.sessions:
            raise HTTPException(status_code=404, detail="not found")
        state.selected_agents[session_id] = payload["agent"]
        state.sessions[session_id]["agent"] = payload["agent"]
        return None
    @app.get("/api/session")
    def list_sessions(limit: int = 50, archived: bool | None = None) -> dict[str, Any]:
        items = list(state.sessions.values())
        if archived is not None:
            items = [item for item in items if (item.get("time", {}).get("archived") is not None) is archived]
        items = items[:limit]
        return {"data": items}

    @app.post("/api/session")
    def create_session(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        state.session_calls += 1
        session_id = payload.get("id")
        if not session_id:
            raise HTTPException(status_code=400, detail="id is required")
        if session_id in state.sessions:
            # Idempotent: return the original, do not create a second one.
            return {"data": state.sessions[session_id]}
        session = state.add_session(session_id, title=payload.get("title") or "New session")
        session["location"] = payload.get("location") or session["location"]
        return {"data": session}

    @app.get("/api/session/active")
    def active() -> dict[str, Any]:
        return {"data": state.active_sessions}

    @app.get("/api/permission/request")
    def permission_requests() -> dict[str, Any]:
        return {"data": list(state.permission_requests)}

    @app.post("/api/session/{session_id}/permission/{request_id}/reply")
    def reply_permission(session_id: str, request_id: str, payload: dict[str, Any] = Body(...)) -> None:
        if session_id not in state.sessions:
            raise HTTPException(status_code=404, detail="session not found")
        request = next((item for item in state.permission_requests if item.get("id") == request_id and item.get("sessionID") == session_id), None)
        if request is None:
            raise HTTPException(status_code=404, detail="permission request not found")
        decision = payload.get("decision")
        if decision not in {"once", "reject"}:
            raise HTTPException(status_code=400, detail="invalid decision")
        state.permission_requests.remove(request)
        state.permission_decisions.append({"sessionID": session_id, "requestID": request_id, "decision": decision})
        return None

    @app.get("/api/event")
    def event_stream():
        async def frames():
            for payload in state.event_payloads:
                yield "event: message\n"
                yield "data: " + json.dumps(payload, separators=(",", ":")) + "\n\n"

        return StreamingResponse(frames(), media_type="text/event-stream")

    @app.get("/api/session/{session_id}")
    def get_session(session_id: str) -> dict[str, Any]:
        session = state.sessions.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="not found")
        return {"data": session}

    @app.patch("/api/session/{session_id}")
    def update_session(session_id: str, payload: dict[str, Any] = Body(...)) -> Response:
        session = state.sessions.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="not found")
        if isinstance(payload.get("title"), str):
            session["title"] = payload["title"]
        if isinstance(payload.get("archived"), bool):
            times = session.setdefault("time", {})
            times["archived"] = 1_700_000_002_000 if payload["archived"] else None
        return Response(status_code=204)

    @app.post("/api/session/{session_id}/prompt")
    def submit_prompt(
        session_id: str, payload: dict[str, Any] = Body(...)
    ) -> dict[str, Any]:
        if state.fail_prompt_with is not None:
            status_code, message = state.fail_prompt_with
            raise HTTPException(status_code=status_code, detail=message)
        if session_id not in state.sessions:
            raise HTTPException(status_code=404, detail="no such session")

        state.prompt_calls += 1
        message_id = payload.get("id")
        if not message_id:
            raise HTTPException(status_code=400, detail="id is required")
        if message_id in state.prompts:
            # Idempotent replay: the original message is returned untouched.
            return {"data": state.prompts[message_id]}

        message = {
            "id": message_id,
            "sessionID": session_id,
            "role": "user",
            "parts": [{"type": "text", "text": payload.get("text", "")}],
        }
        state.prompts[message_id] = message
        return {"data": message}

    @app.get("/api/session/{session_id}/message")
    def messages(session_id: str, limit: int = 50) -> dict[str, Any]:
        items = [
            m for m in state.prompts.values() if m["sessionID"] == session_id
        ][:limit]
        return {"data": items}

    @app.get("/api/session/{session_id}/diff")
    def diff(session_id: str) -> dict[str, Any]:
        return {
            "data": [
                {"path": "app/main.py", "status": "modified", "additions": 3, "deletions": 1}
            ]
        }

    @app.post("/api/session/{session_id}/interrupt")
    def interrupt(session_id: str) -> dict[str, Any]:
        state.interrupted.append(session_id)
        return {"data": True}

    return app


def write_service_file(path, url: str, password: str = PASSWORD) -> None:
    """Write a ``service.json`` equivalent so the adapter can discover it."""
    payload = {
        "id": "fake",
        "version": "0.0.0-fake",
        "url": url,
        "pid": 4242,
        "password": password,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
