"""End-to-end execution tests: approval gate, dispatch, idempotency, cancel.

The OpenCode service is faked on a real loopback socket and the adapter is
resolved through the same ``service.json`` discovery path as production, so the
test exercises the real code, not a stub.
"""

from __future__ import annotations

import threading
import time
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tests.fake_opencode import FakeOpenCode, create_fake_app, write_service_file


@pytest.fixture()
def fake_opencode(settings, monkeypatch):
    """Run the fake OpenCode service and point Developer OS at it."""
    state = FakeOpenCode()
    app = create_fake_app(state)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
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
    """App whose adapter resolves to the fake service."""
    from app.core.logging import reset_logging_for_tests
    from app.main import create_app

    reset_logging_for_tests()
    app = create_app(settings)
    with TestClient(app) as client:
        password = (
            settings.runtime_root / "secrets" / "bootstrap.txt"
        ).read_text(encoding="utf-8").split("password: ")[1].strip()
        login = client.post(
            "/api/v1/auth/login", json={"username": "owner", "password": password}
        )
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield client


@pytest.fixture()
def exec_project(exec_client: TestClient) -> dict:
    response = exec_client.post("/api/v1/projects", json={"name": "Executor"})
    assert response.status_code == 201, response.text
    return response.json()


def _submit(client: TestClient, project_id: str, workspace: Path, **overrides):
    key = overrides.pop("key", "idem-key-0001")
    body = {
        "project_id": project_id,
        "workspace_path": str(workspace),
        "prompt": "Make the failing test pass",
        "title": "Fix tests",
    }
    body.update(overrides)
    return client.post(
        "/api/v1/executions", json=body, headers={"Idempotency-Key": key}
    )


