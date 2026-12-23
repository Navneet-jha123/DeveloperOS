"""Opportunity records preserve source provenance and link only scoped plans."""

from __future__ import annotations


def test_save_deduplicate_and_update_opportunity(client):
    payload = {
        "kind": "INTERNSHIP",
        "title": "Community software internship",
        "organization": "Example Org",
        "source_url": "HTTPS://Example.org/programs/internship/#apply",
        "deadline": "2027-02-01",
        "eligibility": "Applicants must be enrolled students.",
        "relevance_score": 82,
    }
    created = client.post("/api/v1/opportunities", json=payload)
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["source_url"] == "https://example.org/programs/internship"
    assert item["status"] == "SAVED"
    duplicate = client.post(
        "/api/v1/opportunities",
        json={**payload, "source_url": "https://example.org/programs/internship"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "OPPORTUNITY_DUPLICATE"
    updated = client.patch(
        f"/api/v1/opportunities/{item['id']}",
        json={"status": "ELIGIBLE", "notes": "Confirmed on the source page."},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "ELIGIBLE"
    assert client.get("/api/v1/opportunities?status=ELIGIBLE").json()["total"] == 1


def test_opportunity_plan_link_must_match_project(client, project):
    other = client.post("/api/v1/projects", json={"name": "Another project"}).json()
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={"title": "Preparation", "objective": "Prepare application"},
    ).json()
    opportunity = client.post(
        "/api/v1/opportunities",
        json={"kind": "PROGRAM", "title": "Research program", "source_url": "https://source.example/program"},
    ).json()
    mismatch = client.patch(
        f"/api/v1/opportunities/{opportunity['id']}",
        json={"project_id": other["id"], "preparation_plan_id": plan["id"]},
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "OPPORTUNITY_PLAN_SCOPE_MISMATCH"
    linked = client.patch(
        f"/api/v1/opportunities/{opportunity['id']}",
        json={"project_id": project["id"], "preparation_plan_id": plan["id"]},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["preparation_plan_id"] == plan["id"]


def test_opportunity_rejects_credential_bearing_and_non_http_sources(client):
    base = {"kind": "LEARNING", "title": "Course"}
    for source in ("javascript:alert(1)", "https://name:password@source.example/course"):
        assert client.post("/api/v1/opportunities", json={**base, "source_url": source}).status_code == 422
