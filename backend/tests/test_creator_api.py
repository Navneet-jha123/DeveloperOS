"""Creator workflow stores references/drafts and requires exact publish review."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta


def _future_schedule(hours: int) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


def test_creator_reference_draft_and_publish_approval(client):
    account = client.post(
        "/api/v1/creator/accounts",
        json={"platform": "YOUTUBE", "display_name": "Studio channel", "handle": "@studio", "profile_url": "https://youtube.example/@studio"},
    )
    assert account.status_code == 201, account.text
    draft = client.post(
        "/api/v1/creator/content",
        json={"account_id": account.json()["id"], "title": "Episode outline", "body": "Draft content", "scheduled_at": "2027-03-10T18:00:00+05:30"},
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["status"] == "SCHEDULED"

    review = client.post(f"/api/v1/creator/content/{draft.json()['id']}/request-publish-approval")
    assert review.status_code == 200, review.text
    result = review.json()
    assert result["external_publish_supported"] is False
    assert result["content"]["status"] == "AWAITING_APPROVAL"
    approval = client.get(f"/api/v1/approvals/{result['approval_id']}").json()
    assert approval["operation"] == "content.publish"
    assert approval["parameters"]["body"] == "Draft content"
    blocked_edit = client.patch(f"/api/v1/creator/content/{draft.json()['id']}", json={"body": "Changed after request"})
    assert blocked_edit.status_code == 409

    decision = client.post(f"/api/v1/approvals/{result['approval_id']}/approve", json={"note": "Reviewed"})
    assert decision.status_code == 200
    listing = client.get("/api/v1/creator/content").json()["items"][0]
    assert listing["approval_status"] == "APPROVED"
    assert listing["status"] == "AWAITING_APPROVAL"  # approved review is not a fake publish
    assert listing["scheduled_reminder_id"] is not None


def test_creator_schedule_delivers_manual_review_reminder_without_publishing(client):
    account = client.post("/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "Personal channel"}).json()
    due = _future_schedule(2)
    created = client.post("/api/v1/creator/content", json={
        "account_id": account["id"], "title": "Scheduled draft", "body": "Draft copy", "scheduled_at": due.isoformat(),
    })
    assert created.status_code == 201, created.text
    content = created.json()
    reminder_id = content["scheduled_reminder_id"]
    assert reminder_id
    reminder = client.get(f"/api/v1/reminders/{reminder_id}").json()
    assert reminder["status"] == "SCHEDULED"
    assert reminder["created_by"] == content["created_by"]
    assert reminder["due_at"].startswith(due.replace(microsecond=0).isoformat(timespec="seconds")[:16])

    review = client.post(f"/api/v1/creator/content/{content['id']}/request-publish-approval")
    assert review.status_code == 200, review.text
    assert review.json()["external_publish_supported"] is False
    assert client.app.state.reminder_service.deliver_due(now=due + timedelta(seconds=2)) == 1
    delivered = client.get(f"/api/v1/reminders/{reminder_id}").json()
    assert delivered["status"] == "DELIVERED"
    after_delivery = client.get("/api/v1/creator/content").json()["items"][0]
    assert after_delivery["status"] == "AWAITING_APPROVAL"
    notice = client.get("/api/v1/notifications?unread_only=true").json()["items"][0]
    assert notice["source_id"] == reminder_id
    assert "No automatic publishing" in notice["body"]


def test_creator_schedule_edits_replace_and_cancel_linked_reminders(client):
    account = client.post("/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "Personal channel"}).json()
    first_due, second_due = _future_schedule(2), _future_schedule(4)
    created = client.post("/api/v1/creator/content", json={
        "account_id": account["id"], "title": "First title", "body": "Draft copy", "scheduled_at": first_due.isoformat(),
    })
    assert created.status_code == 201, created.text
    first_id = created.json()["scheduled_reminder_id"]

    changed = client.patch(f"/api/v1/creator/content/{created.json()['id']}", json={
        "title": "Updated title", "scheduled_at": second_due.isoformat(),
    })
    assert changed.status_code == 200, changed.text
    second_id = changed.json()["scheduled_reminder_id"]
    assert second_id and second_id != first_id
    assert client.get(f"/api/v1/reminders/{first_id}").json()["status"] == "CANCELLED"
    assert client.get(f"/api/v1/reminders/{second_id}").json()["status"] == "SCHEDULED"
    assert client.get(f"/api/v1/reminders/{second_id}").json()["title"] == "Review content: Updated title"

    cleared = client.patch(f"/api/v1/creator/content/{created.json()['id']}", json={"scheduled_at": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status"] == "DRAFT"
    assert cleared.json()["scheduled_reminder_id"] is None
    assert client.get(f"/api/v1/reminders/{second_id}").json()["status"] == "CANCELLED"


def test_creator_schedule_rejects_past_dates(client):
    account = client.post("/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "Personal channel"}).json()
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    response = client.post("/api/v1/creator/content", json={
        "account_id": account["id"], "title": "Past", "body": "Draft copy", "scheduled_at": past,
    })
    assert response.status_code == 422


def test_creator_rejects_credentials_and_requires_timezone(client):
    invalid = client.post(
        "/api/v1/creator/accounts",
        json={"platform": "OTHER", "display_name": "Reference", "profile_url": "https://name:password@example.com"},
    )
    assert invalid.status_code == 422
    account = client.post("/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "Reference"}).json()
    content = client.post("/api/v1/creator/content", json={"account_id": account["id"], "title": "Draft", "body": "Body", "scheduled_at": "2027-03-10T10:00:00"})
    assert content.status_code == 422


def test_creator_metric_snapshots_store_real_input_and_filter_history(client):
    account = client.post(
        "/api/v1/creator/accounts",
        json={"platform": "YOUTUBE", "display_name": "Channel", "handle": "@channel"},
    ).json()
    content = client.post(
        "/api/v1/creator/content",
        json={"account_id": account["id"], "title": "Episode", "body": "Draft"},
    ).json()

    older = client.post("/api/v1/creator/metrics", json={
        "account_id": account["id"],
        "content_id": content["id"],
        "observed_at": "2026-12-20T08:00:00-05:00",
        "views": 120,
        "likes": 12,
        "notes": "Manual channel analytics check",
    })
    assert older.status_code == 201, older.text
    assert older.json()["observed_at"] == "2026-12-20T13:00:00+00:00"
    assert older.json()["content_title"] == "Episode"

    newer = client.post("/api/v1/creator/metrics", json={
        "account_id": account["id"],
        "followers": 900,
        "views": 175,
        "likes": 20,
    })
    assert newer.status_code == 201, newer.text

    history = client.get("/api/v1/creator/metrics", params={"account_id": account["id"], "limit": 1})
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 2
    assert history.json()["truncated"] is True
    assert history.json()["items"][0]["id"] == newer.json()["id"]

    content_history = client.get(
        "/api/v1/creator/metrics", params={"content_id": content["id"]}
    ).json()
    assert content_history["total"] == 1
    assert content_history["items"][0]["id"] == older.json()["id"]

    event = next(
        item for item in client.get("/api/v1/events", params={"since": 0}).json()["items"]
        if item["type"] == "creator.metric_recorded" and item["payload"]["metric_id"] == older.json()["id"]
    )
    assert event["payload"] == {
        "metric_id": older.json()["id"],
        "account_id": account["id"],
        "content_id": content["id"],
    }


def test_creator_metric_snapshots_validate_values_and_account_scope(client):
    first = client.post(
        "/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "First"}
    ).json()
    second = client.post(
        "/api/v1/creator/accounts", json={"platform": "OTHER", "display_name": "Second"}
    ).json()
    content = client.post("/api/v1/creator/content", json={
        "account_id": first["id"], "title": "First account item", "body": "Draft",
    }).json()

    base = {"account_id": first["id"], "views": 1}
    assert client.post("/api/v1/creator/metrics", json={"account_id": first["id"]}).status_code == 422
    assert client.post("/api/v1/creator/metrics", json={**base, "views": -1}).status_code == 422
    assert client.post("/api/v1/creator/metrics", json={**base, "observed_at": "2026-12-20T08:00:00"}).status_code == 422
    assert client.post("/api/v1/creator/metrics", json={
        "account_id": first["id"], "content_id": "missing", "views": 1,
    }).status_code == 404
    mismatch = client.post("/api/v1/creator/metrics", json={
        "account_id": second["id"], "content_id": content["id"], "views": 1,
    })
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "CREATOR_METRIC_ACCOUNT_MISMATCH"
