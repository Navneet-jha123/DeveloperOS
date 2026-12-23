"""Health and database initialisation tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.core.config import Settings
from app.database.connection import Database
from app.database.migrations import LATEST_VERSION, MIGRATIONS, apply_migrations


def test_health_returns_ok(client) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "Developer OS"


def test_readiness_reports_schema_version(client, settings: Settings) -> None:
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"]["integrity"] == "ok"
    assert body["database"]["schema_version"] == LATEST_VERSION
    assert Path(body["database"]["path"]) == settings.database_path


def test_authenticated_service_status_reports_live_workers_without_paths(client, anon_client) -> None:
    response = client.get("/api/v1/system/services")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "HEALTHY"
    assert body["database"] == {"status": "HEALTHY", "integrity": "ok"}
    assert body["workers"]["status"] == "HEALTHY"
    assert {worker["name"] for worker in body["workers"]["items"]} == {
        "reminder_scheduler",
        "execution_monitor",
        "opencode_event_monitor",
        "resource_monitor",
    }
    assert all(worker["status"] == "RUNNING" for worker in body["workers"]["items"])
    assert body["opencode_status_endpoint"] == "/api/v1/opencode/status"
    assert "path" not in body["database"]

    token = anon_client.headers.pop("Authorization", None)
    try:
        denied = anon_client.get("/api/v1/system/services")
        assert denied.status_code == 401
    finally:
        if token is not None:
            anon_client.headers["Authorization"] = token


def test_service_status_marks_failed_worker_degraded_without_leaking_exception(client) -> None:
    class FailedWorker:
        @staticmethod
        def done() -> bool:
            return True

        @staticmethod
        def cancelled() -> bool:
            return False

        @staticmethod
        def exception() -> RuntimeError:
            return RuntimeError("private worker detail")

    previous = client.app.state.background_workers
    client.app.state.background_workers = {"execution_monitor": FailedWorker()}
    try:
        response = client.get("/api/v1/system/services")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "DEGRADED"
        assert body["workers"] == {
            "status": "DEGRADED",
            "items": [{"name": "execution_monitor", "status": "FAILED"}],
        }
        assert "private worker detail" not in response.text
    finally:
        client.app.state.background_workers = previous


def test_resource_snapshot_reports_memory_and_storage_without_paths(client) -> None:
    response = client.get("/api/v1/system/resources")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["memory"]["total_bytes"] is None or body["memory"]["total_bytes"] > 0
    assert body["storage"]["total_bytes"] > 0
    assert body["storage"]["database_bytes"] > 0
    assert "path" not in body["storage"]
    assert body["sampled_at"]


def test_resource_samples_are_explicit_persisted_and_audited(client, anon_client) -> None:
    db: Database = client.app.state.db
    assert db.fetch_one("SELECT COUNT(*) AS n FROM system_resource_samples")["n"] == 0

    first = client.post("/api/v1/system/resources/samples")
    assert first.status_code == 201, first.text
    assert first.json()["id"] > 0
    assert first.json()["memory"] and first.json()["storage"]
    assert "path" not in first.json()["storage"]

    second = client.post("/api/v1/system/resources/samples")
    assert second.status_code == 201, second.text
    history = client.get("/api/v1/system/resources/samples", params={"limit": 1})
    assert history.status_code == 200, history.text
    assert history.json()["total_count"] == 2
    assert history.json()["truncated"] is True
    assert [item["id"] for item in history.json()["items"]] == [second.json()["id"]]
    assert "actor" not in history.json()["items"][0]

    audit = db.fetch_one(
        "SELECT action,entity_id FROM audit_logs WHERE entity_type='system_resource_sample' "
        "ORDER BY id DESC LIMIT 1"
    )
    assert tuple(audit) == ("system.resources.sample", str(second.json()["id"]))
    events = client.get("/api/v1/events", params={"since": 0}).json()["items"]
    event = next(
        item for item in events
        if item["type"] == "system.resources_sampled"
        and item["payload"]["sample_id"] == second.json()["id"]
    )
    assert event["payload"]["sample_id"] == second.json()["id"]
    authorization = anon_client.headers.pop("Authorization", None)
    try:
        assert anon_client.get("/api/v1/system/resources/samples").status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization


def test_resource_thresholds_are_owner_session_configurable_and_idempotent(client):
    path = "/api/v1/system/resources/thresholds"
    initial = client.get(path)
    assert initial.status_code == 200, initial.text
    assert initial.json() == {
        "metrics": {"memory_used_percent": None, "disk_used_percent": None},
        "configured_count": 0,
    }
    token = client.headers.pop("Authorization")
    try:
        assert client.get(path).status_code == 401
    finally:
        client.headers["Authorization"] = token

    configured = client.patch(path, json={
        "memory_used_percent": 82.5,
        "disk_used_percent": 90,
    })
    assert configured.status_code == 200, configured.text
    assert configured.json()["changed"] is True
    assert configured.json()["configured_count"] == 2
    assert configured.json()["metrics"]["memory_used_percent"]["recovery_percent"] == 80.5

    # Omitted metrics retain their existing configuration on PATCH.
    partial = client.patch(path, json={"memory_used_percent": 85})
    assert partial.status_code == 200
    assert partial.json()["changed"] is True
    assert partial.json()["metrics"]["disk_used_percent"]["threshold_percent"] == 90

    latest_event = client.app.state.events.latest_seq()
    noop = client.patch(path, json={"memory_used_percent": 85})
    assert noop.status_code == 200
    assert noop.json()["changed"] is False
    assert client.app.state.events.latest_seq() == latest_event

    assert client.patch(path, json={}).status_code == 422
    assert client.patch(path, json={"memory_used_percent": 4.9}).status_code == 422
    assert client.patch(path, json={"disk_used_percent": 100.1}).status_code == 422
    assert client.patch(path, json={"cpu_used_percent": 80}).status_code == 422

    code = client.post("/api/v1/pairing/code").json()["code"]
    paired = client.post(
        "/api/v1/pairing/redeem",
        json={"code": code, "device_name": "Resource threshold test", "platform": "android"},
    ).json()
    device = {"Authorization": f"Bearer {paired['token']}"}
    forbidden = client.patch(path, headers=device, json={"memory_used_percent": None})
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "DEVICE_SESSION_FORBIDDEN"

    disabled = client.patch(path, json={"memory_used_percent": None})
    assert disabled.status_code == 200
    assert disabled.json()["changed"] is True
    assert disabled.json()["metrics"]["memory_used_percent"] is None
    assert disabled.json()["metrics"]["disk_used_percent"]["threshold_percent"] == 90


def test_resource_samples_emit_deduplicated_threshold_and_recovery_notifications(
    client, monkeypatch
):
    import app.services.resources as resources_module

    path = "/api/v1/system/resources/thresholds"
    configured = client.patch(path, json={
        "memory_used_percent": 80,
        "disk_used_percent": 90,
    })
    assert configured.status_code == 200, configured.text

    current = {"memory": 85.0, "disk": 95.0}

    def snapshot(_db, _settings):
        return {
            "platform": "test",
            "sampled_at": "2026-12-17T10:00:00.000+00:00",
            "memory": {
                "total_bytes": 1000,
                "available_bytes": 1000 - int(current["memory"] * 10),
                "used_percent": current["memory"],
            },
            "storage": {
                "total_bytes": 1000,
                "used_bytes": int(current["disk"] * 10),
                "free_bytes": 1000 - int(current["disk"] * 10),
                "used_percent": current["disk"],
                "developer_os_bytes": 10,
                "database_bytes": 10,
                "database_wal_bytes": 0,
                "backup_bytes": 0,
            },
        }

    monkeypatch.setattr(resources_module, "resource_snapshot", snapshot)

    first = client.post("/api/v1/system/resources/samples")
    assert first.status_code == 201, first.text
    assert {item["state"] for item in first.json()["alerts"]} == {"EXCEEDED"}
    assert len(first.json()["alerts"]) == 2
    first_inbox = client.get("/api/v1/notifications", params={"unread_only": True}).json()
    assert first_inbox["unread_count"] == 2
    assert {item["category"] for item in first_inbox["items"]} == {"system"}
    assert {item["source_type"] for item in first_inbox["items"]} == {"resource_threshold"}

    repeat = client.post("/api/v1/system/resources/samples")
    assert repeat.status_code == 201
    assert repeat.json()["alerts"] == []
    assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 2

    current.update(memory=78.0, disk=88.0)
    recovered = client.post("/api/v1/system/resources/samples")
    assert recovered.status_code == 201
    assert {item["state"] for item in recovered.json()["alerts"]} == {"RECOVERED"}
    assert len(recovered.json()["alerts"]) == 2
    state = client.get(path).json()["metrics"]
    assert state["memory_used_percent"]["breached"] is False
    assert state["disk_used_percent"]["breached"] is False
    recovered_inbox = client.get("/api/v1/notifications", params={"unread_only": True}).json()
    assert recovered_inbox["unread_count"] == 4
    assert sum(item["tone"] == "ok" for item in recovered_inbox["items"]) == 2

    current.update(memory=85.0, disk=95.0)
    breached_again = client.post("/api/v1/system/resources/samples")
    assert breached_again.status_code == 201
    assert {item["state"] for item in breached_again.json()["alerts"]} == {"EXCEEDED"}
    assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 6


def test_unknown_resource_reading_does_not_clear_a_breach(client, monkeypatch):
    import app.services.resources as resources_module

    path = "/api/v1/system/resources/thresholds"
    assert client.patch(path, json={"memory_used_percent": 75}).status_code == 200
    current = {"memory": 90.0, "disk": 40.0}

    def snapshot(_db, _settings):
        return {
            "platform": "test",
            "sampled_at": "2026-12-17T10:00:00.000+00:00",
            "memory": {
                "total_bytes": 100,
                "available_bytes": None if current["memory"] is None else 100 - int(current["memory"]),
                "used_percent": current["memory"],
            },
            "storage": {
                "total_bytes": 100, "used_bytes": 40, "free_bytes": 60,
                "used_percent": current["disk"], "developer_os_bytes": 1,
                "database_bytes": 1, "database_wal_bytes": 0, "backup_bytes": 0,
            },
        }

    monkeypatch.setattr(resources_module, "resource_snapshot", snapshot)
    raised = client.post("/api/v1/system/resources/samples")
    assert raised.status_code == 201
    assert raised.json()["alerts"][0]["state"] == "EXCEEDED"

    current["memory"] = None
    unavailable = client.post("/api/v1/system/resources/samples")
    assert unavailable.status_code == 201
    assert unavailable.json()["alerts"] == []
    state = client.get(path).json()["metrics"]["memory_used_percent"]
    assert state["breached"] is True
    assert state["observed_percent"] == 90


def test_scheduled_resource_sample_uses_system_actor_and_safe_audit_event(client) -> None:
    db = client.app.state.db
    settings = client.app.state.settings
    from app.services.resources import record_resource_sample

    result = record_resource_sample(
        db,
        settings,
        client.app.state.audit_service,
        client.app.state.events,
        actor="system",
    )
    row = db.fetch_one(
        "SELECT actor,memory_total_bytes,disk_total_bytes FROM system_resource_samples WHERE id=?",
        (result["id"],),
    )
    assert tuple(row) == (
        "system",
        result["memory"]["total_bytes"],
        result["storage"]["total_bytes"],
    )
    audit = db.fetch_one(
        "SELECT source,detail FROM audit_logs WHERE entity_type='system_resource_sample' "
        "AND entity_id=? ORDER BY id DESC LIMIT 1",
        (str(result["id"]),),
    )
    assert audit["source"] == "scheduler"
    assert "path" not in audit["detail"].lower()
    event = next(
        item for item in client.get("/api/v1/events", params={"since": 0}).json()["items"]
        if item["type"] == "system.resources_sampled"
        and item["payload"]["sample_id"] == result["id"]
    )
    assert set(event["payload"]) == {"sample_id", "sampled_at"}


def test_resource_sample_retention_keeps_latest_thousand(client) -> None:
    db: Database = client.app.state.db
    baseline = (
        "2026-12-01T00:00:00.000+00:00", "owner_test", 100, 50, 50.0,
        100, 50, 50, 50.0, 1, 1, 0, 0,
    )
    with db.transaction() as conn:
        conn.executemany(
            "INSERT INTO system_resource_samples("
            "sampled_at,actor,memory_total_bytes,memory_available_bytes,memory_used_percent,"
            "disk_total_bytes,disk_used_bytes,disk_free_bytes,disk_used_percent,runtime_bytes,"
            "database_bytes,database_wal_bytes,backup_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [baseline] * 1000,
        )

    sample = client.post("/api/v1/system/resources/samples")
    assert sample.status_code == 201, sample.text
    summary = db.fetch_one(
        "SELECT COUNT(*) AS total,MIN(id) AS oldest,MAX(id) AS newest FROM system_resource_samples"
    )
    assert tuple(summary) == (1000, 2, sample.json()["id"])


def test_background_resource_monitor_records_system_samples_and_cancels_cleanly(
    client, monkeypatch
) -> None:
    import app.main as main_module

    sampled_actors: list[str] = []

    def record_sample(*args, **kwargs):
        sampled_actors.append(kwargs["actor"])
        return {"id": len(sampled_actors)}

    monkeypatch.setattr(main_module, "record_resource_sample", record_sample)

    async def exercise_worker() -> None:
        worker = asyncio.create_task(
            main_module._run_resource_monitor(
                client.app.state.db,
                client.app.state.settings,
                client.app.state.audit_service,
                client.app.state.events,
                poll_seconds=0.01,
            )
        )
        await asyncio.sleep(0.035)
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            return
        raise AssertionError("resource monitor should stop when its app shuts down")

    asyncio.run(exercise_worker())
    assert sampled_actors
    assert set(sampled_actors) == {"system"}


def test_database_file_is_created(client, settings: Settings) -> None:
    assert settings.database_path.exists()


def test_all_required_tables_exist(client) -> None:
    db: Database = client.app.state.db
    rows = db.fetch_all("SELECT name FROM sqlite_master WHERE type = 'table'")
    tables = {row["name"] for row in rows}
    required = {
        "projects",
        "tasks",
        "task_events",
        "modules",
        "approvals",
        "audit_logs",
        "schema_migrations",
    }
    assert required.issubset(tables)


def test_wal_mode_enabled(client) -> None:
    db: Database = client.app.state.db
    row = db.fetch_one("PRAGMA journal_mode")
    assert str(row[0]).lower() == "wal"


def test_foreign_keys_enforced(client) -> None:
    db: Database = client.app.state.db
    row = db.fetch_one("PRAGMA foreign_keys")
    assert int(row[0]) == 1


def test_modules_are_seeded(client) -> None:
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    db: Database = client.app.state.db
    row = db.fetch_one("SELECT COUNT(*) AS n FROM modules")
    assert int(row["n"]) == 12


def test_migrations_are_idempotent(tmp_path) -> None:
    settings = Settings(
        runtime_root=tmp_path / "runtime", log_to_file=False, _env_file=None
    )
    db = Database(settings)
    first = apply_migrations(db)
    second = apply_migrations(db)
    assert first == [m.version for m in MIGRATIONS]
    assert second == []
    assert db.schema_version() == LATEST_VERSION


def test_database_detects_foreign_key_violation(client) -> None:
    """A task pointing at a missing project must be rejected by SQLite."""
    db: Database = client.app.state.db
    from app.core.errors import DatabaseError
    import pytest

    with pytest.raises(DatabaseError):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO tasks (id, project_id, title, created_at, updated_at) "
                "VALUES ('tsk_orphan', 'prj_missing', 'orphan', 'now', 'now')"
            )
