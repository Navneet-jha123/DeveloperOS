"""Fixed-profile local frontend packaging; publishing remains out of scope."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator

from app.api.dependencies import AuditDep, DatabaseDep, EventsDep, OwnerAuthDep, SettingsDep, WorkspaceRootsDep
from app.core.errors import AppError, ConflictError, DatabaseError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.security.paths import PathViolationError, resolve_within

router = APIRouter(prefix="/releases", tags=["releases"])
_LOCK = threading.Lock()
_MAX_OUTPUT = 24_000
_RETENTION_BATCH_LIMIT = 200
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,39}$")
_PROJECT_ROOT = Path(__file__).resolve().parents[4]


class ReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str | None = Field(default=None, max_length=40)
    release_notes: str = Field(default="", max_length=4000)
    build_target_id: str | None = Field(default=None, max_length=80)


class BuildTargetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    workspace_path: str = Field(min_length=1, max_length=2048)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        name = value.strip()
        if not name or any(ord(char) < 32 for char in name):
            raise ValueError("name must contain visible text without control characters")
        return name


class ReleaseRetentionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keep_last: StrictInt = Field(ge=1, le=100)


class ReleaseRetentionPruneRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: StrictBool
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")


def _environment() -> dict[str, str]:
    keys = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH")
    return {key: os.environ[key] for key in keys if key in os.environ}


def _quality_ready(db: DatabaseDep) -> bool:
    for profile in ("backend_tests", "frontend_lint", "frontend_build"):
        row = db.fetch_one("SELECT status FROM quality_runs WHERE profile=? ORDER BY started_at DESC,id DESC LIMIT 1", (profile,))
        if row is None or row["status"] != "PASSED":
            return False
    return True


def _build(stage: Path, version: str, target_path: Path | None = None) -> tuple[str, str | None]:
    frontend = target_path or (_PROJECT_ROOT / "frontend")
    node = shutil.which("node.exe") or shutil.which("node")
    tsc = frontend / "node_modules" / "typescript" / "bin" / "tsc"
    vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
    package_json = frontend / "package.json"
    if not node or not package_json.is_file() or not vite.is_file():
        return "UNAVAILABLE", "Node.js, package.json and installed Vite dependencies are required."
    stage.mkdir(parents=True, exist_ok=False)
    outputs: list[str] = []
    commands: list[list[str]] = []
    if target_path is None and tsc.is_file():
        commands.append([node, str(tsc), "-b"])
    commands.append([node, str(vite), "build", "--outDir", str(stage)])
    for command in commands:
        try:
            result = subprocess.run(
                command,
                cwd=frontend,
                env=_environment(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            outputs.append(str(exc.stdout or "") + str(exc.stderr or "") + "\nTimed out.")
            return "TIMED_OUT", "\n".join(outputs)[-_MAX_OUTPUT:]
        except OSError as exc:
            return "UNAVAILABLE", f"{type(exc).__name__}: {exc}"
        outputs.append((result.stdout or "") + (result.stderr or ""))
        if result.returncode != 0:
            return "FAILED", "\n".join(outputs)[-_MAX_OUTPUT:]
    return "BUILT", "\n".join(outputs)[-_MAX_OUTPUT:]


def _manifest(stage: Path, version: str, release_notes: str = "", build_target_name: str = "Developer OS Frontend") -> dict[str, Any]:
    files = []
    for path in sorted(stage.rglob("*")):
        if path.is_file() and not path.is_symlink():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            files.append({"path": path.relative_to(stage).as_posix(), "bytes": path.stat().st_size, "sha256": digest})
    return {
        "format": "developer-os-release",
        "version": version,
        "created_at": utc_now_iso(),
        "release_notes": release_notes,
        "build_target": build_target_name,
        "files": files,
    }


def _target_path(workspace_path: str, workspace_roots: list[str]) -> Path:
    try:
        target = resolve_within(workspace_path, workspace_roots)
    except PathViolationError as exc:
        raise AppError("Build target must be inside an approved workspace", status_code=400, code="BUILD_TARGET_PATH_NOT_ALLOWED") from exc
    if not target.is_dir():
        raise AppError("Build target directory does not exist", status_code=422, code="BUILD_TARGET_INVALID")
    package_json = target / "package.json"
    vite = target / "node_modules" / "vite" / "bin" / "vite.js"
    if not package_json.is_file():
        raise AppError("Build target must contain package.json", status_code=422, code="BUILD_TARGET_INVALID")
    try:
        package_json.resolve(strict=True).relative_to(target)
        package = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise AppError("Build target package.json could not be read", status_code=422, code="BUILD_TARGET_INVALID") from exc
    if not isinstance(package, dict) or not isinstance(package.get("scripts"), dict) or not isinstance(package["scripts"].get("build"), str):
        raise AppError("Build target must define a build script", status_code=422, code="BUILD_TARGET_INVALID")
    if not vite.is_file():
        raise AppError("Build target must have Vite installed locally", status_code=422, code="BUILD_TARGET_INVALID")
    try:
        vite.resolve(strict=True).relative_to(target)
    except (OSError, ValueError) as exc:
        raise AppError("Vite executable must resolve inside the build target", status_code=422, code="BUILD_TARGET_INVALID") from exc
    return target


def _build_target_record(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "workspace_path": row["workspace_path"],
        "build_system": row["build_system"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _retention_keep_last(db: DatabaseDep) -> int:
    row = db.fetch_one("SELECT value FROM settings WHERE key='release.retention.keep_last'")
    try:
        return min(100, max(1, int(row["value"]))) if row else 20
    except (TypeError, ValueError):
        return 20


def _retention_candidates(db: DatabaseDep, settings: SettingsDep) -> tuple[list[dict[str, Any]], int, bool, int]:
    keep_last = _retention_keep_last(db)
    rows = db.fetch_all(
        "SELECT id,version,artifact_filename,artifact_bytes,sha256,started_at FROM releases "
        "WHERE status='BUILT' AND artifact_filename IS NOT NULL "
        "ORDER BY started_at DESC,id DESC LIMIT ?",
        (keep_last + _RETENTION_BATCH_LIMIT + 1,),
    )
    has_more = len(rows) > keep_last + _RETENTION_BATCH_LIMIT
    rows = rows[keep_last:keep_last + _RETENTION_BATCH_LIMIT]
    release_root = settings.releases_dir.resolve()
    candidates: list[dict[str, Any]] = []
    skipped = 0
    for row in rows[keep_last:]:
        path = Path(row["artifact_filename"])
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(release_root)
            if path.is_symlink() or not resolved.is_file():
                skipped += 1
                continue
        except (OSError, ValueError):
            skipped += 1
            continue
        candidates.append({
            "id": row["id"],
            "version": row["version"],
            "artifact_bytes": int(row["artifact_bytes"] or resolved.stat().st_size),
            "started_at": row["started_at"],
            "_sha256": row["sha256"],
            "_path": resolved,
        })
    return candidates, skipped, has_more, keep_last


def _retention_preview_token(candidates: list[dict[str, Any]], keep_last: int) -> str:
    content = [
        {
            "id": item["id"],
            "version": item["version"],
            "path": str(item["_path"]),
            "sha256": item["_sha256"],
            "artifact_bytes": item["artifact_bytes"],
            "started_at": item["started_at"],
        }
        for item in candidates
    ]
    encoded = json.dumps({"keep_last": keep_last, "items": content}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@router.get("/retention")
def get_release_retention(auth: OwnerAuthDep, db: DatabaseDep, settings: SettingsDep) -> dict[str, Any]:
    candidates, skipped, has_more, keep_last = _retention_candidates(db, settings)
    return {
        "keep_last": keep_last,
        "candidate_count": len(candidates),
        "candidate_bytes": sum(item["artifact_bytes"] for item in candidates),
        "skipped_unavailable_or_unsafe": skipped,
        "has_more": has_more,
        "preview_token": _retention_preview_token(candidates, keep_last),
        "candidates": [{key: value for key, value in item.items() if not key.startswith("_")} for item in candidates],
    }


@router.put("/retention")
def update_release_retention(
    payload: ReleaseRetentionPolicy,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, int]:
    previous = _retention_keep_last(db)
    db.execute(
        "INSERT INTO settings(key,value,updated_at) VALUES('release.retention.keep_last',?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (str(payload.keep_last), utc_now_iso()),
    )
    audit.record(AuditEntry(
        actor=auth.user.id,
        action="release.retention.update",
        entity_type="release_settings",
        entity_id="release.retention.keep_last",
        detail={"previous_keep_last": previous, "keep_last": payload.keep_last},
    ))
    events.emit(channel="system", event_type="release.retention_updated", payload={"keep_last": payload.keep_last})
    return {"keep_last": payload.keep_last}


@router.post("/retention/prune")
def prune_release_artifacts(
    payload: ReleaseRetentionPruneRequest,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    settings: SettingsDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    if not payload.confirm:
        raise AppError("Set confirm=true to remove the previewed older artifacts", status_code=422, code="RELEASE_RETENTION_CONFIRMATION_REQUIRED")
    if not _LOCK.acquire(blocking=False):
        raise ConflictError("A release build is in progress", code="RELEASE_BUSY")
    try:
        candidates, skipped, has_more, keep_last = _retention_candidates(db, settings)
        if _retention_preview_token(candidates, keep_last) != payload.preview_token:
            raise ConflictError("Release artifacts changed after the preview; review the refreshed retention list", code="RELEASE_RETENTION_PREVIEW_STALE")
        removed_count = 0
        removed_bytes = 0
        for item in candidates:
            try:
                item["_path"].unlink()
            except OSError:
                skipped += 1
                continue
            db.execute(
                "UPDATE releases SET artifact_filename=NULL WHERE id=?",
                (item["id"],),
            )
            removed_count += 1
            removed_bytes += item["artifact_bytes"]
        if removed_count:
            detail = {"removed_count": removed_count, "removed_bytes": removed_bytes, "keep_last": _retention_keep_last(db)}
            audit.record(AuditEntry(actor=auth.user.id, action="release.retention.prune", entity_type="release_artifacts", entity_id=None, detail=detail))
            events.emit(channel="system", event_type="release.retention_pruned", payload=detail)
        return {
            "removed_count": removed_count,
            "removed_bytes": removed_bytes,
            "skipped_unavailable_or_unsafe": skipped,
            "keep_last": keep_last,
            "has_more": has_more,
        }
    finally:
        _LOCK.release()


@router.get("/targets")
def list_build_targets(auth: OwnerAuthDep, db: DatabaseDep) -> dict[str, Any]:
    rows = db.fetch_all("SELECT * FROM release_build_targets ORDER BY name COLLATE NOCASE,id")
    return {"items": [_build_target_record(row) for row in rows], "total": len(rows)}


@router.post("/targets", status_code=status.HTTP_201_CREATED)
def create_build_target(
    payload: BuildTargetRequest,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    roots: WorkspaceRootsDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    target_path = _target_path(payload.workspace_path, roots)
    target_id = new_id("btg")
    now = utc_now_iso()
    count = db.fetch_one("SELECT COUNT(*) AS total FROM release_build_targets")
    if count and int(count["total"]) >= 100:
        raise ConflictError("At most 100 build targets can be saved", code="BUILD_TARGET_CAPACITY")
    try:
        db.execute(
            "INSERT INTO release_build_targets(id,name,workspace_path,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (target_id, payload.name, str(target_path), auth.user.id, now, now),
        )
    except DatabaseError as exc:
        if "UNIQUE constraint failed" in str(exc):
            raise ConflictError("A build target with that name already exists", code="BUILD_TARGET_NAME_EXISTS") from exc
        raise
    audit.record(AuditEntry(actor=auth.user.id, action="release.target.create", entity_type="release_build_target", entity_id=target_id, detail={"build_system": "vite"}))
    events.emit(channel="system", event_type="release.target_created", payload={"target_id": target_id})
    row = db.fetch_one("SELECT * FROM release_build_targets WHERE id=?", (target_id,))
    return _build_target_record(row)


@router.patch("/targets/{target_id}")
def update_build_target(
    target_id: str,
    payload: BuildTargetRequest,
    auth: OwnerAuthDep,
    db: DatabaseDep,
    roots: WorkspaceRootsDep,
    audit: AuditDep,
    events: EventsDep,
) -> dict[str, Any]:
    target_path = _target_path(payload.workspace_path, roots)
    with db.transaction() as conn:
        existing = conn.execute("SELECT id FROM release_build_targets WHERE id=?", (target_id,)).fetchone()
        if existing is None:
            raise NotFoundError("Build target not found", code="BUILD_TARGET_NOT_FOUND")
        duplicate = conn.execute("SELECT id FROM release_build_targets WHERE name=? COLLATE NOCASE AND id<>?", (payload.name, target_id)).fetchone()
        if duplicate is not None:
            raise ConflictError("A build target with that name already exists", code="BUILD_TARGET_NAME_EXISTS")
        conn.execute("UPDATE release_build_targets SET name=?,workspace_path=?,updated_at=? WHERE id=?", (payload.name, str(target_path), utc_now_iso(), target_id))
    audit.record(AuditEntry(actor=auth.user.id, action="release.target.update", entity_type="release_build_target", entity_id=target_id, detail={"build_system": "vite"}))
    events.emit(channel="system", event_type="release.target_updated", payload={"target_id": target_id})
    row = db.fetch_one("SELECT * FROM release_build_targets WHERE id=?", (target_id,))
    return _build_target_record(row)


@router.delete("/targets/{target_id}")
def delete_build_target(target_id: str, auth: OwnerAuthDep, db: DatabaseDep, audit: AuditDep, events: EventsDep) -> dict[str, Any]:
    if not _LOCK.acquire(blocking=False):
        raise ConflictError("A release build is in progress", code="RELEASE_BUSY")
    try:
        row = db.fetch_one("SELECT id FROM release_build_targets WHERE id=?", (target_id,))
        if row is None:
            raise NotFoundError("Build target not found", code="BUILD_TARGET_NOT_FOUND")
        db.execute("DELETE FROM release_build_targets WHERE id=?", (target_id,))
        audit.record(AuditEntry(actor=auth.user.id, action="release.target.delete", entity_type="release_build_target", entity_id=target_id, detail={}))
        events.emit(channel="system", event_type="release.target_deleted", payload={"target_id": target_id})
        return {"id": target_id, "deleted": True}
    finally:
        _LOCK.release()


def _record(row: Any, rollback_note: str | None = None, *, include_output: bool = False) -> dict[str, Any]:
    result = dict(row)
    result["rollback_note"] = rollback_note or ("A previous built artifact is retained for manual rollback." if result.get("rollback_to_id") else "No previous built release is available.")
    result["artifact_available"] = bool(result.get("artifact_filename") and Path(result["artifact_filename"]).is_file())
    result.pop("artifact_filename", None)
    if not include_output:
        result.pop("output_text", None)
    return result


@router.post("", status_code=status.HTTP_201_CREATED)
def create_release(payload: ReleaseRequest, auth: OwnerAuthDep, db: DatabaseDep, settings: SettingsDep, events: EventsDep, audit: AuditDep, roots: WorkspaceRootsDep) -> dict:
    if not _quality_ready(db):
        raise ConflictError("All required latest quality checks must pass before packaging", code="RELEASE_QUALITY_GATE_FAILED")
    if not _LOCK.acquire(blocking=False):
        raise ConflictError("Another release build is already running", code="RELEASE_BUSY")
    target_id = payload.build_target_id
    target_name = "Developer OS Frontend"
    target_path: Path | None = None
    if target_id is not None:
        target_row = db.fetch_one("SELECT * FROM release_build_targets WHERE id=?", (target_id,))
        if target_row is None:
            _LOCK.release()
            raise NotFoundError("Build target not found", code="BUILD_TARGET_NOT_FOUND")
        try:
            target_path = _target_path(target_row["workspace_path"], roots)
        except AppError:
            _LOCK.release()
            raise
        target_name = target_row["name"]
    release_id = new_id("rel")
    version = payload.version or datetime.now(UTC).strftime("0.1.0+%Y%m%dT%H%M%S") + f"-{release_id[-6:]}"
    if not _VERSION.fullmatch(version):
        _LOCK.release()
        raise AppError("Version must use letters, numbers, dot, underscore, plus or dash", status_code=422, code="INVALID_RELEASE_VERSION")
    started = utc_now_iso()
    artifact = settings.releases_dir / f"{version}.zip"
    if db.fetch_one("SELECT id FROM releases WHERE version=?", (version,)) or artifact.exists():
        _LOCK.release()
        raise ConflictError("That release version already exists", code="RELEASE_VERSION_EXISTS")
    rollback = db.fetch_one("SELECT id FROM releases WHERE status='BUILT' ORDER BY started_at DESC LIMIT 1")
    stage = Path(tempfile.mkdtemp(prefix=f"release-stage-{release_id}-", dir=settings.tmp_dir)) / "site"
    try:
        with db.transaction() as conn:
            conn.execute("INSERT INTO releases(id,version,status,started_at,actor,rollback_to_id,release_notes,build_target_id,build_target_name) VALUES(?,?,'RUNNING',?,?,?,?,?,?)", (release_id, version, started, auth.user.id, rollback["id"] if rollback else None, payload.release_notes.strip(), target_id, target_name))
        events.emit(channel="system", event_type="release.started", payload={"release_id": release_id, "version": version, "build_target_id": target_id})
        run_status, output = _build(stage, version, target_path) if target_id is not None else _build(stage, version)
        digest = None
        size = 0
        artifact_path = None
        if run_status == "BUILT":
            try:
                manifest = _manifest(stage, version, payload.release_notes.strip(), target_name)
                (stage / "release-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                settings.releases_dir.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(artifact, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                    for path in sorted(stage.rglob("*")):
                        if path.is_file() and not path.is_symlink():
                            archive.write(path, path.relative_to(stage).as_posix())
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                size = artifact.stat().st_size
                artifact_path = str(artifact)
            except Exception as exc:
                run_status, output = "FAILED", f"Artifact packaging failed: {type(exc).__name__}: {exc}"
                artifact.unlink(missing_ok=True)
        finished = utc_now_iso()
        db.execute("UPDATE releases SET status=?,artifact_filename=?,artifact_bytes=?,sha256=?,output_text=?,finished_at=? WHERE id=?", (run_status, artifact_path, size, digest, output[-_MAX_OUTPUT:], finished, release_id))
        audit.record(AuditEntry(actor=auth.user.id, action="release.build", entity_type="release", entity_id=release_id, outcome="SUCCESS" if run_status == "BUILT" else "FAILURE", detail={"version": version, "status": run_status, "sha256": digest, "build_target_id": target_id}))
        events.emit(channel="system", event_type="release.finished", payload={"release_id": release_id, "version": version, "status": run_status, "build_target_id": target_id})
        row = db.fetch_one("SELECT * FROM releases WHERE id=?", (release_id,))
        return _record(row)
    finally:
        shutil.rmtree(stage.parent, ignore_errors=True)
        _LOCK.release()


@router.get("")
def list_releases(auth: OwnerAuthDep, db: DatabaseDep, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    cutoff = datetime.fromtimestamp(datetime.now(UTC).timestamp() - 600, UTC).isoformat(timespec="milliseconds")
    db.execute("UPDATE releases SET status='UNAVAILABLE',finished_at=?,output_text=? WHERE status='RUNNING' AND started_at<?", (utc_now_iso(), "Previous build ended before a result was saved; it was not restarted.", cutoff))
    rows = db.fetch_all("SELECT * FROM releases ORDER BY started_at DESC LIMIT ?", (limit,))
    count = db.fetch_one("SELECT COUNT(*) AS n FROM releases")
    return {"items": [_record(row) for row in rows], "total": int(count["n"]) if count else 0}


@router.get("/{release_id}")
def get_release(release_id: str, auth: OwnerAuthDep, db: DatabaseDep) -> dict:
    row = db.fetch_one("SELECT * FROM releases WHERE id=?", (release_id,))
    if row is None:
        raise NotFoundError("Release not found", code="RELEASE_NOT_FOUND")
    return _record(row, include_output=True)


@router.get("/{release_id}/artifact")
def get_release_artifact(release_id: str, auth: OwnerAuthDep, db: DatabaseDep, settings: SettingsDep):
    row = db.fetch_one("SELECT version,status,artifact_filename FROM releases WHERE id=?", (release_id,))
    if row is None:
        raise NotFoundError("Release not found", code="RELEASE_NOT_FOUND")
    path = Path(row["artifact_filename"]) if row["artifact_filename"] else None
    if row["status"] != "BUILT" or path is None or not path.is_file() or not path.resolve().is_relative_to(settings.releases_dir.resolve()):
        raise AppError("Release artifact is unavailable", status_code=409, code="RELEASE_ARTIFACT_UNAVAILABLE")
    return FileResponse(path, filename=f"developer-os-{row['version']}.zip", media_type="application/zip")
