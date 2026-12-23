"""Authenticated local documentation indexing and project-isolation tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def _index(client: TestClient, project_id: str, root: Path):
    return client.post(
        f"/api/v1/projects/{project_id}/documents/index",
        json={"workspace_path": str(root)},
    )


def test_indexes_safe_documentation_and_searches_only_selected_project(
    client: TestClient, project: dict, workspace: Path
) -> None:
    docs = workspace / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("Operator guide\nUse local mode for offline work.\n", encoding="utf-8")
    (docs / "secret-notes.md").write_text("private-token=do-not-index", encoding="utf-8")
    (docs / ".hidden.md").write_text("hidden material", encoding="utf-8")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "ignored.md").write_text("dependency docs", encoding="utf-8")

    indexed = _index(client, project["id"], workspace)
    assert indexed.status_code == 200, indexed.text
    assert indexed.json()["indexed_count"] == 1

    listed = client.get(f"/api/v1/projects/{project['id']}/documents")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    document = listed.json()["items"][0]
    assert document["relative_path"] == "docs/guide.md"
    assert "workspace_path" not in document
    assert "content" not in document

    found = client.get(
        f"/api/v1/projects/{project['id']}/documents/search",
        params={"query": "LOCAL MODE"},
    )
    assert found.status_code == 200
    assert found.json()["count"] == 1
    assert found.json()["items"][0]["id"] == document["id"]
    assert "local mode" in found.json()["items"][0]["snippet"]

    detail = client.get(f"/api/v1/projects/{project['id']}/documents/{document['id']}")
    assert detail.status_code == 200
    assert "offline work" in detail.json()["content"]

    other = client.post("/api/v1/projects", json={"name": "Other project"}).json()
    isolated = client.get(
        f"/api/v1/projects/{other['id']}/documents/search",
        params={"query": "local mode"},
    )
    assert isolated.status_code == 200
    assert isolated.json()["items"] == []


def test_document_index_is_idempotent_and_updates_changed_content(
    client: TestClient, project: dict, workspace: Path
) -> None:
    root = workspace / "docs"
    root.mkdir()
    source = root / "readme.md"
    source.write_text("First version.", encoding="utf-8")

    first = _index(client, project["id"], workspace).json()
    assert first["indexed_count"] == 1
    repeated = _index(client, project["id"], workspace).json()
    assert repeated["indexed_count"] == 0
    assert repeated["unchanged_count"] == 1

    source.write_text("Updated version.", encoding="utf-8")
    updated = _index(client, project["id"], workspace).json()
    assert updated["indexed_count"] == 1
    assert updated["unchanged_count"] == 0
    rows = client.get(f"/api/v1/projects/{project['id']}/documents").json()["items"]
    assert len(rows) == 1
    content = client.get(f"/api/v1/projects/{project['id']}/documents/{rows[0]['id']}").json()["content"]
    assert content == "Updated version."
    current = client.get(
        f"/api/v1/projects/{project['id']}/documents/search",
        params={"query": "updated version"},
    )
    stale = client.get(
        f"/api/v1/projects/{project['id']}/documents/search",
        params={"query": "first version"},
    )
    assert current.status_code == stale.status_code == 200
    assert [item["id"] for item in current.json()["items"]] == [rows[0]["id"]]
    assert stale.json()["items"] == []


def test_document_search_quotes_fts_syntax_as_plain_search_text(
    client: TestClient, project: dict, workspace: Path
) -> None:
    docs = workspace / "docs"
    docs.mkdir()
    (docs / "search.md").write_text('A literal alpha "beta" phrase.', encoding="utf-8")
    indexed = _index(client, project["id"], workspace)
    assert indexed.status_code == 200

    response = client.get(
        f"/api/v1/projects/{project['id']}/documents/search",
        params={"query": 'alpha "beta"'},
    )
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 1
    assert "alpha" in response.json()["items"][0]["snippet"].casefold()


def test_document_index_rejects_paths_outside_configured_workspace(
    client: TestClient, project: dict, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    response = _index(client, project["id"], outside)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PATH_NOT_ALLOWED"


def test_document_index_obeys_project_workspace_binding(
    client: TestClient, workspace: Path
) -> None:
    project_root = workspace / "bound-project"
    other_root = workspace / "other-project"
    project_root.mkdir()
    other_root.mkdir()
    project = client.post(
        "/api/v1/projects",
        json={"name": "Bound project", "local_path": str(project_root)},
    ).json()
    response = _index(client, project["id"], other_root)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PROJECT_WORKSPACE_MISMATCH"


def test_document_index_enforces_file_size_limit_and_requires_auth(
    client: TestClient, anon_client: TestClient, project: dict, workspace: Path
) -> None:
    docs = workspace / "docs"
    docs.mkdir()
    (docs / "too-large.md").write_text("x" * (256 * 1024 + 1), encoding="utf-8")
    result = _index(client, project["id"], workspace)
    assert result.status_code == 200
    assert result.json()["indexed_count"] == 0
    assert result.json()["skipped_count"] == 1

    authorization = anon_client.headers.pop("Authorization", None)
    try:
        anon = anon_client.post(
            f"/api/v1/projects/{project['id']}/documents/index",
            json={"workspace_path": str(workspace)},
        )
        assert anon.status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization
