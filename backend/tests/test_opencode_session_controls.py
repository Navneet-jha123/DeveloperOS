"""Safe, authenticated mutations for sessions owned by OpenCode."""

from __future__ import annotations

import json

from app.api.dependencies import get_opencode_adapter
from app.opencode.adapter import OpenCodeRequestError, OpenCodeSession


class SessionAdapter:
    def __init__(self, *, active: dict | None = None, missing: bool = False) -> None:
        self.active = active or {}
        self.missing = missing
        self.rename_calls: list[tuple[str, str]] = []
        self.archive_calls: list[tuple[str, bool]] = []
        self.archived = False
        self.closed = False

    def active_sessions(self):
        return self.active

    def rename_session(self, session_id: str, *, title: str):
        self.rename_calls.append((session_id, title))
        if self.missing:
            raise OpenCodeRequestError(404, "not found")
        return OpenCodeSession(
            id=session_id,
            title=title,
            directory="C:\\work",
            project_id=None,
            agent=None,
            model_id=None,
            model_provider=None,
            outcome=None,
            created_at=1,
            updated_at=2,
        )

    def set_session_archived(self, session_id: str, *, archived: bool):
        self.archive_calls.append((session_id, archived))
        if self.missing:
            raise OpenCodeRequestError(404, "not found")
        self.archived = archived

    def list_sessions(self, *, limit: int = 50, archived: bool | None = None):
        if archived is not None and archived is not self.archived:
            return []
        return [OpenCodeSession(
            id="ses_example",
            title="Example",
            directory="C:\\work",
            project_id=None,
            agent=None,
            model_id=None,
            model_provider=None,
            outcome=None,
            created_at=1,
            updated_at=2,
            archived_at=2 if self.archived else None,
        )][:limit]

    def close(self):
        self.closed = True


class HistoryArchiveAdapter:
    def __init__(self, *, messages=None, missing=False):
        self.messages = messages if messages is not None else [
            {"id": "msg_1", "role": "user", "parts": [{"type": "text", "text": "private transcript"}]}
        ]
        self.missing = missing
        self.closed = False

    def get_session(self, session_id):
        if self.missing:
            raise OpenCodeRequestError(404, "not found")
        return OpenCodeSession(
            id=session_id,
            title="Private session title",
            directory="C:\\private\\workspace",
            project_id=None,
            agent=None,
            model_id=None,
            model_provider=None,
            outcome=None,
            created_at=1,
            updated_at=2,
        )

    def list_messages(self, session_id, *, limit=50):
        assert limit == 200
        return self.messages[:limit]

    def close(self):
        self.closed = True


