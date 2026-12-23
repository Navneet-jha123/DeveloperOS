"""Invalid input and error-handling tests.

Every error must come back in the same envelope:
``{"error": {"code": ..., "message": ..., "details": ...}}``.
"""

from __future__ import annotations


def test_unknown_route_uses_error_envelope(client) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "ROUTE_NOT_FOUND"
    assert "message" in body["error"]


def test_wrong_method_uses_error_envelope(client) -> None:
    response = client.delete("/api/v1/projects")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


def test_malformed_json_is_rejected(client) -> None:
    response = client.post(
        "/api/v1/projects",
        content="{not json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_missing_required_field_reports_field_name(client) -> None:
    response = client.post("/api/v1/projects", json={"description": "no name"})
    assert response.status_code == 422
    errors = response.json()["error"]["details"]
    assert any(error["field"] == "name" for error in errors)


def test_overlong_text_is_rejected(client) -> None:
    response = client.post("/api/v1/projects", json={"name": "x" * 200})
    assert response.status_code == 422


def test_invalid_enum_value_is_rejected(client, project) -> None:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Bad priority", "priority": "URGENT"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unknown_task_status_filter_is_rejected(client) -> None:
    response = client.get("/api/v1/tasks", params={"status": "SLEEPING"})
    assert response.status_code == 422


def test_pagination_bounds_are_enforced(client) -> None:
    assert client.get("/api/v1/projects", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/projects", params={"limit": 5000}).status_code == 422
    assert client.get("/api/v1/projects", params={"offset": -1}).status_code == 422


def test_unexpected_error_is_wrapped(settings, monkeypatch) -> None:
    """An unhandled exception must become a 500 with the standard envelope.

    ``raise_server_exceptions=False`` is required because the test client
    otherwise re-raises the original exception instead of returning the
    response that the server already produced.
    """
    from fastapi.testclient import TestClient

    from app.core.logging import reset_logging_for_tests
    from app.main import create_app
    from app.services.projects import ProjectService

    def explode(self, *args, **kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(ProjectService, "list", explode)
    reset_logging_for_tests()
    app = create_app(settings)
    with TestClient(app, raise_server_exceptions=False) as tolerant:
        # Log in first: the route now rejects anonymous callers before it ever
        # reaches the service, so an unauthenticated request would prove nothing.
        password = (
            settings.runtime_root / "secrets" / "bootstrap.txt"
        ).read_text(encoding="utf-8").split("password: ")[1].strip()
        login = tolerant.post(
            "/api/v1/auth/login", json={"username": "owner", "password": password}
        )
        assert login.status_code == 200, login.text
        response = tolerant.get(
            "/api/v1/projects",
            headers={"Authorization": f"Bearer {login.json()['token']}"},
        )

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "simulated failure" not in body["error"]["message"], "internals must not leak"


def test_audit_log_records_significant_actions(client, project) -> None:
    client.post("/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Audited"})
    db = client.app.state.db
    rows = db.fetch_all("SELECT action FROM audit_logs ORDER BY id")
    actions = {row["action"] for row in rows}
    assert "project.create" in actions
    assert "task.create" in actions
