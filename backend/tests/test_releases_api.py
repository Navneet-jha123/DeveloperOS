"""Local release packaging is quality-gated, fixed-profile and authenticated."""

from __future__ import annotations

import json
import zipfile
import io

from app.api.routes import releases


def _mark_quality_ready(client):
    db = client.app.state.db
    for profile in ("backend_tests", "frontend_lint", "frontend_build"):
        db.execute(
            "INSERT INTO quality_runs(id,profile,status,command_label,started_at,finished_at,actor) "
            "VALUES(?,?, 'PASSED', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:01Z', 'test')",
            (f"quality-{profile}", profile, profile),
        )


def test_release_is_blocked_until_all_quality_profiles_pass(client):
    response = client.post("/api/v1/releases", json={"version": "1.0.0"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "RELEASE_QUALITY_GATE_FAILED"


def test_release_packages_manifest_and_keeps_rollback_artifact(client, monkeypatch):
    _mark_quality_ready(client)

    def fake_build(stage, version):
        stage.mkdir(parents=True)
        (stage / "index.html").write_text(f"<h1>{version}</h1>", encoding="utf-8")
        return "BUILT", "production build passed"

    monkeypatch.setattr(releases, "_build", fake_build)
    notes = "Highlights: local model policy and safer session handling."
    first = client.post(
        "/api/v1/releases",
        json={"version": "1.0.0", "release_notes": f"  {notes}  "},
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["status"] == "BUILT"
    assert first_body["sha256"]
    assert first_body["release_notes"] == notes
    assert "output_text" not in first_body
    artifact = client.get(f"/api/v1/releases/{first_body['id']}/artifact")
    assert artifact.status_code == 200
    import io
    with zipfile.ZipFile(io.BytesIO(artifact.content)) as archive:
        manifest = json.loads(archive.read("release-manifest.json"))
    assert manifest["version"] == "1.0.0"
    assert manifest["release_notes"] == notes
    assert any(item["path"] == "index.html" for item in manifest["files"])

    second = client.post("/api/v1/releases", json={"version": "1.0.1"})
    assert second.status_code == 201, second.text
    assert second.json()["rollback_to_id"] == first_body["id"]


def test_release_notes_are_bounded_and_legacy_empty_notes_are_supported(client, monkeypatch):
    _mark_quality_ready(client)
    response = client.post("/api/v1/releases", json={"release_notes": "x" * 4001})
    assert response.status_code == 422

    monkeypatch.setattr(
        releases,
        "_build",
        lambda stage, version: (stage.mkdir(parents=True) or "BUILT", "passed"),
    )
    legacy = client.post("/api/v1/releases", json={"version": "legacy-notes"})
    assert legacy.status_code == 201, legacy.text
    assert legacy.json()["release_notes"] == ""


def test_release_detail_includes_notes_without_adding_them_to_audit_or_events(client, monkeypatch):
    _mark_quality_ready(client)
    monkeypatch.setattr(
        releases,
        "_build",
        lambda stage, version: (stage.mkdir(parents=True) or "BUILT", "passed"),
    )
    notes = "Private local release note."
    response = client.post(
        "/api/v1/releases", json={"version": "private-notes", "release_notes": notes}
    )
    assert response.status_code == 201, response.text
    release_id = response.json()["id"]
    detail = client.get(f"/api/v1/releases/{release_id}")
    assert detail.json()["release_notes"] == notes
    audit = client.app.state.db.fetch_one(
        "SELECT detail FROM audit_logs WHERE action='release.build' AND entity_id=?",
        (release_id,),
    )
    assert audit is not None
    assert notes not in audit["detail"]
    events = client.get("/api/v1/events", params={"since": 0}).json()["items"]
    finished = next(
        item for item in events
        if item["type"] == "release.finished" and item["payload"]["release_id"] == release_id
    )
    assert notes not in str(finished["payload"])


def _make_vite_workspace(path):
    path.mkdir(parents=True, exist_ok=True)
    (path / "package.json").write_text(
        json.dumps({"scripts": {"build": "vite build"}, "devDependencies": {"vite": "local"}}),
        encoding="utf-8",
    )
    vite = path / "node_modules" / "vite" / "bin" / "vite.js"
    vite.parent.mkdir(parents=True, exist_ok=True)
    vite.write_text("// test fixture only", encoding="utf-8")
    return path


def test_build_target_crud_is_workspace_scoped_and_audited(client, workspace, tmp_path):
    target_path = _make_vite_workspace(workspace / "sample-vite-app")
    created = client.post(
        "/api/v1/releases/targets",
        json={"name": " Sample app ", "workspace_path": str(target_path)},
    )
    assert created.status_code == 201, created.text
    target = created.json()
    assert target["name"] == "Sample app"
    assert target["build_system"] == "vite"

    listing = client.get("/api/v1/releases/targets")
    assert listing.status_code == 200
    assert listing.json() == {"items": [target], "total": 1}

    duplicate = client.post(
        "/api/v1/releases/targets",
        json={"name": "Sample app", "workspace_path": str(target_path)},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "BUILD_TARGET_NAME_EXISTS"

    invalid = client.post(
        "/api/v1/releases/targets",
        json={"name": "Outside", "workspace_path": str(tmp_path / "outside")},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "BUILD_TARGET_PATH_NOT_ALLOWED"

    broken_path = workspace / "not-a-vite-app"
    broken_path.mkdir()
    invalid = client.post(
        "/api/v1/releases/targets",
        json={"name": "Broken", "workspace_path": str(broken_path)},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "BUILD_TARGET_INVALID"

    updated = client.patch(
        f"/api/v1/releases/targets/{target['id']}",
        json={"name": "Sample app updated", "workspace_path": str(target_path)},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Sample app updated"

    audit = client.app.state.db.fetch_all(
        "SELECT action,detail FROM audit_logs WHERE entity_type='release_build_target' ORDER BY id"
    )
    assert [row["action"] for row in audit] == ["release.target.create", "release.target.update"]
    assert str(target_path) not in " ".join(row["detail"] for row in audit)

    deleted = client.delete(f"/api/v1/releases/targets/{target['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"id": target["id"], "deleted": True}
    assert client.get("/api/v1/releases/targets").json() == {"items": [], "total": 0}


def test_release_uses_selected_build_target_and_preserves_target_label(client, workspace, monkeypatch):
    _mark_quality_ready(client)
    target_path = _make_vite_workspace(workspace / "selected-app")
    target_response = client.post(
        "/api/v1/releases/targets",
        json={"name": "Selected Vite App", "workspace_path": str(target_path)},
    )
    assert target_response.status_code == 201, target_response.text
    target = target_response.json()
    builds = []

    def fake_build(stage, version, build_path):
        builds.append(build_path)
        stage.mkdir(parents=True)
        (stage / "index.html").write_text(f"<h1>{version}</h1>", encoding="utf-8")
        return "BUILT", "selected target build passed"

    monkeypatch.setattr(releases, "_build", fake_build)
    response = client.post(
        "/api/v1/releases",
        json={"version": "targeted-1", "build_target_id": target["id"]},
    )
    assert response.status_code == 201, response.text
    release = response.json()
    assert builds == [target_path.resolve()]
    assert release["build_target_id"] == target["id"]
    assert release["build_target_name"] == "Selected Vite App"

    artifact = client.get(f"/api/v1/releases/{release['id']}/artifact")
    assert artifact.status_code == 200
    with zipfile.ZipFile(io.BytesIO(artifact.content)) as archive:
        manifest = json.loads(archive.read("release-manifest.json"))
    assert manifest["build_target"] == "Selected Vite App"

    assert client.delete(f"/api/v1/releases/targets/{target['id']}").status_code == 200
    history = client.get(f"/api/v1/releases/{release['id']}").json()
    assert history["build_target_id"] is None
    assert history["build_target_name"] == "Selected Vite App"


def test_build_targets_require_owner_authentication(anon_client, workspace):
    target_path = _make_vite_workspace(workspace / "private-app")
    response = anon_client.post(
        "/api/v1/releases/targets",
        json={"name": "Private", "workspace_path": str(target_path)},
    )
    assert response.status_code == 401


def test_release_retention_previews_confirms_and_stays_inside_runtime(client, settings, tmp_path):
    db = client.app.state.db
    settings.releases_dir.mkdir(parents=True, exist_ok=True)
    inside_paths = []
    for index in range(1, 5):
        artifact = settings.releases_dir / f"old-{index}.zip"
        artifact.write_bytes((f"artifact-{index}" * 10).encode("utf-8"))
        inside_paths.append(artifact)
        db.execute(
            "INSERT INTO releases(id,version,status,artifact_filename,artifact_bytes,sha256,started_at,actor) "
            "VALUES(?,?,'BUILT',?,?,?,?,?)",
            (f"rel_old_{index}", f"1.0.{index}", str(artifact), artifact.stat().st_size, f"{index:064x}", f"2026-01-0{index}T00:00:00Z", "test"),
        )

    outside_artifact = tmp_path / "outside-release.zip"
    outside_artifact.write_bytes(b"must stay outside")
    db.execute(
        "INSERT INTO releases(id,version,status,artifact_filename,artifact_bytes,sha256,started_at,actor) "
        "VALUES('rel_outside','2.0.0','BUILT',?,?,?,'2025-01-01T00:00:00Z','test')",
        (str(outside_artifact), outside_artifact.stat().st_size, "f" * 64),
    )

    policy = client.put("/api/v1/releases/retention", json={"keep_last": 1})
    assert policy.status_code == 200
    preview = client.get("/api/v1/releases/retention")
    assert preview.status_code == 200, preview.text
    assert preview.json()["candidate_count"] == len(preview.json()["candidates"])
    preview_versions = {item["version"] for item in preview.json()["candidates"]}
    assert preview_versions
    assert preview.json()["skipped_unavailable_or_unsafe"] == 1
    assert preview.json()["has_more"] is False
    assert all("_path" not in item and "_sha256" not in item for item in preview.json()["candidates"])

    # A file appearing between preview and confirmation makes the confirmation stale.
    new_older = settings.releases_dir / "newer-than-old-set.zip"
    new_older.write_bytes(b"changed preview set")
    db.execute(
        "INSERT INTO releases(id,version,status,artifact_filename,artifact_bytes,sha256,started_at,actor) "
        "VALUES('rel_newer_old','3.0.0','BUILT',?,?,?,'2025-02-01T00:00:00Z','test')",
        (str(new_older), new_older.stat().st_size, "a" * 64),
    )
    stale = client.post(
        "/api/v1/releases/retention/prune",
        json={"confirm": True, "preview_token": preview.json()["preview_token"]},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "RELEASE_RETENTION_PREVIEW_STALE"
    assert all(path.exists() for path in inside_paths)

    fresh = client.get("/api/v1/releases/retention").json()
    fresh_versions = {item["version"] for item in fresh["candidates"]}
    no_confirmation = client.post(
        "/api/v1/releases/retention/prune",
        json={"confirm": False, "preview_token": fresh["preview_token"]},
    )
    assert no_confirmation.status_code == 422
    assert all(path.exists() for path in inside_paths)

    pruned = client.post(
        "/api/v1/releases/retention/prune",
        json={"confirm": True, "preview_token": fresh["preview_token"]},
    )
    assert pruned.status_code == 200, pruned.text
    assert pruned.json()["removed_count"] == len(fresh_versions)
    assert pruned.json()["skipped_unavailable_or_unsafe"] == 1
    assert pruned.json()["keep_last"] == 1
    for index, path in enumerate(inside_paths, start=1):
        assert path.exists() is (f"1.0.{index}" not in fresh_versions)
    assert new_older.exists() is ("3.0.0" not in fresh_versions)
    assert outside_artifact.exists()
    rows = db.fetch_all("SELECT id,version,artifact_filename FROM releases WHERE id LIKE 'rel_old_%'")
    for row in rows:
        if row["version"] in fresh_versions:
            assert row["artifact_filename"] is None
        else:
            assert row["artifact_filename"] is not None


def test_release_retention_requires_authentication(anon_client):
    assert anon_client.get("/api/v1/releases/retention").status_code == 401
    response = anon_client.post(
        "/api/v1/releases/retention/prune",
        json={"confirm": True, "preview_token": "0" * 64},
    )
    assert response.status_code == 401


def test_release_retention_requires_strict_confirmation(client):
    preview = client.get("/api/v1/releases/retention").json()
    strict = client.post(
        "/api/v1/releases/retention/prune",
        json={"confirm": "yes", "preview_token": preview["preview_token"]},
    )
    assert strict.status_code == 422
