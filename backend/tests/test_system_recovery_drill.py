"""Owner-only, non-destructive M11 recovery drill coverage."""

from __future__ import annotations

from fastapi.testclient import TestClient


DRILL = "/api/v1/system/recovery/drill"


def test_recovery_drill_requires_authentication(anon_client: TestClient) -> None:
    response = anon_client.post(DRILL, json={"confirm": "RUN DRILL"})
    assert response.status_code == 401


def test_recovery_drill_requires_exact_confirmation(client: TestClient) -> None:
    response = client.post(DRILL, json={"confirm": "yes"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert client.get("/api/v1/backups").json()["total"] == 0


def test_recovery_drill_is_laptop_only(client: TestClient, auth_headers: dict) -> None:
    code = client.post("/api/v1/pairing/code", headers=auth_headers).json()["code"]
    paired = client.post(
        "/api/v1/pairing/redeem",
        json={"code": code, "device_name": "Phone", "platform": "android"},
    ).json()
    device = {"Authorization": f"Bearer {paired['token']}"}

    response = client.post(DRILL, json={"confirm": "RUN DRILL"}, headers=device)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"
    assert client.get("/api/v1/backups", headers=auth_headers).json()["total"] == 0


def test_recovery_drill_creates_a_verified_snapshot_without_replacing_live_db(
    client: TestClient,
) -> None:
    response = client.post(DRILL, json={"confirm": "RUN DRILL"})
    assert response.status_code == 201, response.text
    result = response.json()

    assert result["status"] == "PASS"
    assert result["backup"]["status"] == "VERIFIED"
    assert result["backup"]["integrity_check"] == "ok"
    assert result["backup"]["restore_verified"] is True
    assert result["live_database_replaced"] is False
    assert result["interrupted_operations"] == {
        "tasks": 0,
        "executions": 0,
        "paused_workflows": 0,
    }
    assert all(check["status"] == "PASS" for check in result["checks"])
    assert "filename" not in result["backup"]
    backups = client.get("/api/v1/backups").json()["items"]
    assert any(item["id"] == result["backup"]["id"] for item in backups)

    audit = client.get("/api/v1/system/audit?action=backup.create").json()["items"]
    assert any(item["entity_id"] == result["backup"]["id"] for item in audit)