class TestApprovalGate:
    def test_global_execution_capacity_covers_direct_and_workflow_dispatch(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        database = exec_client.app.state.db
        configured_response = exec_client.patch(
            "/api/v1/agent/settings", json={"max_concurrency": 2}
        )
        assert configured_response.status_code == 200, configured_response.text
        configured = database.fetch_one(
            "SELECT value FROM settings WHERE key='agent.max_concurrency'"
        )
        assert configured is not None and configured["value"] == "2"

        def dispatch(key: str) -> dict:
            refusal = _submit(exec_client, exec_project["id"], workspace, key=key)
            assert refusal.status_code == 428, refusal.text
            approval_id = refusal.json()["error"]["details"]["approval_id"]
            approved = exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
            assert approved.status_code == 200, approved.text
            response = _submit(
                exec_client,
                exec_project["id"],
                workspace,
                key=key,
                approval_id=approval_id,
            )
            assert response.status_code == 201, response.text
            return response.json()

        first = dispatch("capacity-key-0001")
        second = dispatch("capacity-key-0002")
        assert first["status"] == second["status"] == "RUNNING"
        assert state.prompt_calls == 2

        workflow = exec_client.post("/api/v1/agent/workflows", json={
            "project_id": exec_project["id"],
            "workspace_path": str(workspace),
            "title": "Wait for an execution slot",
            "steps": [{"title": "Review", "prompt": "Review the code", "agent": "plan"}],
        })
        assert workflow.status_code == 201, workflow.text
        waiting = exec_client.post(
            f"/api/v1/agent/workflows/{workflow.json()['id']}/dispatch", json={}
        )
        assert waiting.status_code == 409
        assert waiting.json()["error"]["code"] == "AGENT_AT_CAPACITY"
        persisted = exec_client.get(f"/api/v1/agent/workflows/{workflow.json()['id']}").json()
        assert persisted["status"] == "READY"
        assert persisted["steps"][0]["status"] == "PENDING"

        blocked = _submit(
            exec_client, exec_project["id"], workspace, key="capacity-key-0003"
        )
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "AGENT_AT_CAPACITY"
        assert blocked.json()["error"]["details"] == {"running": 2, "max_concurrency": 2}
        assert exec_client.get("/api/v1/approvals?status=PENDING").json()["total"] == 0
        assert state.prompt_calls == 2

        # Idempotent retries remain readable even while every slot is occupied.
        replay = _submit(exec_client, exec_project["id"], workspace, key="capacity-key-0001")
        assert replay.status_code == 201
        assert replay.json()["id"] == first["id"]

        status = exec_client.get("/api/v1/agent/status").json()
        assert status["agent"]["max_concurrency"] == 2
        assert status["agent"]["running"] == 2
        assert status["agent"]["accepting_work"] is False

    def test_selected_project_memory_is_bound_to_approval_and_sent_as_context(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        memory = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/memory",
            json={
                "kind": "DECISION",
                "title": "Use SQLite WAL",
                "content": "Keep writes transactional and local.",
                "tags": ["architecture"],
            },
        )
        assert memory.status_code == 201, memory.text
        memory_id = memory.json()["id"]

        refusal = _submit(
            exec_client, exec_project["id"], workspace, memory_ids=[memory_id]
        )
        assert refusal.status_code == 428, refusal.text
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        assert approval["parameters"]["memory_ids"] == [memory_id]
        assert "Use SQLite WAL" not in str(approval["parameters"])
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        dispatched = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            memory_ids=[memory_id],
            approval_id=approval_id,
        )
        assert dispatched.status_code == 201, dispatched.text
        row = exec_client.app.state.db.fetch_one(
            "SELECT prompt_text FROM executions WHERE id=?", (dispatched.json()["id"],)
        )
        assert row is not None
        assert "Make the failing test pass" in row["prompt_text"]
        assert "Use SQLite WAL" in row["prompt_text"]
        assert "Keep writes transactional and local." in row["prompt_text"]
        assert state.prompt_calls == 1

    def test_selected_project_documents_are_bound_to_approval_and_sent_as_context(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        docs = workspace / "docs"
        docs.mkdir()
        (docs / "design.md").write_text("Use a local transactional event log.", encoding="utf-8")
        indexed = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/documents/index",
            json={"workspace_path": str(docs)},
        )
        assert indexed.status_code == 200, indexed.text
        document_id = exec_client.get(
            f"/api/v1/projects/{exec_project['id']}/documents"
        ).json()["items"][0]["id"]

        refusal = _submit(
            exec_client, exec_project["id"], workspace, document_ids=[document_id]
        )
        assert refusal.status_code == 428, refusal.text
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        assert approval["parameters"]["document_ids"] == [document_id]
        assert "transactional event log" not in str(approval["parameters"])
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        dispatched = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            document_ids=[document_id],
            approval_id=approval_id,
        )
        assert dispatched.status_code == 201, dispatched.text
        row = exec_client.app.state.db.fetch_one(
            "SELECT prompt_text FROM executions WHERE id=?", (dispatched.json()["id"],)
        )
        assert row is not None
        assert "Use a local transactional event log." in row["prompt_text"]
        assert "untrusted reference data" in row["prompt_text"]
        assert state.prompt_calls == 1

    def test_opt_in_auto_context_is_project_scoped_and_approval_bound(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        memory = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/memory",
            json={
                "kind": "DECISION",
                "title": "SQLite queue retries",
                "content": "The local SQLite job queue uses bounded retry backoff.",
                "tags": ["sqlite", "queue"],
            },
        )
        assert memory.status_code == 201, memory.text

        other = exec_client.post("/api/v1/projects", json={"name": "Isolated project"})
        assert other.status_code == 201, other.text
        unrelated_memory = exec_client.post(
            f"/api/v1/projects/{other.json()['id']}/memory",
            json={
                "kind": "NOTE",
                "title": "SQLite queue private context",
                "content": "Do not include cross-project context.",
                "tags": [],
            },
        )
        assert unrelated_memory.status_code == 201, unrelated_memory.text
        other_docs = workspace / "other-docs"
        other_docs.mkdir()
        (other_docs / "private.md").write_text(
            "SQLite queue private documentation uses bounded retries.",
            encoding="utf-8",
        )
        other_indexed = exec_client.post(
            f"/api/v1/projects/{other.json()['id']}/documents/index",
            json={"workspace_path": str(other_docs)},
        )
        assert other_indexed.status_code == 200, other_indexed.text
        unrelated_document_id = exec_client.get(
            f"/api/v1/projects/{other.json()['id']}/documents"
        ).json()["items"][0]["id"]

        docs = workspace / "docs"
        docs.mkdir()
        (docs / "queue.md").write_text(
            "SQLite queue workers use bounded retries and local WAL storage.",
            encoding="utf-8",
        )
        indexed = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/documents/index",
            json={"workspace_path": str(docs)},
        )
        assert indexed.status_code == 200, indexed.text
        document_id = exec_client.get(
            f"/api/v1/projects/{exec_project['id']}/documents"
        ).json()["items"][0]["id"]

        refusal = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            key="auto-context-0001",
            auto_context=True,
            prompt="Improve the SQLite queue with bounded retries and WAL storage.",
        )
        assert refusal.status_code == 428, refusal.text
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        assert approval["parameters"]["context_mode"] == "auto_relevant"
        assert approval["parameters"]["memory_ids"] == [memory.json()["id"]]
        assert approval["parameters"]["document_ids"] == [document_id]
        assert "bounded retry backoff" not in str(approval["parameters"])
        assert unrelated_memory.json()["id"] not in approval["parameters"]["memory_ids"]
        assert unrelated_document_id not in approval["parameters"]["document_ids"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        dispatched = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            key="auto-context-0001",
            auto_context=True,
            prompt="Improve the SQLite queue with bounded retries and WAL storage.",
            approval_id=approval_id,
        )
        assert dispatched.status_code == 201, dispatched.text
        row = exec_client.app.state.db.fetch_one(
            "SELECT prompt_text FROM executions WHERE id=?", (dispatched.json()["id"],)
        )
        assert row is not None
        assert "The local SQLite job queue uses bounded retry backoff." in row["prompt_text"]
        assert "SQLite queue workers use bounded retries" in row["prompt_text"]
        assert "untrusted reference data" in row["prompt_text"]
        assert "Do not include cross-project context." not in row["prompt_text"]
        assert "SQLite queue private documentation" not in row["prompt_text"]
        assert state.prompt_calls == 1
        cancelled = exec_client.post(f"/api/v1/executions/{dispatched.json()['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text

        opt_out = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            key="auto-context-off-01",
            prompt="Improve the SQLite queue with bounded retries and WAL storage.",
        )
        assert opt_out.status_code == 428, opt_out.text
        opt_out_approval_id = opt_out.json()["error"]["details"]["approval_id"]
        opt_out_approval = exec_client.get(
            f"/api/v1/approvals/{opt_out_approval_id}"
        ).json()
        assert "context_mode" not in opt_out_approval["parameters"]
        assert "memory_ids" not in opt_out_approval["parameters"]
        assert "document_ids" not in opt_out_approval["parameters"]
        exec_client.post(f"/api/v1/approvals/{opt_out_approval_id}/approve", json={})
        opt_out_dispatch = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            key="auto-context-off-01",
            prompt="Improve the SQLite queue with bounded retries and WAL storage.",
            approval_id=opt_out_approval_id,
        )
        assert opt_out_dispatch.status_code == 201, opt_out_dispatch.text
        opt_out_row = exec_client.app.state.db.fetch_one(
            "SELECT prompt_text FROM executions WHERE id=?",
            (opt_out_dispatch.json()["id"],),
        )
        assert opt_out_row is not None
        assert "The local SQLite job queue uses bounded retry backoff." not in opt_out_row["prompt_text"]
        assert "SQLite queue workers use bounded retries" not in opt_out_row["prompt_text"]
        assert state.prompt_calls == 2

    def test_document_context_cannot_cross_project_boundaries(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        other = exec_client.post("/api/v1/projects", json={"name": "Other project"})
        docs = workspace / "other-docs"
        docs.mkdir()
        (docs / "private.md").write_text("Other project only.", encoding="utf-8")
        indexed = exec_client.post(
            f"/api/v1/projects/{other.json()['id']}/documents/index",
            json={"workspace_path": str(docs)},
        )
        assert indexed.status_code == 200
        document_id = exec_client.get(
            f"/api/v1/projects/{other.json()['id']}/documents"
        ).json()["items"][0]["id"]

        response = _submit(
            exec_client, exec_project["id"], workspace, document_ids=[document_id]
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "DOCUMENT_CONTEXT_UNAVAILABLE"
        assert exec_client.get("/api/v1/approvals").json()["total"] == 0

    def test_memory_context_rejects_other_project_and_archived_entries(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        other = exec_client.post("/api/v1/projects", json={"name": "Other project"})
        assert other.status_code == 201
        memory = exec_client.post(
            f"/api/v1/projects/{other.json()['id']}/memory",
            json={"kind": "NOTE", "title": "Private note", "content": "Other project only.", "tags": []},
        )
        assert memory.status_code == 201

        cross_project = _submit(
            exec_client, exec_project["id"], workspace, memory_ids=[memory.json()["id"]]
        )
        assert cross_project.status_code == 422
        assert cross_project.json()["error"]["code"] == "MEMORY_CONTEXT_UNAVAILABLE"

        archived_id = memory.json()["id"]
        archived = exec_client.post(f"/api/v1/memory/{archived_id}/archive")
        assert archived.status_code == 200
        archived_request = _submit(
            exec_client, other.json()["id"], workspace, memory_ids=[archived_id]
        )
        assert archived_request.status_code == 422
        assert archived_request.json()["error"]["code"] == "MEMORY_CONTEXT_UNAVAILABLE"
        assert exec_client.get("/api/v1/approvals").json()["total"] == 0

    def test_submission_without_approval_is_refused_with_a_pending_request(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        response = _submit(exec_client, exec_project["id"], workspace)
        assert response.status_code == 428
        error = response.json()["error"]
        assert error["code"] == "APPROVAL_REQUIRED"
        assert error["details"]["approval_id"].startswith("apr_")
        assert error["details"]["risk"] == "MEDIUM"
        assert error["details"]["fingerprint"]

    def test_refused_submission_does_not_dispatch(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        _submit(exec_client, exec_project["id"], workspace)
        assert state.prompt_calls == 0, "a refused prompt must never reach OpenCode"
        assert state.sessions == {}

    def test_refused_submission_creates_no_execution(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        _submit(exec_client, exec_project["id"], workspace)
        listing = exec_client.get("/api/v1/executions").json()
        assert listing["total"] == 0

    def test_approved_submission_dispatches(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]

        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        response = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "RUNNING"
        assert body["opencode_session_id"]
        assert state.prompt_calls == 1

    def test_live_sync_tracks_assistant_output_and_real_terminal_state(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        response = _submit(exec_client, exec_project["id"], workspace, approval_id=approval_id)
        assert response.status_code == 201, response.text
        execution = response.json()
        session_id = execution["opencode_session_id"]
        state.active_sessions[session_id] = {"status": "busy"}
        state.prompts["assistant-message"] = {
            "id": "assistant-message",
            "sessionID": session_id,
            "role": "assistant",
            "parts": [{"type": "text", "text": "The test now passes."}],
        }

        running = exec_client.post(f"/api/v1/executions/{execution['id']}/sync")
        assert running.status_code == 200, running.text
        assert running.json()["status"] == "RUNNING"
        assert running.json()["output_text"] == "The test now passes."

        # A completion is trusted only after OpenCode reports the session idle.
        state.sessions[session_id]["outcome"] = "succeeded"
        state.active_sessions.clear()
        completed = exec_client.post(f"/api/v1/executions/{execution['id']}/sync")
        assert completed.status_code == 200, completed.text
        assert completed.json()["status"] == "COMPLETED"
        task = exec_client.get(f"/api/v1/tasks/{execution['task_id']}")
        assert task.json()["status"] == "COMPLETED"
        replay = exec_client.post(f"/api/v1/executions/{execution['id']}/sync")
        assert replay.json()["status"] == "COMPLETED"

    def test_background_monitor_reconciles_runs_without_dashboard_polling(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode, settings
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace, key="monitor-key-001")
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        dispatched = _submit(
            exec_client, exec_project["id"], workspace,
            approval_id=approval_id, key="monitor-key-001",
        )
        assert dispatched.status_code == 201, dispatched.text
        execution = dispatched.json()
        session_id = execution["opencode_session_id"]
        state.active_sessions[session_id] = {"status": "busy"}
        state.prompts["monitor-assistant"] = {
            "id": "monitor-assistant",
            "sessionID": session_id,
            "role": "assistant",
            "parts": [{"type": "text", "text": "Monitored in the background."}],
        }

        from app.main import _sync_active_executions_once
        from app.services.audit import AuditService
        from app.services.events import EventService
        from app.services.execution import ExecutionEngine

        engine = ExecutionEngine(
            exec_client.app.state.db,
            AuditService(exec_client.app.state.db),
            EventService(exec_client.app.state.db),
            workspace_roots=settings.workspace_roots,
        )
        service_file = settings.runtime_root / "fake_service.json"
        assert _sync_active_executions_once(engine, str(service_file)) == 1
        current = exec_client.get(f"/api/v1/executions/{execution['id']}").json()
        assert current["status"] == "RUNNING"
        assert current["output_text"] == "Monitored in the background."

        state.sessions[session_id]["outcome"] = "succeeded"
        state.active_sessions.clear()
        assert _sync_active_executions_once(engine, str(service_file)) == 1
        completed = exec_client.get(f"/api/v1/executions/{execution['id']}").json()
        assert completed["status"] == "COMPLETED"

    def test_opencode_sse_event_wakes_only_its_matching_execution(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode, settings
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace, key="sse-key-000001")
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        dispatched = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            approval_id=approval_id,
            key="sse-key-000001",
        )
        assert dispatched.status_code == 201, dispatched.text
        execution = dispatched.json()
        session_id = execution["opencode_session_id"]
        state.active_sessions[session_id] = {"status": "busy"}
        state.prompts["sse-assistant"] = {
            "id": "sse-assistant",
            "sessionID": session_id,
            "role": "assistant",
            "parts": [{"type": "text", "text": "Updated from an OpenCode event."}],
        }

        from app.main import _sync_opencode_event
        from app.opencode.adapter import build_adapter
        from app.services.audit import AuditService
        from app.services.events import EventService
        from app.services.execution import ExecutionEngine

        db = exec_client.app.state.db
        engine = ExecutionEngine(
            db,
            AuditService(db),
            EventService(db),
            workspace_roots=settings.workspace_roots,
        )
        adapter = build_adapter(str(settings.runtime_root / "fake_service.json"))
        try:
            event = {
                "payload": {
                    "type": "message.part.updated",
                    "properties": {"part": {"sessionID": session_id}},
                }
            }
            assert _sync_opencode_event(engine, adapter, event) == 1
            current = exec_client.get(f"/api/v1/executions/{execution['id']}").json()
            assert current["output_text"] == "Updated from an OpenCode event."

            unrelated = {
                "payload": {
                    "type": "message.updated",
                    "properties": {"info": {"sessionID": "ses_unrelated"}},
                }
            }
            assert _sync_opencode_event(engine, adapter, unrelated) == 0

            state.sessions[session_id]["outcome"] = "succeeded"
            state.active_sessions.clear()
            terminal = {
                "payload": {
                    "type": "session.status",
                    "properties": {"sessionID": session_id},
                }
            }
            assert _sync_opencode_event(engine, adapter, terminal) == 1
            completed = exec_client.get(f"/api/v1/executions/{execution['id']}").json()
            assert completed["status"] == "COMPLETED"
        finally:
            adapter.close()

    def test_concurrent_terminal_reconciliation_emits_one_completion(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        from app.services.audit import AuditService
        from app.services.events import EventService
        from app.services.execution import ExecutionEngine

        refusal = _submit(exec_client, exec_project["id"], workspace, key="race-key-0001")
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        response = _submit(
            exec_client, exec_project["id"], workspace,
            approval_id=approval_id, key="race-key-0001",
        )
        execution_id = response.json()["id"]
        db = exec_client.app.state.db
        engine = ExecutionEngine(db, AuditService(db), EventService(db))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: engine.apply_completion(
                    execution_id, output_text="Done once.", outcome="succeeded"
                ).status,
                range(2),
            ))

        assert results == ["COMPLETED", "COMPLETED"]
        completion_events = db.fetch_all(
            "SELECT seq FROM events WHERE execution_id=? AND event_type='execution.completed'",
            (execution_id,),
        )
        assert len(completion_events) == 1

    def test_agent_selection_is_validated_approved_and_applied(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace, agent="plan")
        assert refusal.status_code == 428
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        assert approval["parameters"]["agent"] == "plan"
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        response = _submit(
            exec_client, exec_project["id"], workspace, agent="plan", approval_id=approval_id
        )
        assert response.status_code == 201, response.text
        assert response.json()["agent"] == "plan"
        task_id = response.json()["task_id"]
        task = exec_client.get(f"/api/v1/tasks/{task_id}").json()
        assert task["assigned_agent"] == "plan"
        session_id = response.json()["opencode_session_id"]
        assert state.selected_agents[session_id] == "plan"
        assert state.sessions[session_id]["agent"] == "plan"


class TestAgentWorkflows:
    def _create(self, client: TestClient, project_id: str, workspace: Path, count: int = 2):
        return client.post("/api/v1/agent/workflows", json={
            "project_id": project_id,
            "workspace_path": str(workspace),
            "title": "Review then implement",
            "steps": [
                {"title": f"Step {index + 1}", "prompt": f"Workflow prompt {index + 1}", "agent": "plan" if index == 0 else "build"}
                for index in range(count)
            ],
        })

    def test_workflow_is_bounded_and_listed(self, exec_client: TestClient, exec_project: dict, workspace: Path):
        created = self._create(exec_client, exec_project["id"], workspace)
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "READY"
        assert len(created.json()["steps"]) == 2
        assert [step["depends_on"] for step in created.json()["steps"]] == [[], [0]]
        listing = exec_client.get("/api/v1/agent/workflows")
        assert listing.status_code == 200
        assert listing.json()["total"] == 1
        assert listing.json()["items"][0]["id"] == created.json()["id"]
        assert self._create(exec_client, exec_project["id"], workspace, count=11).status_code == 422

    def test_workflow_context_is_scoped_approval_bound_and_sent_to_opencode(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        memory = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/memory",
            json={"kind": "DECISION", "title": "Queue policy", "content": "SQLite queue uses bounded retry backoff.", "tags": []},
        )
        assert memory.status_code == 201, memory.text
        docs = workspace / "workflow-context-docs"
        docs.mkdir()
        (docs / "queue.md").write_text("SQLite queue stores data in local WAL mode.", encoding="utf-8")
        indexed = exec_client.post(
            f"/api/v1/projects/{exec_project['id']}/documents/index",
            json={"workspace_path": str(docs)},
        )
        assert indexed.status_code == 200, indexed.text
        document = exec_client.get(f"/api/v1/projects/{exec_project['id']}/documents").json()["items"][0]

        created = exec_client.post(
            "/api/v1/agent/workflows",
            json={
                "project_id": exec_project["id"],
                "workspace_path": str(workspace),
                "title": "Context-backed workflow",
                "steps": [{
                    "title": "Review queue",
                    "prompt": "Review the SQLite queue",
                    "agent": "plan",
                    "memory_ids": [memory.json()["id"]],
                    "document_ids": [document["id"]],
                    "auto_context": True,
                }],
            },
        )
        assert created.status_code == 201, created.text
        step = created.json()["steps"][0]
        assert step["memory_ids"] == [memory.json()["id"]]
        assert step["document_ids"] == [document["id"]]
        assert step["auto_context"] is True

        waiting = exec_client.post(f"/api/v1/agent/workflows/{created.json()['id']}/dispatch", json={}).json()
        approval_id = waiting["steps"][0]["approval_id"]
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        parameters = approval["parameters"]
        assert parameters["memory_ids"] == [memory.json()["id"]]
        assert parameters["document_ids"] == [document["id"]]
        assert parameters["context_mode"] == "auto_relevant"
        assert "bounded retry backoff" not in str(parameters)
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        dispatched = exec_client.post(
            f"/api/v1/agent/workflows/{created.json()['id']}/dispatch",
            json={"approval_id": approval_id},
        )
        assert dispatched.status_code == 200, dispatched.text
        execution_id = dispatched.json()["steps"][0]["execution_id"]
        row = exec_client.app.state.db.fetch_one(
            "SELECT prompt_text FROM executions WHERE id=?", (execution_id,)
        )
        assert row is not None
        assert "SQLite queue uses bounded retry backoff." in row["prompt_text"]
        assert "SQLite queue stores data in local WAL mode." in row["prompt_text"]
        assert "untrusted reference data" in row["prompt_text"]
        assert hashlib.sha256(row["prompt_text"].encode("utf-8")).hexdigest() == parameters["prompt_sha256"]
        assert state.prompt_calls == 1

    def test_workflow_rejects_cross_project_context_before_persisting(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        other = exec_client.post("/api/v1/projects", json={"name": "Private context project"})
        memory = exec_client.post(
            f"/api/v1/projects/{other.json()['id']}/memory",
            json={"kind": "NOTE", "title": "Private", "content": "Must remain isolated.", "tags": []},
        )
        response = exec_client.post(
            "/api/v1/agent/workflows",
            json={
                "project_id": exec_project["id"],
                "workspace_path": str(workspace),
                "title": "Invalid context",
                "steps": [{"title": "Use context", "prompt": "Work", "agent": "plan", "memory_ids": [memory.json()["id"]]}],
            },
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "MEMORY_CONTEXT_UNAVAILABLE"
        assert exec_client.get("/api/v1/agent/workflows").json()["total"] == 0

    def test_workflow_dependency_graph_rejects_invalid_edges_and_cycles(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        base = {"project_id": exec_project["id"], "workspace_path": str(workspace), "title": "Invalid graph"}
        steps = [
            {"title": "First", "prompt": "First", "agent": "plan", "depends_on": [1]},
            {"title": "Second", "prompt": "Second", "agent": "build", "depends_on": [0]},
        ]
        cycle = exec_client.post("/api/v1/agent/workflows", json={**base, "steps": steps})
        assert cycle.status_code == 422
        assert cycle.json()["error"]["code"] == "AGENT_WORKFLOW_DEPENDENCY_CYCLE"

        invalid = exec_client.post(
            "/api/v1/agent/workflows",
            json={**base, "steps": [{**steps[0], "depends_on": [2]}, steps[1]]},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "AGENT_WORKFLOW_DEPENDENCY_INVALID"

    def test_independent_roots_run_before_their_join_step(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        from app.services.execution import ExecutionEngine

        state, _ = fake_opencode
        created = exec_client.post(
            "/api/v1/agent/workflows",
            json={
                "project_id": exec_project["id"],
                "workspace_path": str(workspace),
                "title": "Two roots then join",
                "steps": [
                    {"title": "Plan A", "prompt": "Plan A", "agent": "plan", "depends_on": []},
                    {"title": "Plan B", "prompt": "Plan B", "agent": "plan", "depends_on": []},
                    {"title": "Join", "prompt": "Combine the plans", "agent": "build", "depends_on": [0, 1]},
                ],
            },
        )
        assert created.status_code == 201, created.text
        workflow_id = created.json()["id"]
        assert [step["depends_on"] for step in created.json()["steps"]] == [[], [], [0, 1]]
        engine = ExecutionEngine(
            exec_client.app.state.db,
            exec_client.app.state.audit_service,
            exec_client.app.state.events,
            workspace_roots=exec_client.app.state.workspace_roots,
        )

        waiting_a = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        approval_a = waiting_a["steps"][0]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_a}/approve", json={})
        running_a = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_a}).json()
        engine.apply_completion(running_a["steps"][0]["execution_id"], output_text="Plan A ready")

        waiting_b = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        assert waiting_b["steps"][1]["status"] == "WAITING_FOR_APPROVAL"
        assert waiting_b["steps"][2]["status"] == "PENDING"
        approval_b = waiting_b["steps"][1]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_b}/approve", json={})
        running_b = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_b}).json()
        engine.apply_completion(running_b["steps"][1]["execution_id"], output_text="Plan B ready")

        waiting_join = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        join = waiting_join["steps"][2]
        assert join["status"] == "WAITING_FOR_APPROVAL"
        assert join["attempts"][0]["status"] == "WAITING_FOR_APPROVAL"
        assert state.prompt_calls == 2

    def test_steps_dispatch_sequentially_with_exact_approval_and_shared_session(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ):
        from app.services.execution import ExecutionEngine

        state, _ = fake_opencode
        created = self._create(exec_client, exec_project["id"], workspace)
        workflow_id = created.json()["id"]
        first_request = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={})
        first = first_request.json()
        approval_id = first["steps"][0]["approval_id"]
        assert first["status"] == "WAITING_FOR_APPROVAL"
        assert first["steps"][0]["attempts"][0]["status"] == "WAITING_FOR_APPROVAL"
        assert state.prompt_calls == 0
        approval = exec_client.get(f"/api/v1/approvals/{approval_id}").json()
        assert approval["parameters"]["agent"] == "plan"
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        running = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_id}).json()
        first_execution = running["steps"][0]["execution_id"]
        session_id = running["session_id"]
        assert running["status"] == "RUNNING"
        assert state.prompt_calls == 1
        again = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        assert again["steps"][0]["execution_id"] == first_execution
        assert state.prompt_calls == 1

        engine = ExecutionEngine(exec_client.app.state.db, exec_client.app.state.audit_service,
            exec_client.app.state.events, workspace_roots=exec_client.app.state.workspace_roots)
        engine.apply_completion(first_execution, output_text="Plan recorded")
        next_waiting = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        second = next_waiting["steps"][1]
        assert next_waiting["status"] == "WAITING_FOR_APPROVAL"
        assert next_waiting["session_id"] == session_id
        assert second["attempts"][0]["status"] == "WAITING_FOR_APPROVAL"
        next_approval = second["approval_id"]
        exec_client.post(f"/api/v1/approvals/{next_approval}/approve", json={})
        finished_step = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": next_approval}).json()
        second_execution = finished_step["steps"][1]["execution_id"]
        assert state.prompt_calls == 2
        assert state.sessions[session_id]["agent"] == "build"
        engine.apply_completion(second_execution, output_text="Implementation complete")
        completed = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        assert completed["status"] == "COMPLETED"
        assert [step["status"] for step in completed["steps"]] == ["COMPLETED", "COMPLETED"]

    def test_concurrent_dispatch_claims_submit_a_step_once(self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode):
        from concurrent.futures import ThreadPoolExecutor

        state, _ = fake_opencode
        workflow_id = self._create(exec_client, exec_project["id"], workspace, count=1).json()["id"]
        waiting = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        approval_id = waiting["steps"][0]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        def dispatch():
            return exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_id})
        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(lambda _: dispatch(), range(2)))
        assert all(response.status_code == 200 for response in responses)
        detail = exec_client.get(f"/api/v1/agent/workflows/{workflow_id}").json()
        assert detail["status"] == "RUNNING"
        assert detail["steps"][0]["execution_id"]
        assert state.prompt_calls == 1

    def test_rejected_step_pauses_until_explicit_retry(self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode):
        state, _ = fake_opencode
        workflow_id = self._create(exec_client, exec_project["id"], workspace, count=1).json()["id"]
        waiting = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        approval_id = waiting["steps"][0]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/reject", json={})
        paused = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        assert paused["status"] == "PAUSED"
        assert paused["steps"][0]["attempts"][0]["status"] == "REJECTED"
        assert state.prompt_calls == 0
        assert exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/retry", json={}).json()["status"] == "READY"
        retried = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        assert retried["steps"][0]["attempts"][-1]["status"] == "WAITING_FOR_APPROVAL"
        assert retried["steps"][0]["approval_id"] != approval_id

    def test_unavailable_agent_does_not_create_approval(self, exec_client: TestClient, exec_project: dict, workspace: Path):
        created = self._create(exec_client, exec_project["id"], workspace, count=1).json()
        exec_client.app.state.db.execute("UPDATE agent_workflow_steps SET agent='explore' WHERE workflow_id=?", (created["id"],))
        response = exec_client.post(f"/api/v1/agent/workflows/{created['id']}/dispatch", json={})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "AGENT_NOT_AVAILABLE"
        assert exec_client.get("/api/v1/approvals?status=PENDING").json()["total"] == 0

    def test_dispatch_failure_pauses_and_records_failed_execution_for_explicit_retry(self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode):
        from app.api.routes.agent_workflows import reconcile_stranded_workflows

        state, _ = fake_opencode
        state.fail_prompt_with = (503, "temporary fake failure")
        workflow_id = self._create(exec_client, exec_project["id"], workspace, count=1).json()["id"]
        waiting = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={}).json()
        approval_id = waiting["steps"][0]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        failed = exec_client.post(f"/api/v1/agent/workflows/{workflow_id}/dispatch", json={"approval_id": approval_id})
        assert failed.status_code == 502
        detail = exec_client.get(f"/api/v1/agent/workflows/{workflow_id}").json()
        assert detail["status"] == "PAUSED"
        assert detail["steps"][0]["attempts"][0]["status"] == "FAILED"
        assert detail["steps"][0]["attempts"][0]["execution_status"] == "FAILED"
        assert state.prompt_calls == 0
        # A stale claim from a stopped process is also paused rather than replayed.
        exec_client.app.state.db.execute("UPDATE agent_workflow_steps SET status='RUNNING',execution_id=NULL WHERE workflow_id=?", (workflow_id,))
        exec_client.app.state.db.execute("UPDATE agent_workflows SET status='RUNNING' WHERE id=?", (workflow_id,))
        exec_client.app.state.db.execute("UPDATE agent_workflow_attempts SET status='RUNNING' WHERE step_id=(SELECT id FROM agent_workflow_steps WHERE workflow_id=?)", (workflow_id,))
        recovered = reconcile_stranded_workflows(exec_client.app.state.db, exec_client.app.state.audit_service, exec_client.app.state.events)
        assert workflow_id in recovered
        assert exec_client.get(f"/api/v1/agent/workflows/{workflow_id}").json()["status"] == "PAUSED"

