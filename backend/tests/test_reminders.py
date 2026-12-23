"""Reminder API, transactional delivery and notification integration."""

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import reset_logging_for_tests
from app.core.utils import utc_now
from app.main import create_app


def _create(client: TestClient, due_at, **extra):
    body = {"title": "Review the release", "body": "Check the quality report.", "due_at": due_at.isoformat()}
    body.update(extra)
    return client.post("/api/v1/reminders", json=body)


class TestReminders:
    def test_lifespan_worker_delivers_without_manual_drain(self, tmp_path: Path, monkeypatch) -> None:
        import app.main as main_module

        monkeypatch.setattr(main_module, "_REMINDER_POLL_SECONDS", 0.02)
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        settings = Settings(
            runtime_root=tmp_path / "worker-runtime",
            workspace_roots=[workspace],
            log_to_file=False,
            environment="test",
            _env_file=None,
        )
        reset_logging_for_tests()

        with TestClient(create_app(settings)) as worker_client:
            password_path = settings.runtime_root / "secrets" / "bootstrap.txt"
            password = password_path.read_text(encoding="utf-8").split("password: ")[1].strip()
            login = worker_client.post("/api/v1/auth/login", json={"username": "owner", "password": password})
            assert login.status_code == 200
            worker_client.headers["Authorization"] = f"Bearer {login.json()['token']}"

            # Leave enough time for authenticated API setup on slower CI hosts.
            due = utc_now() + timedelta(seconds=2)
            created = _create(worker_client, due, title="Worker delivery")
            assert created.status_code == 201, created.text
            reminder_id = created.json()["id"]

            deadline = time.monotonic() + 6
            reminder = None
            while time.monotonic() < deadline:
                reminder = worker_client.get(f"/api/v1/reminders/{reminder_id}").json()
                if reminder["status"] == "DELIVERED":
                    break
                time.sleep(0.02)

            assert reminder is not None and reminder["status"] == "DELIVERED"
            inbox = worker_client.get("/api/v1/notifications?unread_only=true").json()
            assert any(item["source_id"] == reminder_id for item in inbox["items"])

    def test_create_list_and_cancel_are_persistent_and_idempotent(self, client: TestClient) -> None:
        due = utc_now() + timedelta(hours=1)
        created = _create(client, due)
        assert created.status_code == 201, created.text
        reminder = created.json()
        assert reminder["status"] == "SCHEDULED"
        assert reminder["delivery_event_seq"] is None

        page = client.get("/api/v1/reminders?status=SCHEDULED")
        assert page.status_code == 200
        assert page.json()["total"] == 1
        assert page.json()["items"][0]["id"] == reminder["id"]

        cancelled = client.post(f"/api/v1/reminders/{reminder['id']}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"
        repeated = client.post(f"/api/v1/reminders/{reminder['id']}/cancel")
        assert repeated.status_code == 200
        assert repeated.json()["cancelled_at"] == cancelled.json()["cancelled_at"]
        assert client.app.state.reminder_service.deliver_due(now=due + timedelta(seconds=1)) == 0
        assert client.get("/api/v1/notifications").json()["total"] == 0

    def test_due_delivery_is_atomic_and_creates_one_inbox_notice(self, client: TestClient) -> None:
        due = utc_now() + timedelta(hours=2)
        created = _create(client, due, title="Take a break", body="Stretch and get some water.")
        assert created.status_code == 201, created.text
        reminder_id = created.json()["id"]

        delivered = client.app.state.reminder_service.deliver_due(now=due + timedelta(seconds=1))
        assert delivered == 1
        assert client.app.state.reminder_service.deliver_due(now=due + timedelta(seconds=2)) == 0

        reminder = client.get(f"/api/v1/reminders/{reminder_id}").json()
        assert reminder["status"] == "DELIVERED"
        assert reminder["delivery_event_seq"] is not None
        notices = client.get("/api/v1/notifications?unread_only=true").json()
        assert notices["total"] == 1
        notice = notices["items"][0]
        assert notice["category"] == "reminder"
        assert notice["source_id"] == reminder_id
        assert notice["title"] == "Take a break"
        assert notice["body"] == "Stretch and get some water."
        events = client.get("/api/v1/events?since=0&channel=reminder").json()["items"]
        assert [event["type"] for event in events].count("reminder.due") == 1
        assert any(event["seq"] == reminder["delivery_event_seq"] for event in events)

    def test_due_at_must_be_timezone_aware_future_and_bounded(self, client: TestClient) -> None:
        naive = (utc_now() + timedelta(hours=1)).replace(tzinfo=None).isoformat()
        assert client.post("/api/v1/reminders", json={"title": "Naive", "due_at": naive}).status_code == 422
        past = (utc_now() - timedelta(minutes=1)).isoformat()
        assert client.post("/api/v1/reminders", json={"title": "Past", "due_at": past}).status_code == 422
        far = (utc_now() + timedelta(days=365 * 3)).isoformat()
        assert client.post("/api/v1/reminders", json={"title": "Far", "due_at": far}).status_code == 422

    def test_task_link_sets_project_scope_and_rejects_mismatch(self, client: TestClient, project: dict, task: dict) -> None:
        due = utc_now() + timedelta(hours=1)
        linked = _create(client, due, task_id=task["id"])
        assert linked.status_code == 201, linked.text
        assert linked.json()["project_id"] == project["id"]

        other = client.post("/api/v1/projects", json={"name": "Reminder other scope"})
        assert other.status_code == 201
        mismatch = _create(client, due, project_id=other.json()["id"], task_id=task["id"])
        assert mismatch.status_code == 422
        assert mismatch.json()["error"]["code"] == "REMINDER_SCOPE_MISMATCH"

    def test_opportunity_link_obeys_deadline_and_round_trips(self, client: TestClient) -> None:
        deadline = (utc_now() + timedelta(days=3)).date()
        opportunity = client.post(
            "/api/v1/opportunities",
            json={
                "kind": "INTERNSHIP",
                "title": "Source-tracked role",
                "source_url": "https://source.example/role",
                "deadline": deadline.isoformat(),
            },
        )
        assert opportunity.status_code == 201, opportunity.text
        due = utc_now() + timedelta(days=1)
        created = _create(client, due, opportunity_id=opportunity.json()["id"])
        assert created.status_code == 201, created.text
        reminder = created.json()
        assert reminder["opportunity_id"] == opportunity.json()["id"]
        listed = client.get("/api/v1/opportunities").json()["items"][0]
        assert listed["reminder_id"] == reminder["id"]
        assert listed["reminder_status"] == "SCHEDULED"

        after_deadline = _create(client, utc_now() + timedelta(days=5), opportunity_id=opportunity.json()["id"])
        assert after_deadline.status_code == 422
        assert after_deadline.json()["error"]["code"] == "REMINDER_AFTER_OPPORTUNITY_DEADLINE"

        cancelled = client.post(f"/api/v1/reminders/{reminder['id']}/cancel")
        assert cancelled.status_code == 200
        assert client.get("/api/v1/opportunities").json()["items"][0]["reminder_status"] == "CANCELLED"

    def test_delivered_reminder_cannot_be_cancelled(self, client: TestClient) -> None:
        due = utc_now() + timedelta(hours=3)
        created = _create(client, due)
        reminder_id = created.json()["id"]
        client.app.state.reminder_service.deliver_due(now=due + timedelta(seconds=1))
        response = client.post(f"/api/v1/reminders/{reminder_id}/cancel")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "REMINDER_ALREADY_DELIVERED"
