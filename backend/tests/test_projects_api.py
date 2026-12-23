"""Project API tests."""

from __future__ import annotations


def test_create_project_returns_expected_shape(client) -> None:
    response = client.post(
        "/api/v1/projects",
        json={"name": "Developer OS", "description": "Platform", "tags": ["Core", "core"]},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["id"].startswith("prj_")
    assert body["key"] == "developer-os"
    assert body["status"] == "ACTIVE"
    assert body["tags"] == ["core"], "tags are de-duplicated and lowercased"
    assert body["archived_at"] is None


def test_create_project_derives_unique_keys(client) -> None:
    first = client.post("/api/v1/projects", json={"name": "Same Name"}).json()
    second = client.post("/api/v1/projects", json={"name": "Same Name"}).json()
    assert first["key"] == "same-name"
    assert second["key"] == "same-name-2"


def test_create_project_with_explicit_key(client) -> None:
    response = client.post("/api/v1/projects", json={"name": "Alpha", "key": "alpha-one"})
    assert response.status_code == 201
    assert response.json()["key"] == "alpha-one"


def test_key_must_be_slug_shaped(client) -> None:
    response = client.post("/api/v1/projects", json={"name": "Bad", "key": "Not A Slug"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_retrieve_project_includes_task_counts(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Counted"}).json()
    client.post(
        "/api/v1/tasks", params={"project_id": created["id"]}, json={"title": "One"}
    )
    response = client.get(f"/api/v1/projects/{created['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["task_counts"]["CREATED"] == 1
    assert body["open_task_count"] == 1


def test_unknown_project_returns_404(client) -> None:
    response = client.get("/api/v1/projects/prj_missing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROJECT_NOT_FOUND"


def test_list_projects_supports_pagination_and_filtering(client) -> None:
    for name in ("Alpha", "Beta", "Gamma"):
        client.post("/api/v1/projects", json={"name": name})

    page = client.get("/api/v1/projects", params={"limit": 2, "offset": 0}).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert page["limit"] == 2

    archived = client.get("/api/v1/projects", params={"status": "ARCHIVED"}).json()
    assert archived["total"] == 0

    search = client.get("/api/v1/projects", params={"search": "beta"}).json()
    assert search["total"] == 1
    assert search["items"][0]["name"] == "Beta"


def test_update_project_only_touches_supplied_fields(client, project) -> None:
    response = client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"description": "Updated description"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["description"] == "Updated description"
    assert body["name"] == project["name"]
    assert body["updated_at"] >= project["updated_at"]


def test_update_rejects_unknown_fields(client, project) -> None:
    response = client.patch(f"/api/v1/projects/{project['id']}", json={"owner": "me"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_blank_project_name_is_rejected(client) -> None:
    response = client.post("/api/v1/projects", json={"name": "   "})
    assert response.status_code == 422


def test_archive_project(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Disposable"}).json()
    response = client.post(f"/api/v1/projects/{created['id']}/archive")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ARCHIVED"
    assert body["archived_at"] is not None


def test_archive_refuses_project_with_open_tasks(client, project) -> None:
    client.post("/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Open"})
    response = client.post(f"/api/v1/projects/{project['id']}/archive")
    assert response.status_code == 409
    body = response.json()
    assert body["error"]["code"] == "PROJECT_HAS_ACTIVE_TASKS"
    assert body["error"]["details"]["open_task_count"] == 1


def test_archive_with_force_succeeds(client, project) -> None:
    client.post("/api/v1/tasks", params={"project_id": project["id"]}, json={"title": "Open"})
    response = client.post(f"/api/v1/projects/{project['id']}/archive", params={"force": True})
    assert response.status_code == 200
    assert response.json()["status"] == "ARCHIVED"


def test_archived_project_is_read_only(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Frozen"}).json()
    client.post(f"/api/v1/projects/{created['id']}/archive")

    update = client.patch(f"/api/v1/projects/{created['id']}", json={"name": "Thawed"})
    assert update.status_code == 409
    assert update.json()["error"]["code"] == "PROJECT_ARCHIVED"

    task = client.post(
        "/api/v1/tasks", params={"project_id": created["id"]}, json={"title": "Blocked"}
    )
    assert task.status_code == 409
    assert task.json()["error"]["code"] == "PROJECT_ARCHIVED"


def test_archiving_twice_is_a_conflict(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Twice"}).json()
    client.post(f"/api/v1/projects/{created['id']}/archive")
    response = client.post(f"/api/v1/projects/{created['id']}/archive")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PROJECT_ALREADY_ARCHIVED"


def test_archive_writes_an_audit_entry(client) -> None:
    created = client.post("/api/v1/projects", json={"name": "Audited"}).json()
    client.post(f"/api/v1/projects/{created['id']}/archive")

    db = client.app.state.db
    row = db.fetch_one(
        "SELECT * FROM audit_logs WHERE entity_id = ? AND action = 'project.archive'",
        (created["id"],),
    )
    assert row is not None
    assert row["entity_type"] == "project"
