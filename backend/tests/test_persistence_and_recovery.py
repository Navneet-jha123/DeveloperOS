"""Persistence, restart and recovery tests.

These deliberately tear the application down and build it again against the same
runtime directory, which is the closest thing to "laptop restarted" that a test
can do cheaply.

Each restart logs in as the owner, because the API is authenticated. Logging in
again also proves the account and its password hash survive the restart.
"""

from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import reset_logging_for_tests
from app.main import create_app


@contextmanager
def _restart(settings: Settings) -> Iterator[TestClient]:
    """Start the app against an existing runtime directory, authenticated."""
    reset_logging_for_tests()
    app = create_app(settings)
    with TestClient(app) as client:
        # The bootstrap file persists across restarts; re-reading it proves the
        # owner account and its hash survived rather than being recreated.
        password = (
            settings.runtime_root / "secrets" / "bootstrap.txt"
        ).read_text(encoding="utf-8").split("password: ")[1].strip()
        response = client.post(
            "/api/v1/auth/login", json={"username": "owner", "password": password}
        )
        assert response.status_code == 200, response.text
        client.headers["Authorization"] = f"Bearer {response.json()['token']}"
        yield client


def test_data_survives_application_restart(settings) -> None:
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Persisted"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Keep me"}
        ).json()
        first.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": "QUEUED"})

    with _restart(settings) as second:
        fetched = second.get(f"/api/v1/projects/{project['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["name"] == "Persisted"

        fetched_task = second.get(f"/api/v1/tasks/{task['id']}")
        assert fetched_task.status_code == 200
        assert fetched_task.json()["status"] == "QUEUED"

        events = second.get(f"/api/v1/tasks/{task['id']}/events").json()
        assert [e["event_type"] for e in events] == ["CREATED", "STATUS_CHANGED"]


def test_running_task_is_marked_interrupted_on_restart(settings) -> None:
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Crashy"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "In flight"}
        ).json()
        for target in ("QUEUED", "RUNNING"):
            first.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": target})
        assert first.get(f"/api/v1/tasks/{task['id']}").json()["status"] == "RUNNING"

    with _restart(settings) as second:
        body = second.get(f"/api/v1/tasks/{task['id']}").json()
        assert body["status"] == "INTERRUPTED"
        assert body["error_code"] == "PROCESS_INTERRUPTED"
        assert body["attempts"] == 1, "the task must not be re-executed"
        notices = second.get("/api/v1/notifications?unread_only=true").json()["items"]
        notice = next(item for item in notices if item["source_id"] == task["id"])
        assert notice["category"] == "task"
        assert notice["tone"] == "warn"
        assert "PROCESS_INTERRUPTED" not in notice["body"]

        events = second.get(f"/api/v1/tasks/{task['id']}/events").json()
        last = events[-1]
        assert last["event_type"] == "RECONCILED"
        assert last["from_status"] == "RUNNING"
        assert last["to_status"] == "INTERRUPTED"
        assert last["payload"]["action"] == "not_retried"


def test_dispatching_task_is_also_interrupted(settings) -> None:
    """A task stuck in DISPATCHED (prompt may be in flight) is never auto-retried."""
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Dispatch"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "In transit"}
        ).json()
        for target in ("QUEUED", "DISPATCHED"):
            response = first.post(
                f"/api/v1/tasks/{task['id']}/transition", json={"status": target}
            )
            assert response.status_code == 200, response.text

    with _restart(settings) as second:
        body = second.get(f"/api/v1/tasks/{task['id']}").json()
        assert body["status"] == "INTERRUPTED"
        assert body["attempts"] == 0, "a dispatch is not a completed attempt"


def test_interrupted_task_can_be_requeued_deliberately(settings) -> None:
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Retry"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Retry me"}
        ).json()
        for target in ("QUEUED", "RUNNING"):
            first.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": target})

    with _restart(settings) as second:
        assert second.get(f"/api/v1/tasks/{task['id']}").json()["status"] == "INTERRUPTED"
        response = second.post(
            f"/api/v1/tasks/{task['id']}/transition",
            json={"status": "QUEUED", "actor": "user"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "QUEUED"
        assert body["error_code"] is None, "stale error context is cleared on re-queue"


def test_reconciliation_is_logged_in_the_audit_trail(settings) -> None:
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Audit"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Audit me"}
        ).json()
        for target in ("QUEUED", "RUNNING"):
            first.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": target})

    with _restart(settings) as second:
        row = second.app.state.db.fetch_one(
            "SELECT * FROM audit_logs WHERE action = 'task.reconcile'"
        )
        assert row is not None
        assert row["actor"] == "system"
        assert task["id"] in row["detail"]


def test_idle_restart_touches_nothing(settings) -> None:
    with _restart(settings) as first:
        project = first.post("/api/v1/projects", json={"name": "Idle"}).json()
        task = first.post(
            "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Idle task"}
        ).json()

    with _restart(settings) as second:
        assert second.get(f"/api/v1/tasks/{task['id']}").json()["status"] == "CREATED"
        row = second.app.state.db.fetch_one(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE action = 'task.reconcile'"
        )
        assert int(row["n"]) == 0
