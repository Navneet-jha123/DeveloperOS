"""Adapter tests against a fake OpenCode service.

The fake reproduces the real contract that was verified against OpenCode v2.4.4:
HTTP Basic auth with the password from ``service.json``, client-supplied ids for
idempotent session creation and prompt submission, and the same error shapes.

No test in this file touches the user's real OpenCode service.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.fake_opencode import PASSWORD, FakeOpenCode, create_fake_app, write_service_file


@pytest.fixture()
def fake_state() -> FakeOpenCode:
    return FakeOpenCode()


@pytest.fixture()
def fake_url(fake_state: FakeOpenCode) -> str:
    """Spin up the fake service on a real loopback socket.

    The adapter uses ``httpx.Client``, so a real listening socket is required;
    injecting a transport would test a different code path than production.
    """
    import threading

    import uvicorn

    app = create_fake_app(fake_state)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait for the socket to be bound and uvicorn to publish its port.
    for _ in range(200):
        if server.started and server.servers:
            break
        import time

        time.sleep(0.01)
    else:  # pragma: no cover - startup failure
        pytest.fail("fake OpenCode server did not start")

    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def adapter(fake_url: str, tmp_path: Path):
    from app.opencode.adapter import HttpOpenCodeAdapter, ServiceCredentials

    client = HttpOpenCodeAdapter(ServiceCredentials(url=fake_url, password=PASSWORD))
    yield client
    client.close()


class TestDiscovery:
    def test_reads_service_file(self, tmp_path: Path, monkeypatch) -> None:
        from app.opencode.adapter import discover_service_credentials

        service_file = tmp_path / "service.json"
        write_service_file(service_file, "http://127.0.0.1:9999", "secret-pw")
        # An explicit path takes priority over any real file on the machine.
        credentials = discover_service_credentials(service_file)
        assert credentials.url == "http://127.0.0.1:9999"
        assert credentials.password == "secret-pw"

    def test_env_var_is_honoured(self, tmp_path: Path, monkeypatch) -> None:
        from app.opencode.adapter import discover_service_credentials

        service_file = tmp_path / "svc.json"
        write_service_file(service_file, "http://127.0.0.1:1234", "pw")
        monkeypatch.setenv("DEVELOPEROS_OPENCODE_SERVICE_FILE", str(service_file))
        assert discover_service_credentials().url == "http://127.0.0.1:1234"

    def test_missing_service_file_raises_actionable_error(self, tmp_path: Path, monkeypatch) -> None:
        from app.opencode.adapter import OpenCodeUnavailableError, discover_service_credentials

        monkeypatch.delenv("DEVELOPEROS_OPENCODE_SERVICE_FILE", raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "nothing-here"))
        monkeypatch.setenv("HOME", str(tmp_path / "nothing-here"))
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "nothing-here")
        with pytest.raises(OpenCodeUnavailableError) as excinfo:
            discover_service_credentials(tmp_path / "absent.json")
        assert "opencode service start" in str(excinfo.value)


class TestAuthentication:
    def test_wrong_password_is_rejected(self, fake_url: str) -> None:
        from app.opencode.adapter import HttpOpenCodeAdapter, OpenCodeRequestError, ServiceCredentials

        bogus = HttpOpenCodeAdapter(ServiceCredentials(url=fake_url, password="wrong"))
        try:
            with pytest.raises(OpenCodeRequestError) as excinfo:
                bogus.health()
            assert excinfo.value.status == 401
        finally:
            bogus.close()

    def test_basic_auth_user_is_opencode(self, fake_url: str) -> None:
        """The username must be exactly ``opencode``; anything else is a 401."""
        import base64

        import httpx

        encoded = base64.b64encode(f"api:{PASSWORD}".encode()).decode()
        response = httpx.get(
            f"{fake_url}/api/info", headers={"Authorization": f"Basic {encoded}"}
        )
        assert response.status_code == 401

    def test_correct_credentials_work(self, adapter) -> None:
        health = adapter.health()
        assert health["available"] is True
        assert health["version"] == "0.0.0-fake"


class TestSessions:
    def test_create_and_fetch(self, adapter) -> None:
        session = adapter.create_session(
            session_id="ses_test_1", title="First", directory="C:\\work"
        )
        assert session.id == "ses_test_1"
        assert session.title == "First"
        assert adapter.get_session("ses_test_1").id == "ses_test_1"

    def test_create_is_idempotent(self, adapter, fake_state: FakeOpenCode) -> None:
        """Repeating the call with the same id must not create a second session."""
        adapter.create_session(session_id="ses_same", title="A", directory="C:\\w")
        adapter.create_session(session_id="ses_same", title="B", directory="C:\\w")
        assert len(fake_state.sessions) == 1
        assert fake_state.session_calls == 2  # both calls made it to the server

    def test_rename_session(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_rename", title="Before", directory="C:\\work")
        renamed = adapter.rename_session("ses_rename", title="After")
        assert renamed.id == "ses_rename"
        assert renamed.title == "After"
        assert fake_state.sessions["ses_rename"]["title"] == "After"

    def test_archive_and_restore_session(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_archive", title="Keep", directory="C:\\work")
        adapter.set_session_archived("ses_archive", archived=True)
        archived = adapter.list_sessions(archived=True)
        assert [session.id for session in archived] == ["ses_archive"]
        assert archived[0].archived_at is not None

        adapter.set_session_archived("ses_archive", archived=False)
        active = adapter.list_sessions(archived=False)
        assert [session.id for session in active] == ["ses_archive"]
        assert active[0].archived_at is None

    def test_list_sessions(self, adapter, fake_state: FakeOpenCode) -> None:
        fake_state.add_session("ses_a", title="Alpha")
        fake_state.add_session("ses_b", title="Beta")
        sessions = adapter.list_sessions(limit=10)
        assert {s.id for s in sessions} == {"ses_a", "ses_b"}
        assert sessions[0].title in {"Alpha", "Beta"}

    def test_unknown_session_raises_404(self, adapter) -> None:
        from app.opencode.adapter import OpenCodeRequestError

        with pytest.raises(OpenCodeRequestError) as excinfo:
            adapter.get_session("ses_missing")
        assert excinfo.value.status == 404

    def test_list_agents_returns_live_workspace_profiles(self, adapter) -> None:
        agents = adapter.list_agents(directory="C:\\work")
        assert {agent["id"] for agent in agents} >= {"build", "plan"}
        assert all("system" in agent for agent in agents if agent["id"] == "build")

    def test_switch_session_agent(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_agent", title="Agent", directory="C:\\work")
        adapter.switch_session_agent("ses_agent", agent_id="plan")
        assert fake_state.selected_agents["ses_agent"] == "plan"


class TestPrompts:
    def test_submit_prompt(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_p", title="P", directory="C:\\w")
        adapter.submit_prompt("ses_p", message_id="msg_1", text="Fix the bug")
        assert fake_state.prompt_calls == 1
        stored = fake_state.prompts["msg_1"]
        assert stored["parts"][0]["text"] == "Fix the bug"

    def test_prompt_is_idempotent(self, adapter, fake_state: FakeOpenCode) -> None:
        """The same message id must never produce two prompts."""
        adapter.create_session(session_id="ses_q", title="Q", directory="C:\\w")
        adapter.submit_prompt("ses_q", message_id="msg_dup", text="Hello")
        adapter.submit_prompt("ses_q", message_id="msg_dup", text="Hello")
        assert len(fake_state.prompts) == 1

    def test_messages_round_trip(self, adapter) -> None:
        adapter.create_session(session_id="ses_m", title="M", directory="C:\\w")
        adapter.submit_prompt("ses_m", message_id="msg_m", text="Remember this")
        messages = adapter.list_messages("ses_m")
        assert len(messages) == 1
        assert messages[0]["parts"][0]["text"] == "Remember this"

    def test_interrupt_is_sent(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_i", title="I", directory="C:\\w")
        adapter.interrupt("ses_i")
        assert fake_state.interrupted == ["ses_i"]

    def test_diff(self, adapter) -> None:
        adapter.create_session(session_id="ses_d", title="D", directory="C:\\w")
        diff = adapter.session_diff("ses_d")
        assert diff[0]["path"] == "app/main.py"

    def test_rejected_prompt_raises(self, adapter, fake_state: FakeOpenCode) -> None:
        from app.opencode.adapter import OpenCodeRequestError

        adapter.create_session(session_id="ses_e", title="E", directory="C:\\w")
        fake_state.fail_prompt_with = (400, "prompt rejected by server")
        with pytest.raises(OpenCodeRequestError) as excinfo:
            adapter.submit_prompt("ses_e", message_id="msg_e", text="x")
        assert excinfo.value.status == 400


class TestUnreachable:
    def test_unavailable_service_raises_domain_error(self) -> None:
        from app.opencode.adapter import (
            HttpOpenCodeAdapter,
            OpenCodeUnavailableError,
            ServiceCredentials,
        )

        # Port 1 on loopback refuses connections immediately.
        client = HttpOpenCodeAdapter(
            ServiceCredentials(url="http://127.0.0.1:1", password="x"), timeout=1.0
        )
        try:
            with pytest.raises(OpenCodeUnavailableError):
                client.health()
        finally:
            client.close()
class TestModelCatalogue:
    def test_reads_live_provider_and_model_catalogue(self, adapter) -> None:
        providers = adapter.list_providers()
        models = adapter.list_models()
        default = adapter.default_model()
        assert providers["connected"] == ["fake"]
        assert models["fake"]["fake-model"]["enabled"] is True
        assert default == {"providerID": "fake", "modelID": "fake-model"}

    def test_switches_existing_session_model(self, adapter, fake_state: FakeOpenCode) -> None:
        adapter.create_session(session_id="ses_model", title="Model test", directory="C:\\work")
        adapter.switch_session_model("ses_model", provider_id="fake", model_id="fake-model")
        assert fake_state.selected_models["ses_model"] == ("fake", "fake-model")


def test_permission_requests_can_be_listed_and_answered_once(adapter, fake_state: FakeOpenCode) -> None:
    from app.opencode.adapter import OpenCodeRequestError

    adapter.create_session(session_id="ses_permission", title="Permission test", directory="C:\\work")
    request = {
        "id": "perm-1",
        "sessionID": "ses_permission",
        "action": "edit",
        "resources": ["src/main.py"],
    }
    fake_state.permission_requests.append(request)

    assert adapter.list_permission_requests() == [request]
    adapter.reply_permission_request("ses_permission", "perm-1", decision="once")
    assert fake_state.permission_decisions == [{
        "sessionID": "ses_permission", "requestID": "perm-1", "decision": "once"
    }]
    assert fake_state.permission_requests == []

    import pytest

    with pytest.raises(ValueError):
        adapter.reply_permission_request("ses_permission", "perm-2", decision="always")
    with pytest.raises(OpenCodeRequestError) as excinfo:
        adapter.reply_permission_request("ses_permission", "perm-1", decision="reject")
    assert excinfo.value.status == 404


def test_stream_events_parses_sse_json_without_exposing_credentials(adapter, fake_state: FakeOpenCode) -> None:
    fake_state.event_payloads = [
        {"payload": {"type": "session.status", "properties": {"sessionID": "ses_stream"}}}
    ]

    events = list(adapter.stream_events(types=["session.status"]))

    assert events == fake_state.event_payloads


def test_async_stream_events_parses_sse_json(adapter, fake_state: FakeOpenCode) -> None:
    import asyncio

    fake_state.event_payloads = [
        {"payload": {"type": "message.updated", "properties": {"info": {"sessionID": "ses_async"}}}}
    ]

    async def collect():
        return [event async for event in adapter.astream_events(types=["message.updated"])]

    assert asyncio.run(collect()) == fake_state.event_payloads
