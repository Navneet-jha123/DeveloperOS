"""Cross-module search returns bounded display metadata behind auth."""

from __future__ import annotations


def test_search_finds_project_task_and_project_memory(client, project):
    client.post(
        "/api/v1/tasks",
        params={"project_id": project["id"]},
        json={"title": "Searchable local task", "description": "A private prompt-like string"},
    )
    client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "NOTE", "title": "Searchable memory", "content": "Local-only context"},
    )

    response = client.get("/api/v1/search", params={"q": "Searchable"})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {item["kind"] for item in items} >= {"task", "memory"}
    assert all(set(item) == {"kind", "id", "title", "detail", "updated_at"} for item in items)


def test_search_treats_wildcards_as_literal_and_bounds_results(client, project):
    client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "NOTE", "title": "literal 100% marker", "content": "Exact text"},
    )
    assert len(client.get("/api/v1/search", params={"q": "100%", "limit": 1}).json()["items"]) == 1
    assert client.get("/api/v1/search", params={"q": "x"}).status_code == 422


def test_cross_module_search_surfaces_document_titles_without_body_text(
    client, project, workspace
):
    from pathlib import Path

    docs = Path(workspace) / "docs"
    docs.mkdir()
    (docs / "architecture-guide.md").write_text(
        "Document body contains private phrase cobalt-river-731.", encoding="utf-8"
    )
    indexed = client.post(
        f"/api/v1/projects/{project['id']}/documents/index",
        json={"workspace_path": str(workspace)},
    )
    assert indexed.status_code == 200

    by_title = client.get("/api/v1/search", params={"q": "architecture-guide"})
    assert by_title.status_code == 200
    item = next(result for result in by_title.json()["items"] if result["kind"] == "document")
    assert item["detail"] == "docs/architecture-guide.md"
    assert "cobalt-river-731" not in by_title.text

    body_only = client.get("/api/v1/search", params={"q": "cobalt-river-731"})
    assert all(result["kind"] != "document" for result in body_only.json()["items"])


def test_search_finds_learning_revisions_and_assessments(client, project):
    skill = client.post("/api/v1/learning/skills", json={"name": "Searchable skill", "project_id": project["id"]}).json()
    plan = client.post("/api/v1/learning/plans", json={"title": "Searchable plan", "objective": "Search practice", "project_id": project["id"], "skill_id": skill["id"]}).json()
    revision = client.post("/api/v1/learning/revisions", json={"skill_id": skill["id"], "plan_id": plan["id"], "title": "Searchable revision", "due_at": "2030-02-03"}).json()
    assessment = client.post("/api/v1/learning/assessments", json={"skill_id": skill["id"], "plan_id": plan["id"], "score": 74, "summary": "Searchable assessment note"}).json()

    revision_results = client.get("/api/v1/search", params={"q": "revision"}).json()["items"]
    assessment_results = client.get("/api/v1/search", params={"q": "assessment note"}).json()["items"]
    assert any(item["id"] == revision["id"] and item["kind"] == "learning" for item in revision_results)
    assert any(item["id"] == assessment["id"] and item["kind"] == "learning" for item in assessment_results)
