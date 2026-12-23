"""Task-specific model profiles, safe fallback and approval binding."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tests.fake_opencode import FakeOpenCode, create_fake_app, write_service_file


@pytest.fixture()
def fake_opencode(settings, monkeypatch):
    state = FakeOpenCode()
    app = create_fake_app(state)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started and server.servers:
            break
        time.sleep(0.01)
    else:  # pragma: no cover
        pytest.fail("fake OpenCode did not start")
    port = server.servers[0].sockets[0].getsockname()[1]
    service_file = settings.runtime_root / "fake_service.json"
    service_file.parent.mkdir(parents=True, exist_ok=True)
    write_service_file(service_file, f"http://127.0.0.1:{port}")
    monkeypatch.setenv("DEVELOPEROS_OPENCODE_SERVICE_FILE", str(service_file))
    yield state, f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def exec_client(settings, fake_opencode) -> TestClient:
    from app.core.logging import reset_logging_for_tests
    from app.main import create_app

    reset_logging_for_tests()
    app = create_app(settings)
    with TestClient(app) as client:
        password = (settings.runtime_root / "secrets" / "bootstrap.txt").read_text(encoding="utf-8").split("password: ")[1].strip()
        login = client.post("/api/v1/auth/login", json={"username": "owner", "password": password})
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield client


@pytest.fixture()
def exec_project(exec_client: TestClient) -> dict:
    response = exec_client.post("/api/v1/projects", json={"name": "Model Policy"})
    assert response.status_code == 201, response.text
    return response.json()


def _put_policy(client: TestClient, task_type: str = "coding"):
    return client.put(
        f"/api/v1/opencode/model-policies/{task_type}",
        json={
            "preferred_provider_id": "fake",
            "preferred_model_id": "fake-model",
            "fallback_provider_id": "backup",
            "fallback_model_id": "backup-model",
        },
    )


def _execution(client: TestClient, project_id: str, workspace: Path, *, key: str, approval_id: str | None = None):
    body = {
        "project_id": project_id,
        "workspace_path": str(workspace),
        "prompt": "Review this local change",
        "model_task_type": "coding",
    }
    if approval_id:
        body["approval_id"] = approval_id
    return client.post("/api/v1/executions", json=body, headers={"Idempotency-Key": key})


def test_policy_crud_and_catalogue_validation(exec_client: TestClient):
    saved = _put_policy(exec_client)
    assert saved.status_code == 200, saved.text
    assert saved.json()["task_type"] == "coding"
    assert saved.json()["fallback_provider_id"] == "backup"
    assert exec_client.get("/api/v1/opencode/model-policies").json()["items"] == [saved.json()]

    partial = exec_client.put(
        "/api/v1/opencode/model-policies/review",
        json={"preferred_provider_id": "fake", "preferred_model_id": "fake-model", "fallback_provider_id": "backup"},
    )
    assert partial.status_code == 422
    unknown = exec_client.put(
        "/api/v1/opencode/model-policies/review",
        json={"preferred_provider_id": "fake", "preferred_model_id": "missing-model"},
    )
    assert unknown.status_code == 422
    deleted = exec_client.delete("/api/v1/opencode/model-policies/coding")
    assert deleted.status_code == 200
    assert exec_client.get("/api/v1/opencode/model-policies").json()["items"] == []


def test_task_model_selection_uses_approval_bound_to_resolved_model(
    exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
):
    state, _ = fake_opencode
    assert _put_policy(exec_client).status_code == 200

    waiting = _execution(exec_client, exec_project["id"], workspace, key="model-fallback-key")
    assert waiting.status_code == 428, waiting.text
    approval_id = waiting.json()["error"]["details"]["approval_id"]
    approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
    assert approval["parameters"]["model_task_type"] == "coding"
    assert approval["parameters"]["model_provider"] == "fake"
    assert approval["parameters"]["model_id"] == "fake-model"
    assert exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={}).status_code == 200

    # A current catalogue connection loss selects the configured fallback.
    state.connected_providers = ["backup"]
    changed = _execution(exec_client, exec_project["id"], workspace, key="model-fallback-key", approval_id=approval_id)
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "APPROVAL_NOT_USABLE"
    assert state.prompt_calls == 0

    # A fresh approval binds the fallback, which is selected before dispatch.
    fallback_waiting = _execution(exec_client, exec_project["id"], workspace, key="model-fallback-key-2")
    assert fallback_waiting.status_code == 428, fallback_waiting.text
    fallback_approval_id = fallback_waiting.json()["error"]["details"]["approval_id"]
    fallback_approval = exec_client.get(f"/api/v1/approvals/{fallback_approval_id}").json()
    assert fallback_approval["parameters"]["model_provider"] == "backup"
    assert fallback_approval["parameters"]["model_id"] == "backup-model"
    exec_client.post(f"/api/v1/approvals/{fallback_approval_id}/approve", json={})
    dispatched = _execution(
        exec_client, exec_project["id"], workspace, key="model-fallback-key-2", approval_id=fallback_approval_id
    )
    assert dispatched.status_code == 201, dispatched.text
    body = dispatched.json()
    session_id = body["opencode_session_id"]
    assert state.selected_models[session_id] == ("backup", "backup-model")
    assert (body["model_task_type"], body["model_provider"], body["model_id"]) == (
        "coding", "backup", "backup-model"
    )
    task = exec_client.get(f"/api/v1/tasks/{body['task_id']}").json()
    assert task["metadata"]["model_task_type"] == "coding"


def test_task_model_policy_without_usable_primary_or_fallback_creates_no_approval(
    exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
):
    state, _ = fake_opencode
    assert _put_policy(exec_client).status_code == 200
    state.connected_providers = []
    response = _execution(exec_client, exec_project["id"], workspace, key="model-unavailable-key")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "MODEL_POLICY_UNAVAILABLE"
    assert exec_client.get("/api/v1/approvals?status=PENDING").json()["total"] == 0
    assert exec_client.get("/api/v1/executions").json()["total"] == 0


def test_task_model_primary_is_selected_before_prompt_dispatch(
    exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
):
    state, _ = fake_opencode
    assert _put_policy(exec_client).status_code == 200
    waiting = _execution(exec_client, exec_project["id"], workspace, key="model-primary-key")
    assert waiting.status_code == 428, waiting.text
    approval_id = waiting.json()["error"]["details"]["approval_id"]
    exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
    response = _execution(exec_client, exec_project["id"], workspace, key="model-primary-key", approval_id=approval_id)
    assert response.status_code == 201, response.text
    execution = response.json()
    assert (execution["model_provider"], execution["model_id"]) == ("fake", "fake-model")
    assert state.selected_models[execution["opencode_session_id"]] == ("fake", "fake-model")
    row = exec_client.app.state.db.fetch_one(
        "SELECT model_task_type,model_provider,model_id FROM executions WHERE id=?",
        (execution["id"],),
    )
    assert tuple(row) == ("coding", "fake", "fake-model")


def test_inference_failure_does_not_retry_on_configured_fallback(
    exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
):
    state, _ = fake_opencode
    assert _put_policy(exec_client).status_code == 200
    state.fail_prompt_with = (503, "synthetic provider failure")
    waiting = _execution(exec_client, exec_project["id"], workspace, key="model-no-retry-key")
    assert waiting.status_code == 428
    approval_id = waiting.json()["error"]["details"]["approval_id"]
    exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
    response = _execution(exec_client, exec_project["id"], workspace, key="model-no-retry-key", approval_id=approval_id)
    assert response.status_code == 502
    assert state.prompt_calls == 0
    assert len(state.sessions) == 1
    session_id = next(iter(state.sessions))
    assert state.selected_models[session_id] == ("fake", "fake-model")


def test_agent_workflow_step_uses_approval_bound_task_model(
    exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
):
    state, _ = fake_opencode
    assert _put_policy(exec_client).status_code == 200
    created = exec_client.post(
        "/api/v1/agent/workflows",
        json={
            "project_id": exec_project["id"],
            "workspace_path": str(workspace),
            "title": "Model-aware workflow",
            "steps": [{
                "title": "Plan code change",
                "prompt": "Inspect and plan this code change",
                "agent": "plan",
                "model_task_type": "coding",
            }],
        },
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]
    assert created.json()["steps"][0]["model_task_type"] == "coding"

    waiting = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={})
    assert waiting.status_code == 200, waiting.text
    approval_id = waiting.json()["steps"][0]["approval_id"]
    approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
    assert approval["parameters"]["model_task_type"] == "coding"
    assert approval["parameters"]["model_provider"] == "fake"
    assert approval["parameters"]["model_id"] == "fake-model"
    assert exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={}).status_code == 200

    dispatched = exec_client.post(
        f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_id}
    )
    assert dispatched.status_code == 200, dispatched.text
    result = dispatched.json()
    execution_id = result["steps"][0]["execution_id"]
    execution = exec_client.get(f"/api/v1/executions/{execution_id}").json()
    assert execution["model_task_type"] == "coding"
    assert (execution["model_provider"], execution["model_id"]) == ("fake", "fake-model")
    assert state.selected_models[result["session_id"]] == ("fake", "fake-model")


def test_model_policy_write_is_laptop_only(exec_client: TestClient):
    owner = exec_client.headers["Authorization"]
    code = exec_client.post("/api/v1/pairing/code", headers={"Authorization": owner}).json()["code"]
    paired = exec_client.post(
        "/api/v1/pairing/redeem",
        json={"code": code, "device_name": "Phone", "platform": "android"},
    ).json()
    response = exec_client.put(
        "/api/v1/opencode/model-policies/coding",
        headers={"Authorization": f"Bearer {paired['token']}"},
        json={"preferred_provider_id": "fake", "preferred_model_id": "fake-model"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"
