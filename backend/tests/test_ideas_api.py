"""Project-idea intake, user-scored evidence reviews and plan handoff."""

from fastapi.testclient import TestClient


def _create(client: TestClient, project_id: str | None = None):
    return client.post(
        "/api/v1/ideas",
        json={
            "title": "Local study planner",
            "problem_statement": "Learners lose track of small daily practice tasks.",
            "target_users": "Independent learners",
            "proposed_solution": "A local planner that links practice to projects.",
            "evidence_notes": "Two users described the same issue in interviews.",
            "source_url": "HTTPS://Example.com/notes?access_token=private#evidence",
            "project_id": project_id,
        },
    )


def _review(client: TestClient, idea_id: str):
    return client.post(
        f"/api/v1/ideas/{idea_id}/reviews",
        json={
            "problem_clarity": 5,
            "user_evidence": 3,
            "technical_feasibility": 4,
            "resource_fit": 5,
            "differentiation": 2,
            "rationale": "Evidence is early; the local-only implementation appears feasible.",
        },
    )


def test_user_idea_review_and_promotion_are_persistent_and_idempotent(client, project):
    created = _create(client, project["id"])
    assert created.status_code == 201, created.text
    idea = created.json()
    assert idea["status"] == "CAPTURED"
    assert idea["source_url"] == "https://example.com/notes"
    assert "private" not in created.text

    early = client.post(
        f"/api/v1/ideas/{idea['id']}/promote", json={"project_id": project["id"]}
    )
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "IDEA_NOT_SELECTED"

    reviewed = _review(client, idea["id"])
    assert reviewed.status_code == 201, reviewed.text
    score = reviewed.json()["latest_review"]
    assert reviewed.json()["status"] == "REVIEWED"
    assert score["score_percent"] == 76
    assert score["score_out_of_five"] == 3.8
    assert score["is_current"] is True

    selected = client.post(
        f"/api/v1/ideas/{idea['id']}/decision",
        json={"status": "SELECTED", "note": "Validate with one more interview."},
    )
    assert selected.status_code == 200, selected.text
    repeated_selection = client.post(
        f"/api/v1/ideas/{idea['id']}/decision",
        json={"status": "SELECTED", "note": "Validate with one more interview."},
    )
    assert repeated_selection.status_code == 200
    promotion = client.post(
        f"/api/v1/ideas/{idea['id']}/promote",
        json={"project_id": project["id"], "requirements": ["Keep all records local"]},
    )
    assert promotion.status_code == 200, promotion.text
    result = promotion.json()
    assert result["created"] is True
    assert result["idea"]["status"] == "PROMOTED"

    plan = client.get(f"/api/v1/plans/{result['plan_id']}")
    assert plan.status_code == 200
    assert plan.json()["source_idea_id"] == idea["id"]
    assert plan.json()["objective"] == "A local planner that links practice to projects."
    assert plan.json()["requirements"] == ["Keep all records local"]
    assert "76/100" in plan.json()["evaluation"]

    repeated = client.post(
        f"/api/v1/ideas/{idea['id']}/promote", json={"project_id": project["id"]}
    )
    assert repeated.status_code == 200
    assert repeated.json()["created"] is False
    assert repeated.json()["plan_id"] == result["plan_id"]


def test_editing_idea_invalidates_review_and_requires_new_selection(client, project):
    idea = _create(client, project["id"]).json()
    assert _review(client, idea["id"]).status_code == 201
    assert client.post(
        f"/api/v1/ideas/{idea['id']}/decision", json={"status": "SELECTED"}
    ).status_code == 200

    edited = client.patch(
        f"/api/v1/ideas/{idea['id']}",
        json={"problem_statement": "The issue now includes team handoffs."},
    )
    assert edited.status_code == 200
    assert edited.json()["status"] == "CAPTURED"
    assert edited.json()["content_revision"] == 2
    assert edited.json()["latest_review"]["is_current"] is False
    detail = client.get(f"/api/v1/ideas/{idea['id']}").json()
    assert detail["review_history"][0]["is_current"] is False

    decision = client.post(
        f"/api/v1/ideas/{idea['id']}/decision", json={"status": "SELECTED"}
    )
    assert decision.status_code == 409
    assert decision.json()["error"]["code"] == "IDEA_REVIEW_REQUIRED"
    promotion = client.post(
        f"/api/v1/ideas/{idea['id']}/promote", json={"project_id": project["id"]}
    )
    assert promotion.status_code == 409

    assert _review(client, idea["id"]).status_code == 201
    assert client.post(
        f"/api/v1/ideas/{idea['id']}/decision", json={"status": "SELECTED"}
    ).status_code == 200


def test_idea_scope_auth_archive_and_source_url_validation(client, anon_client, project):
    authorization = anon_client.headers.pop("Authorization", None)
    try:
        unauthorized = anon_client.post(
            "/api/v1/ideas",
            json={"title": "Hidden", "problem_statement": "Private"},
        )
        assert unauthorized.status_code == 401
    finally:
        if authorization is not None:
            anon_client.headers["Authorization"] = authorization

    invalid_url = client.post(
        "/api/v1/ideas",
        json={"title": "Bad source", "problem_statement": "A problem", "source_url": "https://user:pass@example.com/x"},
    )
    assert invalid_url.status_code == 422

    idea = _create(client, project["id"]).json()
    other_project = client.post("/api/v1/projects", json={"name": "Other idea project"}).json()
    assert client.get(f"/api/v1/ideas?project_id={other_project['id']}").json()["items"] == []
    assert client.post(
        f"/api/v1/ideas/{idea['id']}/decision", json={"status": "ARCHIVED", "note": "Out of scope."}
    ).json()["status"] == "ARCHIVED"
    closed_edit = client.patch(f"/api/v1/ideas/{idea['id']}", json={"title": "Reopen"})
    assert closed_edit.status_code == 409
    assert closed_edit.json()["error"]["code"] == "IDEA_CLOSED"


def test_project_idea_cannot_promote_into_an_unrelated_project(client, project):
    idea = _create(client, project["id"]).json()
    assert _review(client, idea["id"]).status_code == 201
    assert client.post(
        f"/api/v1/ideas/{idea['id']}/decision", json={"status": "SELECTED"}
    ).status_code == 200
    other_project = client.post("/api/v1/projects", json={"name": "Wrong project"}).json()
    response = client.post(
        f"/api/v1/ideas/{idea['id']}/promote", json={"project_id": other_project["id"]}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "IDEA_PROJECT_MISMATCH"
