"""The system error feed exposes state metadata, never raw failure content."""

from __future__ import annotations


def test_system_error_feed_reports_failures_without_raw_messages(client, project):
    task = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Sensitive task title"},
    ).json()
    for task_status in ("QUEUED", "RUNNING"):
        moved = client.post(
            f"/api/v1/tasks/{task['id']}/transition",
            json={"status": task_status},
        )
        assert moved.status_code == 200, moved.text
    failed = client.post(
        f"/api/v1/tasks/{task['id']}/transition",
        json={
            "status": "INTERRUPTED",
            "error_code": "PRIVATE_FAILURE_CODE",
            "error_message": "Bearer do-not-leak-this-secret",
        },
    )
    assert failed.status_code == 200, failed.text

    response = client.get("/api/v1/system/errors")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["total_count"] == 1
    assert report["truncated"] is False
    match = next(item for item in report["items"] if item["id"] == task["id"])
    assert match["kind"] == "task"
    assert match["status"] == "INTERRUPTED"
    assert "error_message" not in match
    assert "error_code" not in match
    assert "Sensitive task title" not in response.text
    assert "do-not-leak-this-secret" not in response.text

    open_feed = client.get("/api/v1/system/errors?unacknowledged_only=true")
    assert open_feed.status_code == 200
    assert open_feed.json()["total_count"] == 1
    assert any(item["id"] == task["id"] for item in open_feed.json()["items"])

    acknowledged = client.post(f"/api/v1/system/errors/task/{task['id']}/acknowledge")
    assert acknowledged.status_code == 200, acknowledged.text
    ack = acknowledged.json()
    assert ack["source_kind"] == "task"
    assert ack["source_id"] == task["id"]
    assert ack["failure_at"]
    assert ack["created"] is True
    assert ack["acknowledged_at"]

    repeated = client.post(f"/api/v1/system/errors/task/{task['id']}/acknowledge")
    assert repeated.status_code == 200
    assert repeated.json()["created"] is False
    assert repeated.json()["acknowledged_at"] == ack["acknowledged_at"]

    system_events = client.get("/api/v1/events?channel=system").json()["items"]
    acknowledgement_events = [event for event in system_events if event["type"] == "system.error.acknowledged"]
    assert len(acknowledgement_events) == 1
    assert acknowledgement_events[0]["payload"] == {
        "source_kind": "task",
        "source_id": task["id"],
        "status": "INTERRUPTED",
        "failure_at": ack["failure_at"],
    }
    audit_rows = client.app.state.db.fetch_all(
        "SELECT actor,entity_type,entity_id FROM audit_logs WHERE action='system.error.acknowledge'"
    )
    assert len(audit_rows) == 1
    assert audit_rows[0]["entity_type"] == "task"
    assert audit_rows[0]["entity_id"] == task["id"]

    # A human retry can interrupt the same task again. The new occurrence must
    # surface for review even though its task ID was acknowledged previously.
    for status in ("QUEUED", "RUNNING", "INTERRUPTED"):
        retried = client.post(
            f"/api/v1/tasks/{task['id']}/transition",
            json={"status": status},
        )
        assert retried.status_code == 200, retried.text
    reopened = client.get("/api/v1/system/errors?unacknowledged_only=true")
    assert any(item["id"] == task["id"] for item in reopened.json()["items"])
    second_ack = client.post(f"/api/v1/system/errors/task/{task['id']}/acknowledge")
    assert second_ack.status_code == 200
    assert second_ack.json()["created"] is True
    assert second_ack.json()["failure_at"] != ack["failure_at"]

    after = client.get("/api/v1/system/errors")
    after_match = next(item for item in after.json()["items"] if item["id"] == task["id"])
    assert after_match["acknowledged_at"] == second_ack.json()["acknowledged_at"]
    assert "do-not-leak-this-secret" not in after.text
    unacknowledged = client.get("/api/v1/system/errors?unacknowledged_only=true")
    assert unacknowledged.json()["total_count"] == 0
    assert all(item["id"] != task["id"] for item in unacknowledged.json()["items"])
    final_events = client.get("/api/v1/events?channel=system").json()["items"]
    assert sum(event["type"] == "system.error.acknowledged" for event in final_events) == 2
    final_audit = client.app.state.db.fetch_one(
        "SELECT COUNT(*) AS n FROM audit_logs WHERE action='system.error.acknowledge'"
    )
    assert int(final_audit["n"]) == 2


def test_system_error_acknowledgement_requires_current_failure(client):
    missing = client.post("/api/v1/system/errors/task/task_missing/acknowledge")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "SYSTEM_ERROR_NOT_FOUND"


def test_system_error_feed_reports_exact_count_when_truncated(client, project):
    for title in ("First failure", "Second failure"):
        task = client.post(
            f"/api/v1/tasks?project_id={project['id']}",
            json={"title": title},
        ).json()
        for status in ("QUEUED", "RUNNING", "FAILED"):
            response = client.post(
                f"/api/v1/tasks/{task['id']}/transition",
                json={"status": status},
            )
            assert response.status_code == 200, response.text

    response = client.get("/api/v1/system/errors?limit=1")
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1
    assert response.json()["total_count"] == 2
    assert response.json()["truncated"] is True
