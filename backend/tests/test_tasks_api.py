"""Task engine tests: lifecycle, validation, history and error handling."""

from __future__ import annotations

import pytest

from app.core.enums import TaskStatus
from app.core.errors import InvalidTransitionError
from app.task_engine.state_machine import (
    allowed_transitions,
    can_transition,
    validate_transition,
)


# ----------------------------------------------------------------- creation
def test_create_task_starts_in_created_state(client, project) -> None:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "First task", "priority": "CRITICAL", "description": "Details"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["id"].startswith("tsk_")
    assert body["status"] == "CREATED"
    assert body["priority"] == "CRITICAL"
    assert body["attempts"] == 0
    assert body["allowed_transitions"] == [
        "QUEUED",
        "PLANNING",
        "WAITING_FOR_DEVICE",
        "CANCELLED",
        "WAITING_FOR_NETWORK",
    ]


def test_create_task_normalizes_timezone_aware_deadline_to_utc(client, project) -> None:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Deadline task", "due_at": "2030-02-03T12:30:00-05:00"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["due_at"] == "2030-02-03T17:30:00Z"


def test_task_deadline_requires_timezone_offset(client, project) -> None:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Ambiguous deadline", "due_at": "2030-02-03T12:30:00"},
    )
    assert response.status_code == 422


def test_create_task_requires_existing_project(client) -> None:
    response = client.post(
        "/api/v1/tasks", params={"project_id": "prj_nope"}, json={"title": "Orphan"}
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROJECT_NOT_FOUND"


def test_create_task_requires_project_id(client) -> None:
    response = client.post("/api/v1/tasks", json={"title": "No project"})
    assert response.status_code == 422


def test_create_task_accepts_known_module(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Modular"}).json()
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": created["id"]},
        json={"title": "Via module", "module_key": "agent_orchestrator"},
    )
    assert response.status_code == 201
    assert response.json()["module_key"] == "agent_orchestrator"


def test_create_task_rejects_unknown_module(client, project) -> None:
    response = client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Bad module", "module_key": "m99"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODULE_NOT_FOUND"


def test_task_title_cannot_be_blank(client, project) -> None:
    response = client.post(
        "/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "  "}
    )
    assert response.status_code == 422


# -------------------------------------------------------------------- reading
def test_get_task_and_unknown_task(client, task) -> None:
    ok = client.get(f"/api/v1/tasks/{task['id']}")
    assert ok.status_code == 200
    assert ok.json()["title"] == task["title"]

    missing = client.get("/api/v1/tasks/tsk_missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "TASK_NOT_FOUND"


def test_list_tasks_filters_by_project_and_status(client, project) -> None:
    other = client.post("/api/v1/projects", json={"name": "Other"}).json()
    for title in ("A", "B"):
        client.post("/api/v1/tasks", params={"project_id": project["id"]}, json={"title": title})
    client.post("/api/v1/tasks", params={"project_id": other["id"]}, json={"title": "C"})

    scoped = client.get("/api/v1/tasks", params={"project_id": project["id"]}).json()
    assert scoped["total"] == 2

    none_running = client.get(
        "/api/v1/tasks", params={"project_id": project["id"], "status": "RUNNING"}
    ).json()
    assert none_running["total"] == 0


def test_list_tasks_orders_by_priority(client, project) -> None:
    for priority in ("LOW", "CRITICAL", "MEDIUM", "HIGH"):
        client.post(
            "/api/v1/tasks",
            params={"project_id": project["id"]},
            json={"title": priority, "priority": priority},
        )
    items = client.get("/api/v1/tasks", params={"project_id": project["id"]}).json()["items"]
    assert [item["priority"] for item in items] == ["CRITICAL", "HIGH", "MEDIUM", "LOW"]


# ------------------------------------------------------------------- updates
def test_update_permitted_fields(client, task) -> None:
    response = client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"title": "Renamed", "priority": "LOW", "assigned_agent": "planner"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Renamed"
    assert body["priority"] == "LOW"
    assert body["assigned_agent"] == "planner"
    assert body["status"] == "CREATED", "status must not change through PATCH"


def test_task_deadline_can_be_set_and_cleared(client, task) -> None:
    set_response = client.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"due_at": "2031-06-07T08:00:00+05:30"},
    )
    assert set_response.status_code == 200, set_response.text
    assert set_response.json()["due_at"] == "2031-06-07T02:30:00Z"

    clear_response = client.patch(f"/api/v1/tasks/{task['id']}", json={"due_at": None})
    assert clear_response.status_code == 200, clear_response.text
    assert clear_response.json()["due_at"] is None


