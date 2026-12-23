"""Project planning, memory isolation and learning workflow API checks."""

from __future__ import annotations


def test_plan_requirement_guide_persists_answers_and_is_idempotent(client, project):
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Requirement guide",
            "objective": "Gather user-authored requirements",
            "requirements": ["Existing freeform requirement"],
        },
    ).json()
    path = f"/api/v1/plans/{plan['id']}/requirements"
    initial = client.get(path)
    assert initial.status_code == 200, initial.text
    assert initial.json()["guide_version"] == 1
    assert initial.json()["answered_count"] == 0
    assert initial.json()["required_count"] == 4
    assert initial.json()["complete"] is False
    assert len(initial.json()["questions"]) == 10

    partial = {
        "answers": {
            "problem": "  Reduce manual release mistakes.  ",
            "users": "Release maintainers",
            "flows": "Run checks and prepare the package",
        }
    }
    saved = client.put(path, json=partial)
    assert saved.status_code == 200, saved.text
    assert saved.json()["changed"] is True
    assert saved.json()["answers"]["problem"] == "Reduce manual release mistakes."
    assert saved.json()["answered_count"] == 3
    assert saved.json()["remaining_required"] == ["outcomes", "acceptance"]

    repeated = client.put(path, json=partial)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["changed"] is False
    assert client.get(f"/api/v1/plans/{plan['id']}").json()["requirements"] == [
        "Existing freeform requirement"
    ]

    completed = client.put(
        path,
        json={
            "answers": {
                "problem": "Reduce manual release mistakes.",
                "users": "Release maintainers",
                "outcomes": "A verified local package is produced.",
                "acceptance": "All fixed quality checks pass.",
                "security": "No credentials enter logs.",
            }
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["complete"] is True
    assert completed.json()["remaining_required"] == []
    assert completed.json()["answered_count"] == 5
    assert "flows" not in completed.json()["answers"]

    db = client.app.state.db
    audit_rows = db.fetch_all(
        "SELECT detail FROM audit_logs WHERE action='plan.requirements.update'"
    )
    assert len(audit_rows) == 2
    assert all("Reduce manual release mistakes" not in row["detail"] for row in audit_rows)
    replay = client.get("/api/v1/events?since=0").json()["items"]
    requirement_events = [event for event in replay if event["type"] == "plan.requirements.updated"]
    assert len(requirement_events) == 2
    assert all("Reduce manual release mistakes" not in str(event["payload"]) for event in requirement_events)


def test_plan_requirement_guide_rejects_unknown_keys_and_enforces_auth(client, project):
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={"title": "Validated requirements", "objective": "Check bounds"},
    ).json()
    path = f"/api/v1/plans/{plan['id']}/requirements"
    token = client.headers.pop("Authorization")
    assert client.get(path).status_code == 401
    client.headers["Authorization"] = token
    before = client.get(path).json()

    unknown = client.put(path, json={"answers": {"invented_question": "value"}})
    assert unknown.status_code == 422
    too_long = client.put(path, json={"answers": {"problem": "x" * 4001}})
    assert too_long.status_code == 422
    assert client.get(path).json()["answers"] == before["answers"]
    assert client.get("/api/v1/plans/missing/requirements").status_code == 404


def test_plan_handoff_creates_tasks_once(client, project):
    response = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Release preparation",
            "objective": "Prepare the app for a local release",
            "tasks": [
                {"title": "Run regression checks", "priority": "HIGH"},
                {"title": "Write release notes", "dependencies": [0]},
            ],
        },
    )
    assert response.status_code == 201, response.text
    plan_id = response.json()["id"]

    first = client.post(f"/api/v1/plans/{plan_id}/handoff")
    second = client.post(f"/api/v1/plans/{plan_id}/handoff")
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert [task["id"] for task in first.json()["tasks"]] == [
        task["id"] for task in second.json()["tasks"]
    ]
    assert len(client.get("/api/v1/tasks").json()["items"]) == 2
    assert first.json()["tasks"][0]["priority"] == "HIGH"
    assert first.json()["tasks"][1]["depends_on_plan_steps"] == [0]


def test_plan_progress_rolls_up_real_task_states_and_dependency_blockers(client, project):
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Progress report",
            "objective": "Track actual task completion",
            "tasks": [{"title": "Prerequisite"}, {"title": "Dependent", "dependencies": [0]}],
        },
    ).json()
    progress = client.get(f"/api/v1/plans/{plan['id']}/progress")
    assert progress.status_code == 200, progress.text
    assert progress.json()["phase"] == "NOT_STARTED"
    assert progress.json()["linked"] == 0
    assert progress.json()["items"][0]["status"] == "NOT_HANDED_OFF"

    handoff = client.post(f"/api/v1/plans/{plan['id']}/handoff").json()
    prerequisite, dependent = handoff["tasks"]
    progress = client.get(f"/api/v1/plans/{plan['id']}/progress").json()
    assert progress["phase"] == "IN_PROGRESS"
    assert progress["linked"] == 2
    assert progress["blocked"] == 1
    assert progress["items"][1]["blocked_by"][0]["task_id"] == prerequisite["id"]

    for status in ("QUEUED", "RUNNING", "COMPLETED"):
        moved = client.post(f"/api/v1/tasks/{prerequisite['id']}/transition", json={"status": status})
        assert moved.status_code == 200, moved.text
    progress = client.get(f"/api/v1/plans/{plan['id']}/progress").json()
    assert progress["completed"] == 1
    assert progress["completion_percent"] == 50
    assert progress["blocked"] == 0

    for status in ("QUEUED", "RUNNING", "COMPLETED"):
        moved = client.post(f"/api/v1/tasks/{dependent['id']}/transition", json={"status": status})
        assert moved.status_code == 200, moved.text
    progress = client.get(f"/api/v1/plans/{plan['id']}/progress").json()
    assert progress["phase"] == "COMPLETED"
    assert progress["completion_percent"] == 100
    assert progress["by_status"] == {"COMPLETED": 2}