def test_rename_session_updates_upstream_and_emits_redacted_audit_event(client):
    adapter = SessionAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.patch(
            "/api/v1/opencode/sessions/ses_example",
            json={"title": "Private Project Name"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Private Project Name"
        assert response.json()["changed"] is True
        assert adapter.rename_calls == [("ses_example", "Private Project Name")]
        assert adapter.closed is True

        audit = client.app.state.db.fetch_one(
            "SELECT detail FROM audit_logs WHERE action='opencode.session.rename'"
        )
        assert audit is not None
        assert json.loads(audit["detail"]) == {"title_length": len("Private Project Name")}
        assert "Private Project Name" not in audit["detail"]

        events = client.get("/api/v1/events", params={"since": 0}).json()["items"]
        renamed = next(event for event in events if event["type"] == "opencode.session_renamed")
        assert renamed["payload"] == {"session_id": "ses_example"}
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_rename_session_rejects_active_sessions(client):
    adapter = SessionAdapter(active={"ses_busy": {"status": "running"}})
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.patch(
            "/api/v1/opencode/sessions/ses_busy", json={"title": "New title"}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "SESSION_BUSY"
        assert adapter.rename_calls == []
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_rename_session_rejects_invalid_titles_before_open_code(client):
    adapter = SessionAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        for title in ("   ", "contains\nnewline"):
            response = client.patch(
                "/api/v1/opencode/sessions/ses_example", json={"title": title}
            )
            assert response.status_code == 422
        assert adapter.rename_calls == []
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_rename_session_requires_authentication(anon_client):
    response = anon_client.patch(
        "/api/v1/opencode/sessions/ses_example", json={"title": "New title"}
    )
    assert response.status_code == 401


def test_rename_session_maps_missing_upstream_session(client):
    adapter = SessionAdapter(missing=True)
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.patch(
            "/api/v1/opencode/sessions/ses_missing", json={"title": "New title"}
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"
        assert adapter.closed is True
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_archive_and_restore_session_is_audited_and_filterable(client):
    adapter = SessionAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        archived = client.patch(
            "/api/v1/opencode/sessions/ses_example/archive", json={"archived": True}
        )
        assert archived.status_code == 200, archived.text
        assert archived.json() == {
            "session_id": "ses_example", "archived": True, "changed": True
        }
        assert adapter.archive_calls == [("ses_example", True)]

        archived_list = client.get("/api/v1/opencode/sessions", params={"archived": True})
        assert archived_list.status_code == 200
        assert archived_list.json()["items"][0]["archived"] is True

        restored = client.patch(
            "/api/v1/opencode/sessions/ses_example/archive", json={"archived": False}
        )
        assert restored.status_code == 200, restored.text
        assert restored.json()["archived"] is False
        assert adapter.archive_calls[-1] == ("ses_example", False)
        active_list = client.get("/api/v1/opencode/sessions", params={"archived": False})
        assert active_list.json()["items"][0]["archived"] is False

        audits = client.app.state.db.fetch_all(
            "SELECT action,detail FROM audit_logs WHERE action IN "
            "('opencode.session.archive','opencode.session.unarchive') ORDER BY id"
        )
        assert [row["action"] for row in audits] == [
            "opencode.session.archive", "opencode.session.unarchive"
        ]
        assert [json.loads(row["detail"]) for row in audits] == [
            {"archived": True}, {"archived": False}
        ]
        events = client.get("/api/v1/events", params={"since": 0}).json()["items"]
        types = [event["type"] for event in events]
        assert "opencode.session_archived" in types
        assert "opencode.session_unarchived" in types
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_archive_rejects_active_session_and_invalid_payload(client):
    adapter = SessionAdapter(active={"ses_busy": {"status": "running"}})
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        busy = client.patch(
            "/api/v1/opencode/sessions/ses_busy/archive", json={"archived": True}
        )
        assert busy.status_code == 409
        assert busy.json()["error"]["code"] == "SESSION_BUSY"
        assert adapter.archive_calls == []
        invalid = client.patch(
            "/api/v1/opencode/sessions/ses_idle/archive", json={"archived": "yes"}
        )
        assert invalid.status_code == 422
        assert adapter.archive_calls == []
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_history_snapshot_is_bounded_persisted_and_redacted(client):
    adapter = HistoryArchiveAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        captured = client.post("/api/v1/opencode/sessions/ses_archive/history-archive")
        assert captured.status_code == 200, captured.text
        assert captured.json()["complete"] is False
        assert captured.json()["items"][0]["parts"][0]["text"] == "private transcript"
        assert captured.json()["message_count"] == 1
        assert adapter.closed is True

        row = client.app.state.db.fetch_one(
            "SELECT title,messages_json,message_count,payload_bytes FROM opencode_session_archives "
            "WHERE session_id='ses_archive'"
        )
        assert row["title"] == "Private session title"
        assert json.loads(row["messages_json"])[0]["parts"][0]["text"] == "private transcript"
        assert row["message_count"] == 1
        assert row["payload_bytes"] > 0

        audit = client.app.state.db.fetch_one(
            "SELECT detail FROM audit_logs WHERE action='opencode.session_history.capture'"
        )
        assert audit is not None
        assert json.loads(audit["detail"]) == {
            "message_count": 1,
            "captured_messages": 1,
            "payload_bytes": row["payload_bytes"],
        }
        assert "private transcript" not in audit["detail"]

        events = client.get("/api/v1/events", params={"since": 0}).json()["items"]
        captured_event = next(event for event in events if event["type"] == "opencode.session_history_captured")
        assert captured_event["payload"] == {
            "session_id": "ses_archive",
            "message_count": 1,
            "captured_messages": 1,
            "payload_bytes": row["payload_bytes"],
        }
        assert "private transcript" not in str(captured_event["payload"])

        # A later bounded refresh adds new messages and updates existing IDs.
        adapter.messages = [
            {"id": "msg_1", "role": "user", "parts": [{"type": "text", "text": "updated transcript"}]},
            {"id": "msg_2", "role": "assistant", "parts": [{"type": "text", "text": "new response"}]},
        ]
        recaptured = client.post("/api/v1/opencode/sessions/ses_archive/history-archive")
        assert recaptured.status_code == 200, recaptured.text
        assert recaptured.json()["message_count"] == 2
        assert [item["id"] for item in recaptured.json()["items"]] == ["msg_1", "msg_2"]
        assert recaptured.json()["items"][0]["parts"][0]["text"] == "updated transcript"
        adapter.messages = [
            {"id": "msg_2", "role": "assistant", "parts": [{"type": "text", "text": "revised response"}]}
        ]
        recaptured = client.post("/api/v1/opencode/sessions/ses_archive/history-archive")
        assert recaptured.status_code == 200, recaptured.text
        assert recaptured.json()["message_count"] == 2
        assert recaptured.json()["items"][1]["parts"][0]["text"] == "revised response"
        persisted_count = client.app.state.db.fetch_one(
            "SELECT message_count FROM opencode_session_archives WHERE session_id='ses_archive'"
        )
        assert persisted_count["message_count"] == 2

        listed = client.get("/api/v1/opencode/history-archives")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1
        assert listed.json()["items"][0]["session_id"] == "ses_archive"
        assert "items" not in listed.json()["items"][0]

        # Local retrieval stays available after the upstream adapter disappears.
        client.app.dependency_overrides.pop(get_opencode_adapter, None)
        detail = client.get("/api/v1/opencode/history-archives/ses_archive")
        assert detail.status_code == 200
        assert detail.json()["items"] == recaptured.json()["items"]

        deleted = client.delete("/api/v1/opencode/history-archives/ses_archive")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert client.get("/api/v1/opencode/history-archives/ses_archive").status_code == 404
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_history_snapshot_rejects_oversize_and_missing_upstream_session(client):
    oversized = HistoryArchiveAdapter(messages=[{"id": "large", "text": "x" * (2 * 1024 * 1024)}])
    client.app.dependency_overrides[get_opencode_adapter] = lambda: oversized
    try:
        response = client.post("/api/v1/opencode/sessions/ses_large/history-archive")
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "SESSION_ARCHIVE_TOO_LARGE"
        assert oversized.closed is True
        assert client.app.state.db.fetch_one(
            "SELECT 1 FROM opencode_session_archives WHERE session_id='ses_large'"
        ) is None

        missing = HistoryArchiveAdapter(missing=True)
        client.app.dependency_overrides[get_opencode_adapter] = lambda: missing
        response = client.post("/api/v1/opencode/sessions/ses_missing/history-archive")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"
        assert missing.closed is True
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_history_snapshot_requires_authentication(anon_client):
    response = anon_client.post("/api/v1/opencode/sessions/ses_example/history-archive")
    assert response.status_code == 401