def test_update_rejects_status_field(client, task) -> None:
    response = client.patch(f"/api/v1/tasks/{task['id']}", json={"status": "RUNNING"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


# --------------------------------------------------------------- transitions
def test_valid_transition_chain(client, task) -> None:
    for target in ("QUEUED", "PLANNING", "RUNNING", "VERIFYING", "COMPLETED"):
        response = client.post(
            f"/api/v1/tasks/{task['id']}/transition", json={"status": target}
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == target


def test_running_increments_attempts_and_sets_timestamps(client, task) -> None:
    client.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": "QUEUED"})
    body = client.post(
        f"/api/v1/tasks/{task['id']}/transition", json={"status": "RUNNING"}
    ).json()
    assert body["attempts"] == 1
    assert body["started_at"] is not None


def test_invalid_transition_is_rejected(client, task) -> None:
    response = client.post(
        f"/api/v1/tasks/{task['id']}/transition", json={"status": "COMPLETED"}
    )
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "INVALID_TRANSITION"
    assert error["details"]["from"] == "CREATED"
    assert error["details"]["to"] == "COMPLETED"


def test_transition_to_same_status_is_rejected(client, task) -> None:
    response = client.post(
        f"/api/v1/tasks/{task['id']}/transition", json={"status": "CREATED"}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_TRANSITION"


def test_terminal_task_cannot_transition(client, task) -> None:
    client.post(f"/api/v1/tasks/{task['id']}/cancel", json={"reason": "done"})
    response = client.post(
        f"/api/v1/tasks/{task['id']}/transition", json={"status": "QUEUED"}
    )
    assert response.status_code == 409


def test_failed_transition_records_error_details(client, task) -> None:
    client.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": "PLANNING"})
    body = client.post(
        f"/api/v1/tasks/{task['id']}/transition",
        json={"status": "FAILED", "error_code": "E_TEST", "error_message": "boom"},
    ).json()
    assert body["status"] == "FAILED"
    assert body["error_code"] == "E_TEST"
    assert body["error_message"] == "boom"
    assert body["finished_at"] is not None
    notices = client.get("/api/v1/notifications?unread_only=true").json()["items"]
    task_notice = next(item for item in notices if item["source_id"] == task["id"])
    assert task_notice["category"] == "task"
    assert task_notice["tone"] == "danger"
    assert "boom" not in task_notice["body"]
    assert "E_TEST" not in task_notice["body"]


# -------------------------------------------------------------------- cancel
def test_cancel_task(client, task) -> None:
    response = client.post(
        f"/api/v1/tasks/{task['id']}/cancel", json={"reason": "No longer needed"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "CANCELLED"
    assert body["cancelled_at"] is not None
    assert body["finished_at"] is not None


def test_cancel_twice_is_conflict(client, task) -> None:
    client.post(f"/api/v1/tasks/{task['id']}/cancel", json={})
    response = client.post(f"/api/v1/tasks/{task['id']}/cancel", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "TASK_ALREADY_CANCELLED"


def test_completed_task_cannot_be_cancelled(client, task) -> None:
    for target in ("QUEUED", "RUNNING", "COMPLETED"):
        client.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": target})
    response = client.post(f"/api/v1/tasks/{task['id']}/cancel", json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_TRANSITION"


# ------------------------------------------------------------------- history
def test_event_history_records_every_change(client, task) -> None:
    client.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": "QUEUED"})
    client.patch(f"/api/v1/tasks/{task['id']}", json={"priority": "LOW"})
    client.post(f"/api/v1/tasks/{task['id']}/cancel", json={"reason": "stop"})

    events = client.get(f"/api/v1/tasks/{task['id']}/events").json()
    types = [event["event_type"] for event in events]
    assert types == ["CREATED", "STATUS_CHANGED", "UPDATED", "CANCELLED"]
    assert events[0]["to_status"] == "CREATED"
    assert events[1]["from_status"] == "CREATED"
    assert events[1]["to_status"] == "QUEUED"
    assert events[-1]["message"] == "stop"


def test_history_for_unknown_task_is_404(client) -> None:
    response = client.get("/api/v1/tasks/tsk_missing/events")
    assert response.status_code == 404


# --------------------------------------------------------- state machine unit
def test_every_status_has_a_transition_entry() -> None:
    for status in TaskStatus:
        assert isinstance(allowed_transitions(status), list)


def test_terminal_states_have_no_exits() -> None:
    for status in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED):
        assert allowed_transitions(status) == []


def test_validate_transition_raises_for_illegal_move() -> None:
    with pytest.raises(InvalidTransitionError):
        validate_transition(TaskStatus.CREATED, TaskStatus.COMPLETED)
    assert can_transition(TaskStatus.CREATED, TaskStatus.QUEUED) is True
    assert can_transition(TaskStatus.COMPLETED, TaskStatus.QUEUED) is False