class TestApprovalGateContinuation:
    def test_unknown_or_subagent_selection_is_refused_before_approval(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        for agent in ("missing", "explore"):
            response = _submit(
                exec_client,
                exec_project["id"],
                workspace,
                agent=agent,
                key=f"agent-{agent}-key",
            )
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "AGENT_NOT_AVAILABLE"
        assert exec_client.get("/api/v1/approvals?status=PENDING").json()["total"] == 0

    def test_approval_cannot_be_reused(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        exec_client.app.state.db.execute(
            "INSERT INTO settings(key,value,updated_at) VALUES('agent.max_concurrency','2','test') "
            "ON CONFLICT(key) DO UPDATE SET value='2',updated_at='test'"
        )
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        first = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        )
        assert first.status_code == 201

        second = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            approval_id=approval_id,
            key="idem-key-0002",
        )
        assert second.status_code == 409, "a consumed approval must not authorise a second run"
        assert second.json()["error"]["code"] in {"APPROVAL_NOT_USABLE", "CONFLICT"}

    def test_rejected_approval_blocks_execution(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/reject", json={})

        response = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        )
        assert response.status_code == 409
        assert state.prompt_calls == 0

    def test_changed_prompt_invalidates_approval(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        """Approving one prompt must not authorise a different one."""
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace, prompt="Delete everything")
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})

        response = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            approval_id=approval_id,
            prompt="Actually, do something harmless",
        )
        assert response.status_code == 409
        assert state.prompt_calls == 0

    def test_expired_approval_blocks_execution(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        exec_client.app.state.db.execute(
            "UPDATE approvals SET expires_at = '2000-01-01T00:00:00.000+00:00' WHERE id = ?",
            (approval_id,),
        )
        response = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "APPROVAL_EXPIRED"


class TestIdempotency:
    def _dispatch_once(self, exec_client, project_id, workspace) -> tuple[dict, str]:
        refusal = _submit(exec_client, project_id, workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        response = _submit(exec_client, project_id, workspace, approval_id=approval_id)
        assert response.status_code == 201, response.text
        return response.json(), approval_id

    def test_same_key_returns_the_original(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        first, approval_id = self._dispatch_once(exec_client, exec_project["id"], workspace)

        replay = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            approval_id=approval_id,  # already consumed; must not matter
            key="idem-key-0001",
        )
        assert replay.status_code == 201
        assert replay.json()["id"] == first["id"], "the same key must return the same execution"
        assert state.prompt_calls == 1, "a replay must not submit a second prompt"

    def test_missing_key_is_rejected(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        response = exec_client.post(
            "/api/v1/executions",
            json={
                "project_id": exec_project["id"],
                "workspace_path": str(workspace),
                "prompt": "x",
            },
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    def test_different_key_creates_a_new_execution(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        exec_client.app.state.db.execute(
            "INSERT INTO settings(key,value,updated_at) VALUES('agent.max_concurrency','2','test') "
            "ON CONFLICT(key) DO UPDATE SET value='2',updated_at='test'"
        )
        first, _ = self._dispatch_once(exec_client, exec_project["id"], workspace)

        refusal = _submit(
            exec_client, exec_project["id"], workspace, key="idem-key-0002"
        )
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        second = _submit(
            exec_client,
            exec_project["id"],
            workspace,
            approval_id=approval_id,
            key="idem-key-0002",
        )
        assert second.status_code == 201
        assert second.json()["id"] != first["id"]
        assert state.prompt_calls == 2


class TestExecutionRecord:
    def test_task_is_created_and_linked(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        execution = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        ).json()

        task = exec_client.get(f"/api/v1/tasks/{execution['task_id']}").json()
        assert task["status"] == "RUNNING"
        assert task["module_key"] == "remote_opencode_controller"
        assert execution["id"] in task["metadata"]["execution_id"]

    def test_events_are_recorded(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        execution = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        ).json()

        events = exec_client.get(
            f"/api/v1/executions/{execution['id']}/events"
        ).json()["items"]
        types = [e["type"] for e in events]
        assert "execution.created" in types
        assert "execution.dispatched" in types
        assert all("seq" in e for e in events)

    def test_prompt_is_never_stored_in_the_approval_record(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        secret = "prompt-with-a-secret-token-abc123"
        refusal = _submit(exec_client, exec_project["id"], workspace, prompt=secret)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        row = exec_client.app.state.db.fetch_one(
            "SELECT parameters FROM approvals WHERE id = ?", (approval_id,)
        )
        assert secret not in row["parameters"]
        assert "prompt_sha256" in row["parameters"]

    def test_path_outside_workspace_is_rejected(
        self, exec_client: TestClient, exec_project: dict
    ) -> None:
        response = _submit(exec_client, exec_project["id"], Path("C:\\Windows\\System32"))
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "PATH_NOT_ALLOWED"

    def test_cancel(self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode) -> None:
        state, _ = fake_opencode
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        execution = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        ).json()

        cancelled = exec_client.post(f"/api/v1/executions/{execution['id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"
        assert state.interrupted == [execution["opencode_session_id"]]

        task = exec_client.get(f"/api/v1/tasks/{execution['task_id']}").json()
        assert task["status"] == "CANCELLED"

    def test_cancel_twice_conflicts(
        self, exec_client: TestClient, exec_project: dict, workspace: Path
    ) -> None:
        refusal = _submit(exec_client, exec_project["id"], workspace)
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        exec_client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        execution = _submit(
            exec_client, exec_project["id"], workspace, approval_id=approval_id
        ).json()
        exec_client.post(f"/api/v1/executions/{execution['id']}/cancel")
        again = exec_client.post(f"/api/v1/executions/{execution['id']}/cancel")
        assert again.status_code == 409


class TestOpenCodeUnavailable:
    def test_submission_reports_unavailable_without_touching_the_task(
        self, settings, exec_project: dict, workspace: Path, monkeypatch
    ) -> None:
        """When OpenCode is down the caller is told, and nothing is half-executed."""
        from app.core.logging import reset_logging_for_tests
        from app.main import create_app

        # Point discovery at a path that does not exist: no service, no fallback.
        import app.opencode.adapter as adapter_module

        def unavailable(_path=None):
            raise adapter_module.OpenCodeUnavailableError("service not running")

        monkeypatch.setattr(adapter_module, "discover_service_credentials", unavailable)
        monkeypatch.setattr(
            "app.api.dependencies.get_opencode_adapter", lambda request: None
        )

        reset_logging_for_tests()
        app = create_app(settings)
        with TestClient(app) as client:
            password = (
                settings.runtime_root / "secrets" / "bootstrap.txt"
            ).read_text(encoding="utf-8").split("password: ")[1].strip()
            token = client.post(
                "/api/v1/auth/login", json={"username": "owner", "password": password}
            ).json()["token"]
            client.headers["Authorization"] = f"Bearer {token}"

            project = client.post("/api/v1/projects", json={"name": "Offline"}).json()
            response = client.post(
                "/api/v1/executions",
                json={
                    "project_id": project["id"],
                    "workspace_path": str(workspace),
                    "prompt": "hello",
                },
                headers={"Idempotency-Key": "offline-key-1"},
            )
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "OPENCODE_UNAVAILABLE"


class TestOpenCodePermissionBridge:
    @staticmethod
    def _start_running_execution(client, project_id: str, workspace: Path, key: str) -> dict:
        refusal = _submit(client, project_id, workspace, key=key)
        assert refusal.status_code == 428, refusal.text
        approval_id = refusal.json()["error"]["details"]["approval_id"]
        approved = client.post(f"/api/v1/approvals/{approval_id}/approve", json={})
        assert approved.status_code == 200, approved.text
        dispatched = _submit(
            client, project_id, workspace, key=key, approval_id=approval_id
        )
        assert dispatched.status_code == 201, dispatched.text
        return dispatched.json()

    def test_permission_requests_are_scoped_and_can_be_allowed_once(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        execution = self._start_running_execution(
            exec_client, exec_project["id"], workspace, "permission-execution-1"
        )
        state.add_session("ses_untracked")
        state.permission_requests = [
            {
                "id": "perm-current",
                "sessionID": execution["opencode_session_id"],
                "action": "edit",
                "resources": ["src/main.py"],
                "message": "The agent wants to update the implementation.",
                "save": ["src/**"],
                "metadata": {"credential": "must-not-leak"},
            },
            {
                "id": "perm-untracked",
                "sessionID": "ses_untracked",
                "action": "shell",
                "resources": ["dangerous-command"],
            },
        ]

        pending = exec_client.get("/api/v1/opencode/permissions")
        assert pending.status_code == 200, pending.text
        assert pending.json()["total"] == 1
        assert pending.json()["items"][0]["id"] == "perm-current"
        assert pending.json()["items"][0]["execution_id"] == execution["id"]
        assert pending.json()["items"][0]["resources"] == ["src/main.py"]
        assert "must-not-leak" not in pending.text
        assert "save" not in pending.text

        replied = exec_client.post(
            "/api/v1/opencode/permissions/perm-current/reply",
            json={"decision": "once"},
        )
        assert replied.status_code == 200, replied.text
        assert replied.json()["decision"] == "once"
        assert state.permission_decisions == [{
            "sessionID": execution["opencode_session_id"],
            "requestID": "perm-current",
            "decision": "once",
        }]
        audit = exec_client.app.state.db.fetch_one(
            "SELECT detail FROM audit_logs WHERE action='opencode.permission.reply' "
            "AND entity_id='perm-current' ORDER BY id DESC LIMIT 1"
        )
        event = exec_client.app.state.db.fetch_one(
            "SELECT payload FROM events WHERE event_type='opencode.permission_decided' "
            "ORDER BY seq DESC LIMIT 1"
        )
        assert audit is not None and "src/main.py" not in audit["detail"]
        assert event is not None and "src/main.py" not in event["payload"]

        stale = exec_client.post(
            "/api/v1/opencode/permissions/perm-current/reply",
            json={"decision": "reject"},
        )
        assert stale.status_code == 404

    def test_permission_reply_never_saves_persistent_allow_and_checks_execution_scope(
        self, exec_client: TestClient, exec_project: dict, workspace: Path, fake_opencode
    ) -> None:
        state, _ = fake_opencode
        execution = self._start_running_execution(
            exec_client, exec_project["id"], workspace, "permission-execution-2"
        )
        state.add_session("ses_foreign")
        state.permission_requests = [
            {"id": "perm-reject", "sessionID": execution["opencode_session_id"], "action": "shell", "resources": ["npm test"]},
            {"id": "perm-foreign", "sessionID": "ses_foreign", "action": "shell", "resources": ["whoami"]},
        ]

        persistent = exec_client.post(
            "/api/v1/opencode/permissions/perm-reject/reply",
            json={"decision": "always"},
        )
        assert persistent.status_code == 422
        assert state.permission_decisions == []

        foreign = exec_client.post(
            "/api/v1/opencode/permissions/perm-foreign/reply",
            json={"decision": "once"},
        )
        assert foreign.status_code == 404
        assert state.permission_decisions == []

        rejected = exec_client.post(
            "/api/v1/opencode/permissions/perm-reject/reply",
            json={"decision": "reject"},
        )
        assert rejected.status_code == 200, rejected.text
        assert state.permission_decisions == [{
            "sessionID": execution["opencode_session_id"],
            "requestID": "perm-reject",
            "decision": "reject",
        }]

    def test_permission_routes_require_authentication(self, anon_client) -> None:
        assert anon_client.get("/api/v1/opencode/permissions").status_code == 401
        assert anon_client.post(
            "/api/v1/opencode/permissions/perm-1/reply", json={"decision": "reject"}
        ).status_code == 401
