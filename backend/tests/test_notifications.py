"""Persistent inbox API and safe event-to-notification mapping."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _emit(client: TestClient, event_type: str, **kwargs) -> int:
    return client.app.state.events.emit(
        channel="execution",
        event_type=event_type,
        execution_id=kwargs.get("execution_id", "exc_notice"),
        payload=kwargs.get("payload", {}),
    )


class TestNotifications:
    def test_failure_notification_is_persisted_without_payload_secrets(self, client: TestClient) -> None:
        _emit(
            client,
            "execution.failed",
            payload={"message": "DO_NOT_LEAK_prompt_or_secret", "code": "private-error"},
        )
        response = client.get("/api/v1/notifications")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total"] == 1
        assert body["unread_count"] == 1
        item = body["items"][0]
        assert item["category"] == "execution"
        assert item["tone"] == "danger"
        assert item["source_id"] == "exc_notice"
        assert "DO_NOT_LEAK" not in response.text
        assert "private-error" not in response.text

    def test_read_is_idempotent_and_updates_unread_count(self, client: TestClient) -> None:
        _emit(client, "execution.completed")
        item = client.get("/api/v1/notifications").json()["items"][0]
        first = client.post(f"/api/v1/notifications/{item['id']}/read")
        assert first.status_code == 200
        read_at = first.json()["read_at"]
        repeated = client.post(f"/api/v1/notifications/{item['id']}/read")
        assert repeated.json()["read_at"] == read_at
        assert client.get("/api/v1/notifications/unread-count").json() == {"unread_count": 0}

    def test_read_all_and_dismiss_persist(self, client: TestClient) -> None:
        _emit(client, "execution.failed", execution_id="exc_1")
        _emit(client, "execution.interrupted", execution_id="exc_2")
        page = client.get("/api/v1/notifications").json()
        assert page["unread_count"] == 2
        result = client.post("/api/v1/notifications/read-all")
        assert result.json() == {"updated_count": 2}
        assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 0

        notification_id = page["items"][0]["id"]
        dismissed = client.post(f"/api/v1/notifications/{notification_id}/dismiss")
        assert dismissed.status_code == 200
        assert dismissed.json()["dismissed_at"]
        visible = client.get("/api/v1/notifications").json()
        assert visible["total"] == 1

    def test_approval_creation_emits_safe_inbox_notification(self, client: TestClient) -> None:
        from app.services.approvals import ApprovalService

        service = ApprovalService(
            client.app.state.db,
            client.app.state.audit_service,
            client.app.state.events,
        )
        owner_id = client.app.state.db.fetch_one(
            "SELECT id FROM users WHERE username='owner'"
        )["id"]
        service.create(
            operation="opencode.prompt.submit",
            parameters={"prompt_sha256": "sensitive-prompt-hash"},
            reason="private reason text",
            user_id=owner_id,
        )
        body = client.get("/api/v1/notifications").json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["category"] == "approval"
        assert item["source_type"] == "approval"
        assert "private reason text" not in str(item)
        assert "sensitive-prompt-hash" not in str(item)

    def test_paused_workflow_emits_review_notice_without_reason_payload(self, client: TestClient) -> None:
        _emit(
            client,
            "agent.workflow.paused",
            payload={"workflow_id": "wf_notice", "reason": "private step details"},
        )
        response = client.get("/api/v1/notifications")
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        item = response.json()["items"][0]
        assert item["category"] == "execution"
        assert item["source_id"] == "wf_notice"
        assert "private step details" not in response.text

    def test_non_success_release_statuses_emit_review_notices(self, client: TestClient) -> None:
        _emit(
            client,
            "release.finished",
            payload={"release_id": "rel_notice", "status": "TIMED_OUT", "version": "private"},
        )
        response = client.get("/api/v1/notifications")
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        item = response.json()["items"][0]
        assert item["category"] == "release"
        assert item["source_id"] == "rel_notice"
        assert "private" not in response.text

    def test_unknown_notification_returns_not_found(self, client: TestClient) -> None:
        response = client.post("/api/v1/notifications/missing/read")
        assert response.status_code == 404
