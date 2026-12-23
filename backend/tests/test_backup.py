"""Backup, verification and restore.

Restore is the most dangerous operation in the product, so these tests are
deliberately adversarial: tampered files, missing files, and a restore that
fails its integrity check must all refuse rather than proceed.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.services.backup import (
    BackupError,
    BackupService,
    DropboxFolderTarget,
    LocalFolderTarget,
    RestoreError,
    _sha256_file,
)


@pytest.fixture()
def backup_service(settings: Settings, client: TestClient) -> BackupService:
    from app.services.audit import AuditService

    target = LocalFolderTarget(settings.runtime_root / "backups")
    return BackupService(
        client.app.state.db,
        AuditService(client.app.state.db),
        target=target,
        verify_restore=True,
    )


class TestBackupCreation:
    def test_creates_a_verified_snapshot(self, backup_service: BackupService) -> None:
        result = backup_service.create(reason="test")
        path = Path(result.filename)
        assert path.exists()
        assert result.integrity_check == "ok"
        assert result.bytes > 0
        assert len(result.sha256) == 64

    def test_manifest_is_written_and_matches(self, backup_service: BackupService) -> None:
        result = backup_service.create(reason="manifest")
        manifest_path = Path(result.filename).parent / "manifest.json"
        assert manifest_path.exists()

        import json

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["backup_id"] == result.id
        assert manifest["files"][0]["sha256"] == result.sha256
        assert manifest["files"][0]["bytes"] == result.bytes
        assert manifest["schema_version"] >= 4
        assert manifest["reason"] == "manifest"

    def test_snapshot_hash_matches_the_file_on_disk(
        self, backup_service: BackupService
    ) -> None:
        result = backup_service.create()
        assert _sha256_file(Path(result.filename)) == result.sha256

    def test_records_the_backup_in_the_database(
        self, backup_service: BackupService, client: TestClient
    ) -> None:
        result = backup_service.create()
        row = client.app.state.db.fetch_one(
            "SELECT * FROM backups WHERE id = ?", (result.id,)
        )
        assert row is not None
        assert row["status"] == "VERIFIED"
        assert row["verified_at"] is not None

    def test_never_overwrites_an_existing_backup(
        self, backup_service: BackupService, client: TestClient
    ) -> None:
        """Two backups that resolve to the same id must not overwrite each other.

        Both the timestamp and the random suffix are frozen so the second call
        deterministically collides with the first. Without freezing, a call that
        crosses a second boundary legitimately gets a new id and proves nothing.
        """
        import app.services.backup as backup_module

        class FrozenDatetime(backup_module.datetime):
            @classmethod
            def now(cls, tz=None):  # type: ignore[override]
                return cls(2024, 1, 1, 0, 0, 0, tzinfo=tz)

        original_new_id = backup_module.new_id
        original_datetime = backup_module.datetime
        try:
            backup_module.new_id = lambda prefix: "deadbeef"
            backup_module.datetime = FrozenDatetime
            first = backup_service.create()
            assert first.id.endswith("deadbeef")
            with pytest.raises(BackupError):
                backup_service.create()
        finally:
            backup_module.new_id = original_new_id
            backup_module.datetime = original_datetime

    def test_snapshot_contains_real_data(
        self, backup_service: BackupService, client: TestClient, project: dict
    ) -> None:
        result = backup_service.create()
        assert result.operations["projects"] == 1

    def test_list_returns_newest_first(self, backup_service: BackupService) -> None:
        backup_service.create(reason="first")
        backup_service.create(reason="second")
        rows = backup_service.list()
        assert len(rows) == 2
        assert rows[0]["created_at"] >= rows[1]["created_at"]


class TestVerification:
    def test_verify_reports_hash_match(self, backup_service: BackupService) -> None:
        result = backup_service.create()
        verdict = backup_service.verify(result.id)
        assert verdict["verified"] is True
        assert verdict["hash_match"] is True
        assert verdict["integrity_check"] == "ok"
        assert verdict["restore_verified"] is True

    def test_tampered_file_fails_verification(
        self, backup_service: BackupService
    ) -> None:
        result = backup_service.create()
        path = Path(result.filename)
        # Flip a byte in the middle of the file without touching the manifest.
        raw = bytearray(path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        path.write_bytes(bytes(raw))

        verdict = backup_service.verify(result.id)
        assert verdict["verified"] is False
        assert verdict["hash_match"] is False

    def test_missing_file_fails_verification(
        self, backup_service: BackupService
    ) -> None:
        result = backup_service.create()
        Path(result.filename).unlink()
        with pytest.raises(BackupError):
            backup_service.verify(result.id)

    def test_unknown_backup_is_not_found(self, backup_service: BackupService) -> None:
        from app.core.errors import NotFoundError

        with pytest.raises(NotFoundError):
            backup_service.verify("bkp_missing")


class TestRestore:
    def test_round_trip_restores_earlier_state(
        self, backup_service: BackupService, client: TestClient
    ) -> None:
        """Create a project, back up, add another, restore, and prove the
        second project is gone while the first survives."""
        first = client.post("/api/v1/projects", json={"name": "Before backup"}).json()
        snapshot = backup_service.create(reason="before second project")

        client.post("/api/v1/projects", json={"name": "After backup"})
        assert len(client.get("/api/v1/projects").json()["items"]) == 2

        outcome = backup_service.restore(snapshot.id)
        assert outcome["restored"] is True
        assert outcome["restart_required"] is True

        # Re-open the database to observe the restored file.
        names = {
            row["name"]
            for row in client.app.state.db.fetch_all("SELECT name FROM projects")
        }
        assert names == {"Before backup"}
        assert first["name"] in names

    def test_restore_writes_a_safety_copy(
        self, backup_service: BackupService, client: TestClient
    ) -> None:
        snapshot = backup_service.create()
        client.post("/api/v1/projects", json={"name": "Will be lost"})

        outcome = backup_service.restore(snapshot.id)
        safety = Path(outcome["safety_copy"])
        assert safety.exists()
        assert safety.stat().st_size > 0

    def test_restore_refuses_a_tampered_backup(
        self, backup_service: BackupService
    ) -> None:
        snapshot = backup_service.create()
        path = Path(snapshot.filename)
        raw = bytearray(path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        path.write_bytes(bytes(raw))

        with pytest.raises(RestoreError):
            backup_service.restore(snapshot.id)

    def test_restore_refuses_a_missing_backup(
        self, backup_service: BackupService
    ) -> None:
        snapshot = backup_service.create()
        Path(snapshot.filename).unlink()
        with pytest.raises(RestoreError):
            backup_service.restore(snapshot.id)

    def test_restore_leaves_the_database_readable(
        self, backup_service: BackupService, client: TestClient
    ) -> None:
        snapshot = backup_service.create()
        backup_service.restore(snapshot.id)
        assert client.app.state.db.integrity_check() == "ok"


class TestRestoreEndpoint:
    def test_requires_confirmation_word(
        self, client: TestClient, backup_service: BackupService
    ) -> None:
        snapshot = backup_service.create()
        response = client.post(
            f"/api/v1/backups/{snapshot.id}/restore", json={"confirm": "yes"}
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

    def test_requires_auth(self, anon_client: TestClient) -> None:
        assert anon_client.post(
            "/api/v1/backups/bkp_x/restore", json={"confirm": "RESTORE"}
        ).status_code == 401

    def test_create_and_list_via_api(self, client: TestClient) -> None:
        created = client.post("/api/v1/backups", json={"reason": "api"})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["integrity_check"] == "ok"

        listed = client.get("/api/v1/backups").json()
        assert any(item["id"] == body["id"] for item in listed["items"])

    def test_verify_via_api(self, client: TestClient) -> None:
        created = client.post("/api/v1/backups", json={}).json()
        verdict = client.post(f"/api/v1/backups/{created['id']}/verify").json()
        assert verdict["verified"] is True


class TestTargets:
    def test_dropbox_target_creates_its_directory(self, tmp_path: Path) -> None:
        root = tmp_path / "Dropbox" / "DeveloperOS" / "backups"
        assert not root.exists()
        target = DropboxFolderTarget(root)
        assert target.name == "dropbox"
        assert root.exists()
        assert target.destination("bkp_1").exists()

    def test_dropbox_target_never_deletes_anything(self, tmp_path: Path) -> None:
        root = tmp_path / "dropbox"
        root.mkdir()
        existing = root / "user-file.txt"
        existing.write_text("do not touch", encoding="utf-8")

        target = DropboxFolderTarget(root)
        target.destination("bkp_new")
        assert existing.read_text(encoding="utf-8") == "do not touch"

    def test_target_exists_checks_the_hash(self, tmp_path: Path) -> None:
        target = LocalFolderTarget(tmp_path)
        file = tmp_path / "file.bin"
        file.write_bytes(b"payload")
        digest = _sha256_file(file)
        assert target.exists("file.bin", sha256=digest)
        assert not target.exists("file.bin", sha256="0" * 64)
        assert not target.exists("absent.bin", sha256=digest)
