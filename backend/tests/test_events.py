"""Event log, REST replay and WebSocket streaming.

The replay guarantee is the important one: on a bad connection a client must be
able to reconnect and receive exactly what it missed, without duplicates.
"""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def events(client: TestClient, project: dict):
    """The app's event service, already wired to the same database."""
    return client.app.state.events


class TestEventLog:
    def test_sequence_is_monotonic(self, events) -> None:
        first = events.emit(channel="test", event_type="a")
        second = events.emit(channel="test", event_type="b")
        third = events.emit(channel="test", event_type="c")
        assert first < second < third

    def test_latest_seq(self, events) -> None:
        events.emit(channel="test", event_type="x")
        latest = events.latest_seq()
        events.emit(channel="test", event_type="y")
        assert events.latest_seq() > latest

    def test_replay_returns_only_newer_events(self, events) -> None:
        first = events.emit(channel="test", event_type="one")
        events.emit(channel="test", event_type="two")
        events.emit(channel="test", event_type="three")

        replayed = events.replay(since=first)
        assert [e.event_type for e in replayed] == ["two", "three"]

    def test_replay_can_filter_by_channel(self, events) -> None:
        events.emit(channel="alpha", event_type="a1")
        events.emit(channel="beta", event_type="b1")
        assert [e.event_type for e in events.replay(since=0, channel="alpha")] == ["a1"]

    def test_events_survive_restart(self, settings, client: TestClient) -> None:
        """The replay log is the database, so a restart loses nothing."""
        from contextlib import contextmanager

        from app.core.logging import reset_logging_for_tests
        from app.main import create_app

        client.app.state.events.emit(channel="persist", event_type="before-restart")
        seq = client.app.state.events.latest_seq()

        reset_logging_for_tests()
        with TestClient(create_app(settings)) as second:
            replayed = second.app.state.events.replay(since=0, channel="persist")
            assert [e.event_type for e in replayed] == ["before-restart"]
            assert second.app.state.events.latest_seq() == seq


class TestReplayEndpoint:
    def test_requires_auth(self, anon_client: TestClient) -> None:
        assert anon_client.get("/api/v1/events").status_code == 401

    def test_returns_events_and_latest_seq(
        self, client: TestClient, events
    ) -> None:
        events.emit(channel="api", event_type="ping")
        body = client.get("/api/v1/events", params={"since": 0}).json()
        assert body["latest_seq"] >= 1
        assert any(item["type"] == "ping" for item in body["items"])
        assert body["count"] == len(body["items"])

    def test_since_excludes_delivered_events(self, client: TestClient, events) -> None:
        events.emit(channel="api", event_type="old")
        boundary = events.latest_seq()
        events.emit(channel="api", event_type="new")

        body = client.get("/api/v1/events", params={"since": boundary}).json()
        types = [item["type"] for item in body["items"]]
        assert "new" in types
        assert "old" not in types


class TestWebSocket:
    def _url(self, token: str, since: int = 0) -> str:
        return f"/api/v1/ws/events?token={token}&since={since}"

    def test_rejects_missing_token(self, anon_client: TestClient) -> None:
        from starlette.websockets import WebSocketDisconnect

        with pytest.raises(WebSocketDisconnect):
            with anon_client.websocket_connect("/api/v1/ws/events") as ws:
                ws.receive_json()

    def test_rejects_bad_token(self, anon_client: TestClient) -> None:
        from starlette.websockets import WebSocketDisconnect

        with pytest.raises(WebSocketDisconnect):
            with anon_client.websocket_connect(
                "/api/v1/ws/events?token=nonsense"
            ) as ws:
                ws.receive_json()

    def test_replays_backlog_then_announces_ready(self, client: TestClient, events) -> None:
        events.emit(channel="ws", event_type="historic-1")
        events.emit(channel="ws", event_type="historic-2")

        token = client.headers["Authorization"].split(" ", 1)[1]
        with client.websocket_connect(self._url(token, since=0)) as ws:
            received = [ws.receive_json() for _ in range(3)]
            types = [item["type"] for item in received]
            assert "historic-1" in types
            assert "historic-2" in types
            assert received[-1]["type"] == "stream.ready"
            # Sequence numbers are strictly increasing across the replay.
            seqs = [item["seq"] for item in received if "seq" in item]
            assert seqs == sorted(seqs)
            assert len(seqs) == len(set(seqs))

    def test_since_skips_old_events(self, client: TestClient, events) -> None:
        events.emit(channel="ws", event_type="ancient")
        boundary = events.latest_seq()
        events.emit(channel="ws", event_type="fresh")

        token = client.headers["Authorization"].split(" ", 1)[1]
        with client.websocket_connect(self._url(token, since=boundary)) as ws:
            first = ws.receive_json()
            assert first["type"] == "fresh"

    def test_receives_live_event_after_ready(self, client: TestClient) -> None:
        token = client.headers["Authorization"].split(" ", 1)[1]
        with client.websocket_connect(self._url(token, since=0)) as ws:
            assert ws.receive_json()["type"] == "stream.ready"
            publisher = threading.Thread(
                target=lambda: client.app.state.events.emit(channel="ws", event_type="live-push"),
                daemon=True,
            )
            publisher.start()
            publisher.join(timeout=2)
            assert not publisher.is_alive()
            pushed = ws.receive_json()
            assert pushed["type"] == "live-push"
            assert pushed["channel"] == "ws"