def test_plan_roadmap_groups_real_tasks_by_dependencies_and_refreshes_state(client, project):
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Dependency roadmap",
            "objective": "Expose an honest sequence without inventing dates",
            "milestones": ["User supplied milestone"],
            "tasks": [
                {"title": "API", "dependencies": [1]},
                {"title": "Foundation"},
                {"title": "Interface", "dependencies": [1]},
                {"title": "Integration", "dependencies": [0, 2]},
            ],
        },
    ).json()
    path = f"/api/v1/plans/{plan['id']}/roadmap"

    roadmap = client.get(path)
    assert roadmap.status_code == 200, roadmap.text
    body = roadmap.json()
    assert body["basis"] == "saved_task_dependencies"
    assert body["timeline_estimate"] is None
    assert body["saved_milestones"] == ["User supplied milestone"]
    assert body["stage_count"] == 3
    assert [stage["total"] for stage in body["stages"]] == [1, 2, 1]
    assert [item["title"] for item in body["stages"][1]["items"]] == ["API", "Interface"]
    assert body["stages"][1]["blocked"] == 2

    handed_off = client.post(f"/api/v1/plans/{plan['id']}/handoff").json()
    foundation = handed_off["tasks"][1]
    for state in ("QUEUED", "RUNNING", "COMPLETED"):
        response = client.post(
            f"/api/v1/tasks/{foundation['id']}/transition", json={"status": state}
        )
        assert response.status_code == 200, response.text

    refreshed = client.get(path).json()
    assert refreshed["stages"][1]["blocked"] == 0
    assert refreshed["stages"][2]["items"][0]["blocked"] is True


def test_learning_step_task_endpoint_is_exposed_in_api_contract(anon_client):
    operation = anon_client.app.openapi()["paths"].get("/api/v1/learning/steps/{step_id}/task", {}).get("post")
    assert operation is not None


def test_plan_rejects_cyclic_task_dependencies(client, project):
    response = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Invalid dependency cycle",
            "objective": "Show the cycle is rejected",
            "tasks": [
                {"title": "Step A", "dependencies": [1]},
                {"title": "Step B", "dependencies": [0]},
            ],
        },
    )
    assert response.status_code == 422


def test_plan_dependencies_gate_dispatch_until_prerequisite_completes(client, project):
    plan = client.post(
        f"/api/v1/projects/{project['id']}/plans",
        json={
            "title": "Ordered work",
            "objective": "Respect prerequisite completion",
            "tasks": [{"title": "Prerequisite"}, {"title": "Dependent", "dependencies": [0]}],
        },
    ).json()
    handoff = client.post(f"/api/v1/plans/{plan['id']}/handoff").json()
    prerequisite, dependent = handoff["tasks"]
    client.post(f"/api/v1/tasks/{dependent['id']}/transition", json={"status": "QUEUED"})
    blocked = client.post(f"/api/v1/tasks/{dependent['id']}/transition", json={"status": "DISPATCHED"})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PLAN_DEPENDENCIES_INCOMPLETE"

    for status in ("QUEUED", "RUNNING", "COMPLETED"):
        response = client.post(
            f"/api/v1/tasks/{prerequisite['id']}/transition", json={"status": status}
        )
        assert response.status_code == 200, response.text
    dispatched = client.post(
        f"/api/v1/tasks/{dependent['id']}/transition", json={"status": "DISPATCHED"}
    )
    assert dispatched.status_code == 200, dispatched.text


def test_memory_is_project_scoped_and_archivable(client, project):
    other = client.post("/api/v1/projects", json={"name": "Other project"}).json()
    created = client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "DECISION", "title": "Use SQLite", "content": "Keep project data local."},
    )
    assert created.status_code == 201, created.text
    memory_id = created.json()["id"]
    assert len(client.get(f"/api/v1/projects/{project['id']}/memory").json()) == 1
    assert client.get(f"/api/v1/projects/{other['id']}/memory").json() == []
    archived = client.post(f"/api/v1/memory/{memory_id}/archive")
    assert archived.status_code == 200
    assert client.get(f"/api/v1/projects/{project['id']}/memory").json() == []


def test_decision_history_is_immutable_and_archived(client, project):
    created = client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "DECISION", "title": "Use SQLite", "content": "Keep records local."},
    )
    assert created.status_code == 201, created.text
    entry = created.json()

    initial = client.get(f"/api/v1/memory/{entry['id']}/history")
    assert initial.status_code == 200, initial.text
    assert initial.json()["total"] == 1
    assert initial.json()["items"][0]["revision"] == 1
    assert initial.json()["items"][0]["change_type"] == "CREATED"

    updated = client.patch(
        f"/api/v1/memory/{entry['id']}",
        json={"kind": "DECISION", "title": "Use SQLite locally", "content": "Keep project records on this device."},
    )
    assert updated.status_code == 200, updated.text
    unchanged = client.patch(
        f"/api/v1/memory/{entry['id']}",
        json={"kind": "DECISION", "title": "Use SQLite locally", "content": "Keep project records on this device."},
    )
    assert unchanged.status_code == 200

    archived = client.post(f"/api/v1/memory/{entry['id']}/archive")
    assert archived.status_code == 200, archived.text
    assert client.post(f"/api/v1/memory/{entry['id']}/archive").status_code == 200

    history = client.get(f"/api/v1/memory/{entry['id']}/history?limit=2&offset=1")
    assert history.status_code == 200, history.text
    assert history.json()["total"] == 3
    assert [item["revision"] for item in history.json()["items"]] == [2, 3]
    assert [item["change_type"] for item in history.json()["items"]] == ["UPDATED", "ARCHIVED"]
    assert history.json()["items"][0]["content"] == "Keep project records on this device."
    assert history.json()["items"][1]["archived_at"]

    exported = client.get(f"/api/v1/projects/{project['id']}/memory/export")
    assert exported.status_code == 200, exported.text
    assert exported.json()["version"] == 2
    assert len(exported.json()["entries"]) == 1
    assert len(exported.json()["history"]) == 3
    assert {item["project_id"] for item in exported.json()["history"]} == {project["id"]}


def test_memory_export_is_project_scoped_and_includes_archived_records(client, project):
    entry = client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "DECISION", "title": "Exportable record", "content": "Keep this locally."},
    ).json()
    client.post(f"/api/v1/memory/{entry['id']}/archive")
    other = client.post("/api/v1/projects", json={"name": "Isolated project"}).json()
    client.post(
        f"/api/v1/projects/{other['id']}/memory",
        json={"kind": "NOTE", "title": "Other private record", "content": "Do not include."},
    )

    response = client.get(f"/api/v1/projects/{project['id']}/memory/export")
    assert response.status_code == 200, response.text
    exported = response.json()
    assert exported["format"] == "developer-os-project-memory"
    assert exported["project"]["id"] == project["id"]
    assert exported["filename"] == f"{project['key']}-memory.json"
    assert len(exported["entries"]) == 1
    assert exported["entries"][0]["id"] == entry["id"]
    assert exported["entries"][0]["archived_at"]


