"""Approval lifecycle: binding, expiry, single use, and no-execution-on-reject."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def approval(client: TestClient, auth_headers: dict) -> dict:
    """Create an approval for a filesystem write via the service layer.

    There is deliberately no "create arbitrary approval" endpoint: approvals are
    created as a side effect of a refused operation. This fixture goes through the
    service, which is what the execution endpoint does.
    """
    from app.services.approvals import ApprovalService

    service = ApprovalService(
        client.app.state.db, client.app.state.audit_service
    )
    record = service.create(
        operation="filesystem.write",
        parameters={"path": "C:\\work\\a.txt", "content_sha256": "abc"},
        reason="unit test",
        user_id="owner-test",
    )
    return {"id": record.id, "fingerprint": record.fingerprint}


class TestApprovalLifecycle:
    def test_created_pending_with_binding(self, approval: dict) -> None:
        assert approval["id"].startswith("apr_")
        assert len(approval["fingerprint"]) == 64

    def test_list_filters_by_status(self, client: TestClient, auth_headers: dict, approval: dict) -> None:
        pending = client.get(
            "/api/v1/approvals", params={"status": "PENDING"}, headers=auth_headers
        ).json()
        assert pending["total"] == 1
        assert pending["items"][0]["operation"] == "filesystem.write"

        approved = client.get(
            "/api/v1/approvals", params={"status": "APPROVED"}, headers=auth_headers
        ).json()
        assert approved["total"] == 0

    def test_approve(self, client: TestClient, auth_headers: dict, approval: dict) -> None:
        response = client.post(
            f"/api/v1/approvals/{approval['id']}/approve",
            json={"note": "looks fine"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "APPROVED"
        assert body["decision_note"] == "looks fine"
        assert body["consumed_at"] is None

    def test_reject_blocks_consumption(
        self, client: TestClient, auth_headers: dict, approval: dict
    ) -> None:
        client.post(
            f"/api/v1/approvals/{approval['id']}/reject", json={}, headers=auth_headers
        )
        from app.services.approvals import ApprovalNotUsableError, ApprovalService

        service = ApprovalService(client.app.state.db, client.app.state.audit_service)
        with pytest.raises(ApprovalNotUsableError):
            service.consume(approval["id"], approval["fingerprint"])

    def test_cannot_approve_twice(
        self, client: TestClient, auth_headers: dict, approval: dict
    ) -> None:
        client.post(f"/api/v1/approvals/{approval['id']}/approve", json={}, headers=auth_headers)
        again = client.post(
            f"/api/v1/approvals/{approval['id']}/approve", json={}, headers=auth_headers
        )
        assert again.status_code == 409

    def test_unknown_approval_is_404(self, client: TestClient, auth_headers: dict) -> None:
        response = client.get("/api/v1/approvals/apr_missing", headers=auth_headers)
        assert response.status_code == 404


class TestApprovalConsumption:
    def _service(self, client: TestClient):
        from app.services.approvals import ApprovalService

        return ApprovalService(client.app.state.db, client.app.state.audit_service)

    def test_consume_marks_used(self, client: TestClient, approval: dict) -> None:
        service = self._service(client)
        service.approve(approval["id"])
        consumed = service.consume(approval["id"], approval["fingerprint"])
        assert consumed.consumed_at is not None

    def test_double_consumption_rejected(self, client: TestClient, approval: dict) -> None:
        from app.services.approvals import ApprovalNotUsableError

        service = self._service(client)
        service.approve(approval["id"])
        service.consume(approval["id"], approval["fingerprint"])
        with pytest.raises(ApprovalNotUsableError):
            service.consume(approval["id"], approval["fingerprint"])

    def test_fingerprint_mismatch_rejected(self, client: TestClient, approval: dict) -> None:
        from app.services.approvals import ApprovalNotUsableError

        service = self._service(client)
        service.approve(approval["id"])
        with pytest.raises(ApprovalNotUsableError):
            service.consume(approval["id"], "0" * 64)

    def test_unapproved_cannot_be_consumed(self, client: TestClient, approval: dict) -> None:
        from app.services.approvals import ApprovalNotUsableError

        with pytest.raises(ApprovalNotUsableError):
            self._service(client).consume(approval["id"], approval["fingerprint"])

    def test_expired_approval_cannot_be_approved(
        self, client: TestClient, approval: dict
    ) -> None:
        from app.services.approvals import ApprovalExpiredError

        client.app.state.db.execute(
            "UPDATE approvals SET expires_at = '2000-01-01T00:00:00.000+00:00' WHERE id = ?",
            (approval["id"],),
        )
        with pytest.raises(ApprovalExpiredError):
            self._service(client).approve(approval["id"])

    def test_expiry_sweep(self, client: TestClient, approval: dict) -> None:
        client.app.state.db.execute(
            "UPDATE approvals SET expires_at = '2000-01-01T00:00:00.000+00:00' WHERE id = ?",
            (approval["id"],),
        )
        assert self._service(client).expire_pending() == 1
        row = client.app.state.db.fetch_one(
            "SELECT status FROM approvals WHERE id = ?", (approval["id"],)
        )
        assert row["status"] == "EXPIRED"

    def test_duplicate_request_returns_existing(self, client: TestClient) -> None:
        """Two identical pending requests must not stack up in the queue."""
        service = self._service(client)
        params = {"path": "C:\\same.txt"}
        first = service.create(operation="filesystem.write", parameters=params, user_id="u")
        second = service.create(operation="filesystem.write", parameters=params, user_id="u")
        assert first.id == second.id

    def test_different_parameters_create_separate_approvals(
        self, client: TestClient
    ) -> None:
        service = self._service(client)
        first = service.create(
            operation="filesystem.write", parameters={"path": "C:\\a.txt"}, user_id="u"
        )
        second = service.create(
            operation="filesystem.write", parameters={"path": "C:\\b.txt"}, user_id="u"
        )
        assert first.id != second.id
        assert first.fingerprint != second.fingerprint

    def test_cancel(self, client: TestClient, auth_headers: dict, approval: dict) -> None:
        response = client.post(
            f"/api/v1/approvals/{approval['id']}/cancel", json={}, headers=auth_headers
        )
        assert response.status_code == 200
        assert response.json()["status"] == "CANCELLED"
        assert response.json()["cancelled_at"] is not None
        # A cancelled approval cannot be approved afterwards.
        blocked = client.post(
            f"/api/v1/approvals/{approval['id']}/approve", json={}, headers=auth_headers
        )
        assert blocked.status_code == 409
