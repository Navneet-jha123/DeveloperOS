"""Local calendar API validation, isolation and lifecycle checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def _event_payload(*, title="Planning block", project_id=None, start=None, end=None):
    start = start or datetime.now(UTC) + timedelta(hours=2)
    end = end or start + timedelta(minutes=45)
    return {
        "title": title,
        "description": "A locally scheduled planning block.",
        "starts_at": start.isoformat(),
        "ends_at": end.isoformat(),
        "timezone_name": "Asia/Kolkata",
        "project_id": project_id,
    }


def test_calendar_event_create_edit_range_filter_and_project_scope(client, project):
    other = client.post("/api/v1/projects", json={"name": "Calendar isolation"}).json()
    now = datetime.now(UTC)
    start = now + timedelta(days=2)
    event = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(project_id=project["id"], start=start, end=start + timedelta(hours=1)),
    )
    assert event.status_code == 201, event.text
    created = event.json()
    assert created["project_name"] == project["name"]
    assert created["timezone_name"] == "Asia/Kolkata"
    assert created["status"] == "SCHEDULED"

    start_range = (start - timedelta(minutes=5)).isoformat()
    end_range = (start + timedelta(minutes=5)).isoformat()
    listed = client.get(
        "/api/v1/calendar/events",
        params={"start": start_range, "end": end_range, "project_id": project["id"]},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == created["id"]
    isolated = client.get(
        "/api/v1/calendar/events",
        params={"start": start_range, "end": end_range, "project_id": other["id"]},
    )
    assert isolated.status_code == 200
    assert isolated.json()["items"] == []

    moved_start = start + timedelta(minutes=30)
    updated = client.patch(
        f"/api/v1/calendar/events/{created['id']}",
        json={"title": "Revised planning block", "starts_at": moved_start.isoformat()},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Revised planning block"
    assert updated.json()["starts_at"] == moved_start.isoformat(timespec="milliseconds")
    assert updated.json()["ends_at"] == (start + timedelta(hours=1)).isoformat(timespec="milliseconds")


def test_calendar_requires_aware_valid_timestamps_and_rejects_bad_ranges(client):
    naive = client.post(
        "/api/v1/calendar/events",
        json={"title": "Naive", "starts_at": "2026-12-13T12:00:00", "ends_at": "2026-12-13T13:00:00"},
    )
    assert naive.status_code == 422

    blank_title = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(title="   "),
    )
    assert blank_title.status_code == 422

    now = datetime.now(UTC)
    invalid_order = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(start=now + timedelta(hours=1), end=now),
    )
    assert invalid_order.status_code == 422

    submillisecond = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(start=now, end=now + timedelta(microseconds=1)),
    )
    assert submillisecond.status_code == 422

    one_sided_range = client.get("/api/v1/calendar/events", params={"start": now.isoformat()})
    assert one_sided_range.status_code == 422
    naive_range = client.get(
        "/api/v1/calendar/events",
        params={"start": "2026-12-13T12:00:00", "end": "2026-12-13T13:00:00"},
    )
    assert naive_range.status_code == 422
    too_wide = client.get(
        "/api/v1/calendar/events",
        params={"start": now.isoformat(), "end": (now + timedelta(days=367)).isoformat()},
    )
    assert too_wide.status_code == 422


def test_calendar_update_rejects_nulls_for_required_fields(client):
    event = client.post("/api/v1/calendar/events", json=_event_payload()).json()
    null_title = client.patch(f"/api/v1/calendar/events/{event['id']}", json={"title": None})
    assert null_title.status_code == 422
    null_description = client.patch(
        f"/api/v1/calendar/events/{event['id']}", json={"description": None}
    )
    assert null_description.status_code == 422
    cleared_project = client.patch(
        f"/api/v1/calendar/events/{event['id']}", json={"project_id": None}
    )
    assert cleared_project.status_code == 200, cleared_project.text
    assert cleared_project.json()["project_id"] is None


def test_calendar_completion_and_cancellation_are_explicit_and_idempotent(client):
    event = client.post("/api/v1/calendar/events", json=_event_payload()).json()
    completed = client.post(f"/api/v1/calendar/events/{event['id']}/complete")
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "COMPLETED"
    completed_again = client.post(f"/api/v1/calendar/events/{event['id']}/complete")
    assert completed_again.status_code == 200
    assert completed_again.json()["completed_at"] == completed.json()["completed_at"]

    cannot_cancel = client.post(f"/api/v1/calendar/events/{event['id']}/cancel")
    assert cannot_cancel.status_code == 409
    cannot_edit = client.patch(f"/api/v1/calendar/events/{event['id']}", json={"title": "Too late"})
    assert cannot_edit.status_code == 409

    second = client.post("/api/v1/calendar/events", json=_event_payload(title="Cancel this block")).json()
    cancelled = client.post(f"/api/v1/calendar/events/{second['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert client.post(f"/api/v1/calendar/events/{second['id']}/cancel").status_code == 200
    assert client.get("/api/v1/calendar/events", params={"status": "CANCELLED"}).json()["total"] == 1


def test_calendar_rejects_unknown_or_archived_projects_and_requires_auth(client, anon_client):
    now = datetime.now(UTC)
    missing = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(project_id="prj_missing", start=now + timedelta(hours=1)),
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "PROJECT_NOT_FOUND"

    archived = client.post("/api/v1/projects", json={"name": "Archived calendar project"}).json()
    client.post(f"/api/v1/projects/{archived['id']}/archive")
    refused = client.post(
        "/api/v1/calendar/events",
        json=_event_payload(project_id=archived["id"], start=now + timedelta(hours=1)),
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "PROJECT_ARCHIVED"

    authorization = anon_client.headers.pop("Authorization", None)
    try:
        anonymous = anon_client.get("/api/v1/calendar/events")
        assert anonymous.status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization
