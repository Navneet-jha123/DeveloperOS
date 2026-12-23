"""Daily priorities are a read-only projection of persisted local work."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def test_daily_priorities_use_saved_task_priority_and_local_reminder_window(client, project):
    db = client.app.state.db
    owner = db.fetch_one("SELECT id FROM users WHERE username='owner'")
    assert owner is not None

    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="milliseconds")
    overdue_at = (now - timedelta(minutes=2)).isoformat(timespec="milliseconds")
    local_now = datetime.now().astimezone()
    next_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    due_today_at = (next_midnight - timedelta(minutes=1)).astimezone(timezone.utc).isoformat(timespec="milliseconds")

    critical = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Critical saved task", "priority": "CRITICAL"},
    ).json()
    low = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Low saved task", "priority": "LOW", "due_at": overdue_at},
    ).json()
    due_today = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Deadline today", "priority": "MEDIUM", "due_at": due_today_at},
    ).json()
    interrupted = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Interrupted work", "priority": "MEDIUM"},
    ).json()
    for task_status in ("QUEUED", "RUNNING", "INTERRUPTED"):
        response = client.post(
            f"/api/v1/tasks/{interrupted['id']}/transition",
            json={"status": task_status, "error_message": "private detail" if task_status == "INTERRUPTED" else ""},
        )
        assert response.status_code == 200, response.text

    tomorrow_at = (next_midnight + timedelta(hours=1)).astimezone(timezone.utc).isoformat(timespec="milliseconds")
    tomorrow_task = client.post(
        f"/api/v1/tasks?project_id={project['id']}",
        json={"title": "Deadline tomorrow", "priority": "LOW", "due_at": tomorrow_at},
    ).json()
    db.execute(
        "INSERT INTO reminders(id,created_by,title,body,due_at,status,created_at,updated_at) "
        "VALUES('rem_overdue',?,'Overdue real reminder','',?,'SCHEDULED',?,?)",
        (owner["id"], overdue_at, created_at, created_at),
    )
    db.execute(
        "INSERT INTO reminders(id,created_by,title,body,due_at,status,created_at,updated_at) "
        "VALUES('rem_tomorrow',?,'Tomorrow real reminder','',?,'SCHEDULED',?,?)",
        (owner["id"], tomorrow_at, created_at, created_at),
    )
    calendar_start = (now - timedelta(minutes=10)).astimezone()
    calendar_end = (now + timedelta(minutes=20)).astimezone()
    calendar_event = client.post(
        "/api/v1/calendar/events",
        json={
            "title": "Planning review",
            "starts_at": calendar_start.isoformat(),
            "ends_at": calendar_end.isoformat(),
            "project_id": project["id"],
            "timezone_name": str(calendar_start.tzinfo),
        },
    )
    assert calendar_event.status_code == 201, calendar_event.text
    tomorrow_event = client.post(
        "/api/v1/calendar/events",
        json={
            "title": "Tomorrow planning review",
            "starts_at": tomorrow_at,
            "ends_at": (next_midnight + timedelta(hours=2)).astimezone(timezone.utc).isoformat(timespec="milliseconds"),
        },
    )
    assert tomorrow_event.status_code == 201, tomorrow_event.text

    response = client.get("/api/v1/system/priorities/today")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["local_date"] == local_now.date().isoformat()
    assert report["timezone"]
    assert report["counts"] == {
        "attention_tasks": 1,
        "tasks_by_priority": 4,
        "tasks_due": 2,
        "reminders_due": 1,
        "calendar_events": 1,
    }
    assert [item["id"] for item in report["tasks_by_priority"]] == [
        critical["id"], due_today["id"], low["id"], tomorrow_task["id"]
    ]
    assert report["attention_tasks"][0]["id"] == interrupted["id"]
    assert report["attention_tasks"][0]["status"] == "INTERRUPTED"
    assert [item["id"] for item in report["tasks_due"]] == [low["id"], due_today["id"]]
    assert report["tasks_due"][0]["state"] == "OVERDUE"
    expected_today_state = "OVERDUE" if due_today_at < datetime.now(timezone.utc).isoformat(timespec="milliseconds") else "DUE_TODAY"
    assert report["tasks_due"][1]["state"] == expected_today_state
    assert report["reminders_due"][0]["id"] == "rem_overdue"
    assert report["reminders_due"][0]["state"] == "OVERDUE"
    assert report["calendar_events"][0]["id"] == calendar_event.json()["id"]
    assert report["calendar_events"][0]["state"] == "IN_PROGRESS"
    assert "Tomorrow real reminder" not in response.text
    assert "private detail" not in response.text


def test_daily_priorities_requires_authentication(anon_client):
    response = anon_client.get("/api/v1/system/priorities/today")
    assert response.status_code == 401