def test_memory_import_restores_current_state_and_history_idempotently(client, project):
    created = client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "DECISION", "title": "Original", "content": "First version", "tags": ["local"]},
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]
    updated = client.patch(
        f"/api/v1/memory/{source_id}",
        json={"kind": "DECISION", "title": "Updated", "content": "Final version", "tags": ["local", "history"]},
    )
    assert updated.status_code == 200, updated.text
    client.post(f"/api/v1/memory/{source_id}/archive")
    package = client.get(f"/api/v1/projects/{project['id']}/memory/export").json()

    destination = client.post("/api/v1/projects", json={"name": "Restore destination"}).json()
    unrelated = client.post(
        f"/api/v1/projects/{destination['id']}/memory",
        json={"kind": "NOTE", "title": "Keep this", "content": "Existing destination data"},
    ).json()
    response = client.post(
        f"/api/v1/projects/{destination['id']}/memory/import", json=package
    )
    assert response.status_code == 200, response.text
    restored = response.json()
    assert restored["already_imported"] is False
    assert restored["entry_count"] == 1
    assert restored["history_count"] == 3
    restored_id = restored["id_map"][source_id]
    assert restored_id != source_id

    entries = client.get(
        f"/api/v1/projects/{destination['id']}/memory?include_archived=true"
    ).json()
    assert {item["id"] for item in entries} == {unrelated["id"], restored_id}
    imported = next(item for item in entries if item["id"] == restored_id)
    assert imported["project_id"] == destination["id"]
    assert imported["title"] == "Updated"
    assert imported["content"] == "Final version"
    assert imported["archived_at"]
    history = client.get(f"/api/v1/memory/{restored_id}/history").json()
    assert history["total"] == 3
    assert [item["change_type"] for item in history["items"]] == ["CREATED", "UPDATED", "ARCHIVED"]
    assert [item["content"] for item in history["items"]] == ["First version", "Final version", "Final version"]
    assert {item["project_id"] for item in history["items"]} == {destination["id"]}

    repeated = client.post(
        f"/api/v1/projects/{destination['id']}/memory/import", json=package
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["already_imported"] is True
    assert repeated.json()["import_id"] == restored["import_id"]
    assert repeated.json()["id_map"] == restored["id_map"]
    assert len(client.get(
        f"/api/v1/projects/{destination['id']}/memory?include_archived=true"
    ).json()) == 2
    assert client.get(f"/api/v1/memory/{restored_id}/history").json()["total"] == 3

    # Earlier v2 exports did not repeat project_id on each entry. The source
    # project envelope is sufficient to validate and restore that format.
    legacy_package = {
        **package,
        "entries": [
            {key: value for key, value in item.items() if key != "project_id"}
            for item in package["entries"]
        ],
    }
    legacy_destination = client.post("/api/v1/projects", json={"name": "Legacy restore"}).json()
    legacy_response = client.post(
        f"/api/v1/projects/{legacy_destination['id']}/memory/import", json=legacy_package
    )
    assert legacy_response.status_code == 200, legacy_response.text
    assert legacy_response.json()["entry_count"] == 1


def test_memory_import_rejects_inconsistent_history_without_writes(client, project):
    entry = client.post(
        f"/api/v1/projects/{project['id']}/memory",
        json={"kind": "NOTE", "title": "Export", "content": "Current content"},
    ).json()
    package = client.get(f"/api/v1/projects/{project['id']}/memory/export").json()
    destination = client.post("/api/v1/projects", json={"name": "Empty destination"}).json()
    package["history"][0]["content"] = "Different from current entry"

    response = client.post(
        f"/api/v1/projects/{destination['id']}/memory/import", json=package
    )
    assert response.status_code == 422, response.text
    assert client.get(f"/api/v1/projects/{destination['id']}/memory").json() == []
    assert client.get(f"/api/v1/memory/{entry['id']}/history").json()["total"] == 1


def test_learning_plan_and_step_progress(client, project):
    skill = client.post(
        "/api/v1/learning/skills",
        json={"name": "TypeScript", "project_id": project["id"], "level": 1},
    )
    assert skill.status_code == 201, skill.text
    plan = client.post(
        "/api/v1/learning/plans",
        json={
            "title": "Learn React patterns",
            "objective": "Practice component composition",
            "project_id": project["id"],
            "skill_id": skill.json()["id"],
        },
    )
    assert plan.status_code == 201, plan.text
    step = client.post(
        f"/api/v1/learning/plans/{plan.json()['id']}/steps",
        json={"title": "Build a reusable form"},
    )
    assert step.status_code == 201, step.text
    updated = client.patch(
        f"/api/v1/learning/steps/{step.json()['id']}", json={"status": "COMPLETED"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["status"] == "COMPLETED"
    assert updated.json()["completed_at"]


def test_learning_resource_catalog_search_filters_and_requires_auth(client):
    token = client.headers.pop("Authorization")
    try:
        anonymous = client.get("/api/v1/learning/resources")
    finally:
        client.headers["Authorization"] = token
    assert anonymous.status_code == 401

    all_resources = client.get("/api/v1/learning/resources")
    assert all_resources.status_code == 200, all_resources.text
    body = all_resources.json()
    assert body["catalog_version"] == 1
    assert body["catalog_checked_on"] == "2026-12-16"
    assert body["total"] == 3
    assert all(item["url"].startswith("https://") for item in body["items"])
    assert all(item["verified_free_on"] == "2026-12-16" for item in body["items"])

    python = client.get("/api/v1/learning/resources", params={"query": "PYTHON"})
    assert python.status_code == 200
    assert {item["id"] for item in python.json()["items"]} == {
        "python-official-tutorial",
        "freecodecamp-catalog",
    }

    react = client.get("/api/v1/learning/resources", params={"skill": "react"})
    assert [item["id"] for item in react.json()["items"]] == ["odin-full-stack-javascript"]
    page = client.get("/api/v1/learning/resources", params={"limit": 1, "offset": 1})
    assert page.json()["total"] == 3
    assert len(page.json()["items"]) == 1
    assert client.get("/api/v1/learning/resources", params={"query": "not-a-topic"}).json()["items"] == []
    assert client.get("/api/v1/learning/resources", params={"query": "x" * 101}).status_code == 422


def test_learning_resource_recommendations_use_saved_skill_evidence_and_project_scope(client, project):
    python = client.post("/api/v1/learning/skills", json={
        "name": "Python", "project_id": project["id"], "level": 0,
    }).json()
    javascript = client.post("/api/v1/learning/skills", json={
        "name": "JavaScript", "project_id": project["id"], "level": 4,
    }).json()
    other_project = client.post("/api/v1/projects", json={"name": "Unrelated learning scope"}).json()
    unrelated = client.post("/api/v1/learning/skills", json={
        "name": "React", "project_id": other_project["id"], "level": 0,
    }).json()
    for skill, score in ((python, 35), (javascript, 90), (unrelated, 0)):
        assessed = client.post("/api/v1/learning/assessments", json={
            "skill_id": skill["id"], "score": score,
            "summary": f"User recorded a practice score of {score}.",
        })
        assert assessed.status_code == 201, assessed.text

    response = client.get(
        "/api/v1/learning/resources/recommended",
        params={"project_id": project["id"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["personalized"] is True
    assert body["basis"] == "saved_skill_names_levels_and_latest_assessment_scores"
    assert body["project_id"] == project["id"]
    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == [
        "freecodecamp-catalog",
        "python-official-tutorial",
        "odin-full-stack-javascript",
    ]
    first = body["items"][0]
    assert first["matched_skill_count"] == 2
    assert {item["name"] for item in first["matched_skills"]} == {"Python", "JavaScript"}
    assert "React" not in {item["name"] for resource in body["items"] for item in resource["matched_skills"]}
    python_resource = next(item for item in body["items"] if item["id"] == "python-official-tutorial")
    assert python_resource["matched_skills"] == [{
        "id": python["id"], "name": "Python", "level": 0, "latest_score": 35,
    }]


def test_learning_recommendations_do_not_invent_skills(client):
    empty = client.get("/api/v1/learning/resources/recommended")
    assert empty.status_code == 200
    assert empty.json()["personalized"] is False
    assert empty.json()["items"] == []
    assert empty.json()["total"] == 0


def test_learning_recommendations_require_authentication(anon_client):
    assert anon_client.get("/api/v1/learning/resources/recommended").status_code == 401


def test_learning_exercise_catalog_search_and_authentication(client, anon_client):
    token = client.headers.pop("Authorization")
    try:
        assert anon_client.get("/api/v1/learning/exercises").status_code == 401
    finally:
        client.headers["Authorization"] = token
    all_items = client.get("/api/v1/learning/exercises")
    assert all_items.status_code == 200, all_items.text
    assert all_items.json()["total"] == 6
    assert all_items.json()["personalized"] is False
    assert all(len(item["acceptance_criteria"]) >= 3 for item in all_items.json()["items"])

    filtered = client.get("/api/v1/learning/exercises", params={"skill": "FastAPI"})
    assert [item["id"] for item in filtered.json()["items"]] == ["api-validation-contract"]
    by_query = client.get("/api/v1/learning/exercises", params={"query": "case-insensitively"})
    assert {item["id"] for item in by_query.json()["items"]} == {
        "python-dictionary-counts", "javascript-safe-filter",
    }
    by_level = client.get("/api/v1/learning/exercises", params={"level": 3, "limit": 1, "offset": 1})
    assert by_level.json()["total"] == 3
    assert len(by_level.json()["items"]) == 1
    assert client.get("/api/v1/learning/exercises", params={"level": 6}).status_code == 422


def test_learning_exercise_recommendations_use_saved_evidence_and_scope(client, project):
    python = client.post("/api/v1/learning/skills", json={
        "name": "Python", "project_id": project["id"], "level": 0,
    }).json()
    unrelated_project = client.post("/api/v1/projects", json={"name": "Exercise scope"}).json()
    other = client.post("/api/v1/learning/skills", json={
        "name": "React", "project_id": unrelated_project["id"], "level": 0,
    }).json()
    client.post("/api/v1/learning/assessments", json={
        "skill_id": python["id"], "score": 30, "summary": "User recorded a low practice score.",
    })
    response = client.get("/api/v1/learning/exercises/recommended", params={"project_id": project["id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["personalized"] is True
    assert [item["id"] for item in body["items"]] == ["python-dictionary-counts"]
    assert body["items"][0]["matched_skills"] == [{
        "id": python["id"], "name": "Python", "level": 0, "latest_score": 30,
    }]
    assert other["id"] not in {skill["id"] for item in body["items"] for skill in item["matched_skills"]}


def test_learning_exercise_attachment_is_scoped_and_idempotent(client, project):
    skill = client.post("/api/v1/learning/skills", json={
        "name": "Python", "project_id": project["id"], "level": 1,
    }).json()
    plan = client.post("/api/v1/learning/plans", json={
        "title": "Python plan", "objective": "Practice Python", "project_id": project["id"], "skill_id": skill["id"],
    }).json()
    first = client.post(f"/api/v1/learning/plans/{plan['id']}/exercises/python-dictionary-counts")
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["created"] is True
    assert first_body["step"]["status"] == "TODO"
    assert first_body["step"]["exercise_id"] == "python-dictionary-counts"
    assert "Acceptance criteria:" in first_body["step"]["description"]
    replay = client.post(f"/api/v1/learning/plans/{plan['id']}/exercises/python-dictionary-counts")
    assert replay.status_code == 200
    assert replay.json()["created"] is False
    assert replay.json()["step"]["id"] == first_body["step"]["id"]
    task = client.post(f"/api/v1/learning/steps/{first_body['step']['id']}/task")
    assert task.status_code == 201, task.text
    assert task.json()["task"]["metadata"]["learning_step_id"] == first_body["step"]["id"]
    assert client.get(f"/api/v1/learning/plans/{plan['id']}").json()["steps"][0]["exercise_id"] == "python-dictionary-counts"
    assert client.post(f"/api/v1/learning/plans/{plan['id']}/exercises/unknown-exercise").status_code == 404

    other_skill = client.post("/api/v1/learning/skills", json={
        "name": "React", "project_id": project["id"], "level": 1,
    }).json()
    other_plan = client.post("/api/v1/learning/plans", json={
        "title": "React plan", "objective": "Practice React", "project_id": project["id"], "skill_id": other_skill["id"],
    }).json()
    mismatch = client.post(f"/api/v1/learning/plans/{other_plan['id']}/exercises/python-dictionary-counts")
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "LEARNING_EXERCISE_SKILL_MISMATCH"


def test_learning_step_creates_one_linked_central_task(client, project):
    plan = client.post(f"/api/v1/learning/plans", json={
        "title": "Practice API design", "objective": "Build a small API", "project_id": project["id"],
    }).json()
    created_step = client.post(f"/api/v1/learning/plans/{plan['id']}/steps", json={
        "title": "Implement a health endpoint", "description": "Add tests too",
    })
    assert created_step.status_code == 201, created_step.text
    step_id = created_step.json()["id"]
    first = client.post(f"/api/v1/learning/steps/{step_id}/task")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created"] is True
    task = body["task"]
    assert task["project_id"] == project["id"]
    assert task["module_key"] == "learning_manager"
    assert task["status"] == "CREATED"
    assert task["metadata"]["learning_step_id"] == step_id
    assert task["metadata"]["learning_plan_id"] == plan["id"]
    history = client.get(f"/api/v1/tasks/{task['id']}/events").json()
    assert history[0]["event_type"] == "CREATED"
    step = client.get(f"/api/v1/learning/plans/{plan['id']}").json()["steps"][0]
    assert step["task_id"] == task["id"]

    replay = client.post(f"/api/v1/learning/steps/{step_id}/task")
    assert replay.status_code == 200
    assert replay.json()["created"] is False
    assert replay.json()["task"]["id"] == task["id"]
    assert client.get("/api/v1/tasks", params={"project_id": project["id"]}).json()["total"] == 1


def test_personal_learning_step_cannot_create_project_task(client):
    plan = client.post("/api/v1/learning/plans", json={"title": "Personal", "objective": "Practice"}).json()
    step = client.post(f"/api/v1/learning/plans/{plan['id']}/steps", json={"title": "Exercise"}).json()
    response = client.post(f"/api/v1/learning/steps/{step['id']}/task")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LEARNING_TASK_REQUIRES_PROJECT"


def test_learning_revision_and_assessment_lifecycle(client, project):
    skill = client.post("/api/v1/learning/skills", json={"name": "Python", "project_id": project["id"]}).json()
    plan = client.post("/api/v1/learning/plans", json={
        "title": "Python practice", "objective": "Build confidence", "project_id": project["id"], "skill_id": skill["id"]
    }).json()
    step = client.post(f"/api/v1/learning/plans/{plan['id']}/steps", json={"title": "Practice dictionaries"}).json()
    revision = client.post("/api/v1/learning/revisions", json={
        "skill_id": skill["id"], "plan_id": plan["id"], "step_id": step["id"], "title": "Recall dictionary operations", "due_at": "2030-02-03"
    })
    assert revision.status_code == 201, revision.text
    assert revision.json()["status"] == "SCHEDULED"
    assert revision.json()["project_id"] == project["id"]
    reminder_id = revision.json()["reminder_id"]
    assert reminder_id
    reminder = client.get(f"/api/v1/reminders/{reminder_id}")
    assert reminder.status_code == 200
    assert reminder.json()["project_id"] == project["id"]
    assert reminder.json()["status"] == "SCHEDULED"
    assert client.get(f"/api/v1/learning/revisions?project_id={project['id']}").json()[0]["id"] == revision.json()["id"]
    closed = client.patch(f"/api/v1/learning/revisions/{revision.json()['id']}", json={"status": "COMPLETED"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["completed_at"]
    cancelled_reminder = client.get(f"/api/v1/reminders/{reminder_id}")
    assert cancelled_reminder.status_code == 200
    assert cancelled_reminder.json()["status"] == "CANCELLED"
    assert client.patch(f"/api/v1/learning/revisions/{revision.json()['id']}", json={"status": "SKIPPED"}).status_code == 409

    task = client.post(f"/api/v1/tasks?project_id={project['id']}", json={"title": "Implement dictionary exercise"}).json()
    for task_status in ("QUEUED", "RUNNING", "COMPLETED"):
        moved = client.post(f"/api/v1/tasks/{task['id']}/transition", json={"status": task_status})
        assert moved.status_code == 200, moved.text
    assessment = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "plan_id": plan["id"], "task_id": task["id"], "score": 82, "summary": "Completed the practice task without help."
    })
    assert assessment.status_code == 201, assessment.text
    assert assessment.json()["task_title"] == "Implement dictionary exercise"
    history = client.get(f"/api/v1/learning/assessments?skill_id={skill['id']}")
    assert history.status_code == 200
    assert history.json()[0]["score"] == 82
    assert client.get(f"/api/v1/learning/skills?project_id={project['id']}").json()[0]["level"] == 0


def test_learning_skill_progress_suggests_level_without_overwriting_user_level(client):
    from app.services.learning import suggested_skill_level

    assert [suggested_skill_level(score) for score in (0, 34, 35, 49, 50, 64, 65, 79, 80, 89, 90, 100)] == [
        0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5,
    ]
    skill = client.post(
        "/api/v1/learning/skills",
        json={"name": "Rust", "level": 3, "notes": "User-selected level"},
    ).json()

    empty = client.get(f"/api/v1/learning/skills/{skill['id']}/progress")
    assert empty.status_code == 200, empty.text
    assert empty.json()["level_suggestion"]["value"] is None
    assert empty.json()["user_level"] == 3

    first = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "score": 82, "summary": "Completed a typed implementation independently.",
    })
    assert first.status_code == 201, first.text
    progress = client.get(f"/api/v1/learning/skills/{skill['id']}/progress").json()
    assert progress["level_suggestion"] == {
        "value": 4,
        "assessment_id": first.json()["id"],
        "score": 82,
        "assessed_at": first.json()["assessed_at"],
        "method": "latest_assessment_score_band_0_to_5",
    }
    assert progress["assessments"] == {"total": 1, "with_completed_task_evidence": 0}
    assert progress["user_level"] == 3

    second = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "score": 64, "summary": "Needed a reference for ownership rules.",
    })
    assert second.status_code == 201, second.text
    latest = client.get(f"/api/v1/learning/skills/{skill['id']}/progress").json()
    assert latest["assessments"]["total"] == 2
    assert latest["level_suggestion"]["assessment_id"] == second.json()["id"]
    assert latest["level_suggestion"]["value"] == 2
    assert latest["user_level"] == 3
    assert client.get("/api/v1/learning/skills").json()[0]["level"] == 3


def test_learning_evidence_requires_completed_task_and_matching_scope(client, project):
    skill = client.post("/api/v1/learning/skills", json={"name": "Testing", "project_id": project["id"]}).json()
    task = client.post(f"/api/v1/tasks?project_id={project['id']}", json={"title": "Still active"}).json()
    response = client.post("/api/v1/learning/assessments", json={"skill_id": skill["id"], "task_id": task["id"], "score": 50, "summary": "Attempted."})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LEARNING_TASK_NOT_COMPLETED"


def test_learning_plan_progress_rolls_up_steps_assessments_and_reviews(client):
    plan = client.post("/api/v1/learning/plans", json={
        "title": "HTTP fundamentals", "objective": "Understand request lifecycles.",
    })
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    skill = client.post("/api/v1/learning/skills", json={"name": "HTTP"}).json()

    step_ids = []
    for title in ("Read", "Practice", "Explain", "Review"):
        response = client.post(f"/api/v1/learning/plans/{plan_id}/steps", json={"title": title})
        assert response.status_code == 201, response.text
        step_ids.append(response.json()["id"])
    for step_id, state in zip(step_ids[1:], ("IN_PROGRESS", "COMPLETED", "SKIPPED"), strict=True):
        response = client.patch(f"/api/v1/learning/steps/{step_id}", json={"status": state})
        assert response.status_code == 200, response.text

    assessment = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"],
        "plan_id": plan_id,
        "score": 82,
        "summary": "Explained the request lifecycle without notes.",
    })
    assert assessment.status_code == 201, assessment.text
    scheduled = client.post(
        f"/api/v1/learning/assessments/{assessment.json()['id']}/schedule-review"
    )
    assert scheduled.status_code == 201, scheduled.text

    progress = client.get(f"/api/v1/learning/plans/{plan_id}/progress")
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert body["steps"] == {
        "TODO": 1,
        "IN_PROGRESS": 1,
        "COMPLETED": 1,
        "SKIPPED": 1,
        "total": 4,
        "completion_percent": 25,
    }
    assert body["assessments"] == {
        "total": 1,
        "with_completed_task_evidence": 0,
        "latest_score": 82,
        "latest_assessed_at": assessment.json()["assessed_at"],
    }
    assert body["reviews"]["SCHEDULED"] == 1
    assert body["reviews"]["next_due_at"] == scheduled.json()["revision"]["due_at"]

    detailed = client.get(f"/api/v1/learning/plans/{plan_id}")
    assert detailed.json()["progress"] == body
    closed = client.patch(
        f"/api/v1/learning/revisions/{scheduled.json()['revision']['id']}",
        json={"status": "COMPLETED"},
    )
    assert closed.status_code == 200, closed.text
    after_close = client.get(f"/api/v1/learning/plans/{plan_id}/progress").json()
    assert after_close["reviews"]["SCHEDULED"] == 0
    assert after_close["reviews"]["COMPLETED"] == 1
    assert after_close["reviews"]["next_due_at"] is None


def test_spaced_review_schedule_is_evidence_based_atomic_and_idempotent(client, project):
    from datetime import date, timedelta

    skill = client.post("/api/v1/learning/skills", json={
        "name": "TypeScript", "project_id": project["id"],
    }).json()
    assessment = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "score": 82, "summary": "Solved a typed API exercise independently.",
    })
    assert assessment.status_code == 201, assessment.text

    first = client.post(f"/api/v1/learning/assessments/{assessment.json()['id']}/schedule-review")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created"] is True
    assert body["review"] == {
        "quality": 4,
        "repetitions": 1,
        "interval_days": 1,
        "ease_factor": 2.5,
        "next_due_at": (date.today() + timedelta(days=1)).isoformat(),
    }
    revision = body["revision"]
    assert revision["assessment_id"] == assessment.json()["id"]
    assert revision["review_quality"] == 4
    assert revision["interval_days"] == 1
    assert revision["repetitions"] == 1
    assert revision["reminder_id"]
    reminder = client.get(f"/api/v1/reminders/{revision['reminder_id']}")
    assert reminder.status_code == 200
    assert reminder.json()["status"] == "SCHEDULED"
    assert reminder.json()["project_id"] == project["id"]

    db = client.app.state.db
    assert db.fetch_one("SELECT COUNT(*) AS n FROM learning_revisions WHERE assessment_id=?", (assessment.json()["id"],))["n"] == 1
    assert db.fetch_one("SELECT COUNT(*) AS n FROM reminders WHERE id=?", (revision["reminder_id"],))["n"] == 1
    assert db.fetch_one("SELECT COUNT(*) AS n FROM events WHERE event_type='learning.revision_scheduled'")["n"] == 1

    repeated = client.post(f"/api/v1/learning/assessments/{assessment.json()['id']}/schedule-review")
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["created"] is False
    assert repeated.json()["revision"]["id"] == revision["id"]
    assert repeated.json()["review"] == body["review"]
    assert db.fetch_one("SELECT COUNT(*) AS n FROM learning_revisions WHERE assessment_id=?", (assessment.json()["id"],))["n"] == 1
    history = client.get(f"/api/v1/learning/assessments?skill_id={skill['id']}")
    assert history.json()[0]["revision_id"] == revision["id"]
    assert history.json()[0]["is_latest"] is True


def test_spaced_review_uses_sm2_progression_and_requires_closing_open_review(client):
    from datetime import date, timedelta

    skill = client.post("/api/v1/learning/skills", json={"name": "Python recall"}).json()

    def assess(score: int):
        response = client.post("/api/v1/learning/assessments", json={
            "skill_id": skill["id"], "score": score, "summary": f"Recall check: {score}.",
        })
        assert response.status_code == 201, response.text
        return response.json()

    first_assessment = assess(95)
    first = client.post(f"/api/v1/learning/assessments/{first_assessment['id']}/schedule-review")
    assert first.status_code == 201, first.text
    assert first.json()["review"]["quality"] == 5
    assert first.json()["review"]["interval_days"] == 1

    second_assessment = assess(95)
    blocked = client.post(f"/api/v1/learning/assessments/{second_assessment['id']}/schedule-review")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "LEARNING_REVIEW_ALREADY_SCHEDULED"
    assert client.patch(f"/api/v1/learning/revisions/{first.json()['revision']['id']}", json={"status": "COMPLETED"}).status_code == 200

    second = client.post(f"/api/v1/learning/assessments/{second_assessment['id']}/schedule-review")
    assert second.status_code == 201, second.text
    assert second.json()["review"]["repetitions"] == 2
    assert second.json()["review"]["interval_days"] == 6
    assert second.json()["review"]["ease_factor"] == 2.7
    assert second.json()["review"]["next_due_at"] == (date.today() + timedelta(days=6)).isoformat()

    assert client.patch(f"/api/v1/learning/revisions/{second.json()['revision']['id']}", json={"status": "SKIPPED"}).status_code == 200
    third_assessment = assess(95)
    third = client.post(f"/api/v1/learning/assessments/{third_assessment['id']}/schedule-review")
    assert third.status_code == 201, third.text
    assert third.json()["review"]["repetitions"] == 3
    assert third.json()["review"]["interval_days"] == 17
    assert third.json()["review"]["ease_factor"] == 2.8
    assert third.json()["review"]["next_due_at"] == (date.today() + timedelta(days=17)).isoformat()

    assert client.patch(f"/api/v1/learning/revisions/{third.json()['revision']['id']}", json={"status": "COMPLETED"}).status_code == 200
    fourth_assessment = assess(64)
    fourth = client.post(f"/api/v1/learning/assessments/{fourth_assessment['id']}/schedule-review")
    assert fourth.status_code == 201, fourth.text
    assert fourth.json()["review"]["quality"] == 2
    assert fourth.json()["review"]["repetitions"] == 0
    assert fourth.json()["review"]["interval_days"] == 1
    assert fourth.json()["review"]["ease_factor"] == 2.48


def test_spaced_review_rejects_stale_assessment_without_changing_state(client):
    skill = client.post("/api/v1/learning/skills", json={"name": "Stale evidence"}).json()
    first = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "score": 80, "summary": "Earlier evidence.",
    }).json()
    latest = client.post("/api/v1/learning/assessments", json={
        "skill_id": skill["id"], "score": 90, "summary": "Newer evidence.",
    }).json()
    stale_response = client.post(f"/api/v1/learning/assessments/{first['id']}/schedule-review")
    assert stale_response.status_code == 409
    assert stale_response.json()["error"]["code"] == "LEARNING_ASSESSMENT_STALE"
    assert client.app.state.db.fetch_one("SELECT * FROM learning_review_state WHERE skill_id=?", (skill["id"],)) is None
    current = client.post(f"/api/v1/learning/assessments/{latest['id']}/schedule-review")
    assert current.status_code == 201, current.text


def test_learning_resource_links_require_https_and_reject_embedded_credentials(client):
    plan = client.post("/api/v1/learning/plans", json={"title": "Read", "objective": "Study docs"}).json()
    for resource_url in ("javascript:alert(1)", "http://example.org/docs", "https://user:password@example.org/docs"):
        response = client.post(f"/api/v1/learning/plans/{plan['id']}/steps", json={"title": "Read safely", "resource_url": resource_url})
        assert response.status_code == 422
    accepted = client.post(f"/api/v1/learning/plans/{plan['id']}/steps", json={"title": "Read safely", "resource_url": "https://docs.python.org/"})
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["resource_url"] == "https://docs.python.org/"
