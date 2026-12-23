"""Authenticated, laptop-only audit review exposes metadata, never details."""

from __future__ import annotations


def test_audit_review_filters_and_omits_untrusted_details(client, anon_client):
    sample = client.post("/api/v1/system/resources/samples")
    assert sample.status_code == 201, sample.text

    reviewed = client.get(
        "/api/v1/system/audit",
        params={"action": "system.resources.sample", "entity_type": "system_resource_sample"},
    )
    assert reviewed.status_code == 200, reviewed.text
    body = reviewed.json()
    assert body["total_count"] == 1
    assert body["truncated"] is False
    record = body["items"][0]
    assert record["action"] == "system.resources.sample"
    assert record["entity_id"] == str(sample.json()["id"])
    assert {"actor", "source", "created_at", "outcome"} <= set(record)
    assert "detail" not in record
    assert "password" not in reviewed.text.lower()

    empty_filter = client.get("/api/v1/system/audit", params={"action": "missing.action"})
    assert empty_filter.status_code == 200
    assert empty_filter.json()["items"] == []
    assert empty_filter.json()["total_count"] == 0

    code = client.post("/api/v1/pairing/code").json()["code"]
    paired = client.post(
        "/api/v1/pairing/redeem",
        json={"code": code, "device_name": "Audit review test", "platform": "android"},
    ).json()
    device = {"Authorization": f"Bearer {paired['token']}"}
    forbidden = client.get("/api/v1/system/audit", headers=device)
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"

    authorization = anon_client.headers.pop("Authorization", None)
    try:
        anonymous = anon_client.get("/api/v1/system/audit")
        assert anonymous.status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization
