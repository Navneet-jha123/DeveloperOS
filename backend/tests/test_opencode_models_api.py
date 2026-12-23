"""Authenticated model catalogue and selection contracts."""

from __future__ import annotations

from app.api.dependencies import get_opencode_adapter
from app.opencode.adapter import OpenCodeRequestError, OpenCodeSession


class CatalogAdapter:
    def __init__(self) -> None:
        self.selected: tuple[str, str, str] | None = None

    def list_providers(self):
        return {
            "all": [{"id": "local", "name": "Local runtime", "activation": "enabled", "headers": {"Authorization": "secret-value"}}],
            "connected": ["local"],
        }

    def list_models(self):
        return {"local": {"qwen": {"id": "local/qwen", "modelID": "qwen", "providerID": "local", "name": "Qwen Local", "enabled": True, "capabilities": {"tools": True, "input": ["text"], "output": ["text"]}, "limit": {"context": 4096, "output": 1024}, "cost": [{"input": 0, "output": 0}]}}}

    def default_model(self):
        return {"providerID": "local", "modelID": "qwen", "apiKey": "must-not-leak"}

    def active_sessions(self):
        return {}

    def list_agents(self, *, directory=None):
        self.directory = directory
        return [
            {"id": "build", "name": "Build", "description": "Changes code", "mode": "primary", "hidden": False, "system": "PRIVATE SYSTEM PROMPT", "permissions": [{"action": "shell", "effect": "ask"}]},
            {"id": "explore", "name": "Explore", "description": "Read only", "mode": "subagent", "hidden": False},
            {"id": "secret", "name": "Secret", "description": "Hidden", "mode": "primary", "hidden": True},
        ]

    def switch_session_model(self, session_id: str, *, provider_id: str, model_id: str):
        self.selected = (session_id, provider_id, model_id)


class UsageAdapter(CatalogAdapter):
    def __init__(self, raw: dict, sessions=None):
        super().__init__()
        self.raw = raw
        self.sessions = list(sessions or [])

    def get_session(self, session_id: str):
        return OpenCodeSession(
            id=session_id,
            title="Usage test",
            directory=None,
            project_id=None,
            agent=None,
            model_id="qwen",
            model_provider="local",
            outcome=None,
            created_at=None,
            updated_at=None,
            raw=self.raw,
        )

    def close(self):
        self.closed = True

    def list_sessions(self, *, limit=50):
        self.limit = limit
        return self.sessions[:limit]


def test_request_scoped_adapter_is_closed_after_response(client, monkeypatch):
    class ClosingAdapter:
        closed = False

        def list_sessions(self, *, limit=50):
            return []

        def close(self):
            self.closed = True

    adapter = ClosingAdapter()
    monkeypatch.setattr("app.opencode.adapter.build_adapter", lambda _service_file=None: adapter)

    response = client.get("/api/v1/opencode/sessions")

    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "total": 0}
    assert adapter.closed is True


def test_request_scoped_adapter_is_closed_when_route_fails(client, monkeypatch):
    class FailingAdapter:
        closed = False

        def list_sessions(self, *, limit=50):
            raise OpenCodeRequestError(502, "upstream unavailable")

        def close(self):
            self.closed = True

    adapter = FailingAdapter()
    monkeypatch.setattr("app.opencode.adapter.build_adapter", lambda _service_file=None: adapter)

    response = client.get("/api/v1/opencode/sessions")

    assert response.status_code == 503
    assert adapter.closed is True


def test_catalogue_scrubs_secrets(client):
    adapter = CatalogAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.get("/api/v1/opencode/providers/models")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["providers"][0]["models"][0]["id"] == "qwen"
        assert payload["default"] == {"providerID": "local", "modelID": "qwen"}
        assert "secret-value" not in response.text
        assert "must-not-leak" not in response.text
        assert "Authorization" not in response.text
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_catalogue_rejects_malformed_model_flags_and_limits(client):
    class MalformedCatalogAdapter(CatalogAdapter):
        def list_providers(self):
            return {
                "all": [{"id": "local", "name": "Local", "activation": "enabled"}],
                "connected": ["local"],
            }

        def list_models(self):
            return {
                "local": {
                    "qwen": {
                        "id": "qwen",
                        "name": "Qwen",
                        "enabled": "false",
                        "capabilities": {"tools": "yes", "input": "image", "output": ["text", 3]},
                        "limit": {"context": "4096", "output": -1},
                        "cost": [{"input": "free", "output": float("inf")}],
                    }
                }
            }

    adapter = MalformedCatalogAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.get("/api/v1/opencode/providers/models")
        assert response.status_code == 200, response.text
        model = response.json()["providers"][0]["models"][0]
        assert model["enabled"] is False
        assert model["capabilities"] == {"tools": False, "input": [], "output": ["text"]}
        assert model["context_limit"] is None
        assert model["output_limit"] is None
        assert model["cost_usd_per_million"] == {"input": None, "output": None}
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_model_selection_requires_catalogue_entry(client):
    adapter = CatalogAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        accepted = client.post(
            "/api/v1/opencode/sessions/session-1/model",
            json={"provider_id": "local", "model_id": "qwen"},
        )
        rejected = client.post(
            "/api/v1/opencode/sessions/session-1/model",
            json={"provider_id": "local", "model_id": "unknown"},
        )
        assert accepted.status_code == 200, accepted.text
        assert adapter.selected == ("session-1", "local", "qwen")
        assert rejected.status_code == 422
        assert adapter.selected == ("session-1", "local", "qwen")
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_agent_catalogue_filters_unselectable_profiles_and_private_config(client, tmp_path):
    adapter = CatalogAdapter()
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.get("/api/v1/opencode/agents")
        assert response.status_code == 200, response.text
        body = response.json()
        assert [item["id"] for item in body["items"]] == ["build"]
        assert "PRIVATE SYSTEM PROMPT" not in response.text
        assert "permissions" not in response.text
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_usage_exposes_only_valid_upstream_totals(client):
    adapter = UsageAdapter({
        "cost": 0.0125,
        "tokens": {
            "input": 1200,
            "output": 300,
            "reasoning": 40,
            "cache": {"read": 800, "write": 25},
        },
        "apiKey": "must-not-leak",
        "headers": {"Authorization": "must-not-leak"},
    })
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.get("/api/v1/opencode/sessions/session-usage/usage")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "session_id": "session-usage",
            "source": "OpenCode",
            "available": True,
            "reported_cost_usd": 0.0125,
            "tokens": {
                "input": 1200,
                "output": 300,
                "reasoning": 40,
                "cache_read": 800,
                "cache_write": 25,
            },
        }
        assert "must-not-leak" not in response.text
        assert adapter.closed is True
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_usage_reports_missing_and_rejects_invalid_numbers(client):
    adapter = UsageAdapter({
        "cost": float("nan"),
        "tokens": {"input": -1, "output": True, "reasoning": "unknown", "cache": {"read": -4, "write": False}},
    })
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        response = client.get("/api/v1/opencode/sessions/session-empty/usage")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "session_id": "session-empty",
            "source": "OpenCode",
            "available": False,
            "reported_cost_usd": None,
            "tokens": {
                "input": None,
                "output": None,
                "reasoning": None,
                "cache_read": None,
                "cache_write": None,
            },
        }
        adapter.raw = {}
        missing = client.get("/api/v1/opencode/sessions/session-empty/usage")
        assert missing.status_code == 200, missing.text
        assert missing.json()["available"] is False
        assert missing.json()["reported_cost_usd"] is None
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_session_usage_requires_authentication(anon_client):
    response = anon_client.get("/api/v1/opencode/sessions/session-usage/usage")
    assert response.status_code == 401


def _usage_session(session_id: str, raw: dict) -> OpenCodeSession:
    return OpenCodeSession(
        id=session_id,
        title="Must not be stored",
        directory="C:/private/workspace",
        project_id="project-private",
        agent="build",
        model_id="qwen",
        model_provider="local",
        outcome=None,
        created_at=None,
        updated_at=None,
        raw=raw,
    )


def test_usage_sync_persists_only_bounded_totals_and_is_idempotent(client):
    adapter = UsageAdapter({}, sessions=[
        _usage_session("session-usage-a", {
            "cost": 0.0125,
            "tokens": {"input": 1200, "output": 300, "reasoning": 40, "cache": {"read": 800, "write": 25}},
            "apiKey": "must-not-leak",
        }),
        _usage_session("session-usage-b", {"tokens": {"input": 10.5, "output": -1}}),
    ])
    client.app.dependency_overrides[get_opencode_adapter] = lambda: adapter
    try:
        synced = client.post("/api/v1/opencode/usage/sync?limit=2")
        assert synced.status_code == 200, synced.text
        assert synced.json()["synced_sessions"] == 2
        assert synced.json()["sessions_with_usage"] == 1
        assert synced.json()["totals"]["sessions"] == 2
        assert synced.json()["totals"]["reported_cost_usd"] == 0.0125
        assert synced.json()["totals"]["tokens"] == {
            "input": 1200,
            "output": 300,
            "reasoning": 40,
            "cache_read": 800,
            "cache_write": 25,
        }
        assert adapter.limit == 2
        assert adapter.closed is True

        stored = client.get("/api/v1/opencode/usage?limit=1")
        assert stored.status_code == 200, stored.text
        assert stored.json()["total_count"] == 2
        assert stored.json()["truncated"] is True
        assert stored.json()["totals"]["sessions_with_tokens"] == 1
        assert "must-not-leak" not in stored.text
        assert "private/workspace" not in stored.text
        assert "Must not be stored" not in stored.text
        assert "project-private" not in stored.text

        first = _usage_session("session-usage-a", {
            "cost": 0.02,
            "tokens": {"input": 1500},
        })
        adapter.sessions = [first]
        updated = client.post("/api/v1/opencode/usage/sync?limit=1")
        assert updated.status_code == 200, updated.text
        assert updated.json()["totals"]["sessions"] == 2
        assert updated.json()["totals"]["reported_cost_usd"] == 0.02
        assert updated.json()["totals"]["tokens"]["input"] == 1500
        assert client.app.state.db.fetch_one(
            "SELECT COUNT(*) AS n FROM opencode_usage_snapshots"
        )["n"] == 2
        assert client.app.state.db.fetch_one(
            "SELECT COUNT(*) AS n FROM audit_logs WHERE action='opencode.usage.sync'"
        )["n"] == 2
        assert client.app.state.db.fetch_one(
            "SELECT COUNT(*) AS n FROM events WHERE event_type='opencode.usage_synced'"
        )["n"] == 2
    finally:
        client.app.dependency_overrides.pop(get_opencode_adapter, None)


def test_usage_sync_requires_authentication(anon_client):
    response = anon_client.post("/api/v1/opencode/usage/sync")
    assert response.status_code == 401
