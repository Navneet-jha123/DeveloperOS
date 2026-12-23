"""The dashboard's contract with the API.

`frontend/src/api.ts` declares TypeScript types and reads specific fields. Nothing
in TypeScript can catch a field being renamed or dropped on the server, so this
file asserts the exact keys the dashboard consumes. If a test here fails, the
dashboard is showing ``undefined`` and the fix belongs on one side or the other.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

# Keys the dashboard reads from each response. Kept deliberately explicit rather
# than "assert the whole body equals X", so adding a field is not a test failure
# while removing one is.
AGENT_STATUS_KEYS = {
    "status",
    "time",
    "agent",
    "opencode",
    "counts",
    "schema_version",
}
AGENT_KEYS = {"enabled", "max_concurrency", "running", "accepting_work"}
OPENCODE_KEYS = {"available"}
COUNT_KEYS = {
    "executions_running",
    "executions_total",
    "approvals_pending",
    "devices_active",
    "events_latest_seq",
}
DEVICE_KEYS = {
    "id",
    "name",
    "platform",
    "token_preview",
    "status",
    "paired_at",
    "last_seen_at",
    "revoked_at",
}
APPROVAL_KEYS = {
    "id",
    "operation",
    "action",
    "risk_level",
    "status",
    "parameters",
    "fingerprint",
    "reason",
    "task_id",
    "project_id",
    "device_id",
    "created_at",
    "expires_at",
    "decided_at",
    "consumed_at",
    "decision_note",
}
EXECUTION_KEYS = {
    "id",
    "task_id",
    "project_id",
    "opencode_session_id",
    "workspace_path",
    "status",
    "exit_reason",
    "output_text",
    "output_chars",
    "changes_summary",
    "created_at",
    "dispatched_at",
    "started_at",
    "finished_at",
}
BACKUP_KEYS = {
    "id",
    "filename",
    "target",
    "status",
    "bytes",
    "sha256",
    "schema_version",
    "integrity_check",
    "created_at",
    "verified_at",
}
PAGE_KEYS = {"items", "total", "limit", "offset"}


def test_agent_status_shape(client: TestClient) -> None:
    body = client.get("/api/v1/agent/status").json()
    assert AGENT_STATUS_KEYS <= set(body)
    assert AGENT_KEYS <= set(body["agent"])
    assert OPENCODE_KEYS <= set(body["opencode"])
    assert COUNT_KEYS <= set(body["counts"])


def test_agent_concurrency_setting_is_persisted_and_bounded(client: TestClient) -> None:
    assert client.get("/api/v1/agent/settings").json() == {"max_concurrency": 1}
    updated = client.patch("/api/v1/agent/settings", json={"max_concurrency": 2})
    assert updated.status_code == 200, updated.text
    assert updated.json() == {"max_concurrency": 2}
    assert client.get("/api/v1/agent/settings").json() == {"max_concurrency": 2}
    assert client.get("/api/v1/agent/status").json()["agent"]["max_concurrency"] == 2
    database = client.app.state.db
    assert database.fetch_one(
        "SELECT value FROM settings WHERE key='agent.max_concurrency'"
    )["value"] == "2"
    assert database.fetch_one(
        "SELECT 1 FROM audit_logs WHERE action='agent.settings.update' AND entity_id='agent.max_concurrency'"
    ) is not None
    assert database.fetch_one(
        "SELECT 1 FROM events WHERE event_type='agent.settings_updated'"
    ) is not None
    assert client.patch("/api/v1/agent/settings", json={"max_concurrency": 0}).status_code == 422
    assert client.patch("/api/v1/agent/settings", json={"max_concurrency": 9}).status_code == 422


def test_agent_health_is_anonymous(client: TestClient) -> None:
    """The login screen probes this before it has a token."""
    body = client.get("/api/v1/agent/health").json()
    assert {"status", "schema_version"} <= set(body)


def test_agent_workflow_list_matches_dashboard_contract(client: TestClient, project: dict) -> None:
    workspace = str(client.app.state.settings.workspace_roots[0])
    created = client.post("/api/v1/agent/workflows", json={
        "project_id": project["id"],
        "workspace_path": workspace,
        "title": "Contract workflow",
        "steps": [{"title": "Inspect", "prompt": "Read project state", "agent": "build"}],
    })
    assert created.status_code == 201, created.text
    body = client.get("/api/v1/agent/workflows").json()
    assert PAGE_KEYS <= set(body)
    step = body["items"][0]["steps"][0]
    assert {"id", "ordinal", "title", "prompt", "agent", "status", "attempt", "approval_id", "approval_status", "attempts"} <= set(step)


def test_projects_are_paginated(client: TestClient) -> None:
    body = client.get("/api/v1/projects").json()
    assert PAGE_KEYS <= set(body)
    assert isinstance(body["items"], list)


def test_tasks_are_paginated(client: TestClient, task: dict) -> None:
    body = client.get("/api/v1/tasks").json()
    assert PAGE_KEYS <= set(body)
    assert {"id", "project_id", "title", "status", "priority"} <= set(body["items"][0])


def _insert_execution(client: TestClient, task: dict, execution_id: str) -> None:
    """Insert an execution row directly.

    There is deliberately no endpoint that creates an execution without going
    through OpenCode, so a shape test has to seed the row. Every NOT NULL column
    is supplied, which also documents the real contract.
    """
    client.app.state.db.execute(
        "INSERT INTO executions (id, task_id, project_id, workspace_path, prompt_text, "
        "prompt_sha256, idempotency_key, status, output_text, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)",
        (
            execution_id,
            task["id"],
            task["project_id"],
            str(client.app.state.settings.workspace_roots[0]),
            "seeded prompt",
            "0" * 64,
            f"seed-{execution_id}",
            "RUNNING",
            "2024-01-01T00:00:00.000+00:00",
            "2024-01-01T00:00:00.000+00:00",
        ),
    )


def test_execution_shape(client: TestClient, task: dict) -> None:
    """A listed execution must carry every field the executions panel renders."""
    _insert_execution(client, task, "exc_shape")

    item = client.get("/api/v1/executions").json()["items"][0]
    assert EXECUTION_KEYS <= set(item)


def test_approval_shape(client: TestClient) -> None:
    from app.services.approvals import ApprovalService

    service = ApprovalService(client.app.state.db, client.app.state.audit_service)
    service.create(operation="filesystem.write", parameters={"path": "C:\\a"}, user_id="u")

    body = client.get("/api/v1/approvals").json()
    assert PAGE_KEYS <= set(body)
    assert APPROVAL_KEYS <= set(body["items"][0])


def test_device_shape(client: TestClient, auth_headers: dict) -> None:
    code = client.post("/api/v1/pairing/code").json()["code"]
    client.post(
        "/api/v1/pairing/redeem",
        json={"code": code, "device_name": "Contract Phone", "platform": "android"},
    )
    devices = client.get("/api/v1/devices").json()
    assert isinstance(devices, list)
    assert DEVICE_KEYS <= set(devices[0])
    assert "token" not in devices[0], "the raw device token is never listed again"


def test_backup_shape(client: TestClient) -> None:
    created = client.post("/api/v1/backups", json={"reason": "contract"})
    assert created.status_code == 201, created.text
    body = created.json()
    # ``Backup`` in api.ts reads these; ``to_dict`` also returns an operations
    # map, which the dashboard ignores.
    assert BACKUP_KEYS <= set(body)

    listed = client.get("/api/v1/backups").json()
    assert {"items", "total"} <= set(listed)
    assert BACKUP_KEYS <= set(listed["items"][0])


def test_events_shape(client: TestClient) -> None:
    client.app.state.events.emit(channel="contract", event_type="ping")
    body = client.get("/api/v1/events", params={"since": 0}).json()
    assert {"items", "latest_seq", "count"} <= set(body)
    item = body["items"][-1]
    assert {"seq", "channel", "type", "payload"} <= set(item)


def test_execution_events_shape(client: TestClient, task: dict) -> None:
    """The detail view reads ``items`` and ``type`` from this endpoint."""
    _insert_execution(client, task, "exc_evt")
    body = client.get("/api/v1/executions/exc_evt/events").json()
    assert "items" in body
    assert isinstance(body["items"], list)


def test_error_envelope_shape(client: TestClient) -> None:
    """Every failure the dashboard shows is rendered from this envelope."""
    body = client.get("/api/v1/approvals/apr_does_not_exist").json()
    assert {"error"} <= set(body)
    assert {"code", "message"} <= set(body["error"])
    assert isinstance(body["error"]["code"], str)
