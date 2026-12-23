"""Bounded local documentation indexing scoped to one Developer OS project."""

from __future__ import annotations

import hashlib
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import (
    AuditDep,
    AuthDep,
    DatabaseDep,
    EventsDep,
    WorkspaceRootsDep,
    require_auth,
)
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.security.paths import resolve_within

router = APIRouter(
    prefix="/projects/{project_id}/documents",
    tags=["project documents"],
    dependencies=[Depends(require_auth)],
)

MAX_DOCUMENTS_PER_SCAN = 500
MAX_DIRECTORIES_PER_SCAN = 2_000
MAX_ENTRIES_PER_SCAN = 20_000
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_DOCUMENTS_PER_PROJECT = 5_000
DOCUMENT_SUFFIXES = {".md", ".mdx", ".rst", ".txt", ".adoc", ".asciidoc"}
IGNORED_DIRECTORIES = {
    ".git", ".codex", ".ssh", ".vscode", ".idea", ".cache", ".next", ".nuxt",
    ".venv", "venv", "virtualenv", "node_modules", "vendor", "third_party",
    "third-party", "dist", "build", "target", "coverage", "secrets", "backups",
    "data", "logs", "tmp", "runtime",
}


class DocumentIndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_path: str = Field(min_length=1, max_length=500)


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & reparse_flag)


def _modified_at(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="milliseconds")
    except OSError:
        return None


def _scan_documents(root: Path, roots: list[str]) -> tuple[list[dict[str, Any]], int, bool]:
    """Read only bounded UTF-8 documentation files; never follows links."""
    documents: list[dict[str, Any]] = []
    skipped = 0
    total_bytes = 0
    truncated = False
    pending = [root]
    visited_directories = 0
    visited_entries = 0

    while pending:
        directory = pending.pop()
        visited_directories += 1
        if visited_directories > MAX_DIRECTORIES_PER_SCAN:
            truncated = True
            break
        try:
            entries = []
            remaining_entries = MAX_ENTRIES_PER_SCAN - visited_entries
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    if len(entries) >= remaining_entries:
                        truncated = True
                        break
                    entries.append(entry)
            entries.sort(key=lambda entry: entry.name.casefold())
        except OSError:
            skipped += 1
            continue
        visited_entries += len(entries)

        child_directories: list[Path] = []
        for entry_index, entry in enumerate(entries):
            name = entry.name
            try:
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
            except OSError:
                skipped += 1
                continue
            if stat.S_ISDIR(info.st_mode):
                if name.startswith(".") or name.casefold() in IGNORED_DIRECTORIES or _is_reparse_point(path):
                    skipped += 1
                    continue
                child_directories.append(path)
                continue
            if not stat.S_ISREG(info.st_mode) or _is_reparse_point(path):
                skipped += 1
                continue
            if path.suffix.casefold() not in DOCUMENT_SUFFIXES:
                continue
            if name.startswith(".") or any(token in name.casefold() for token in ("secret", "credential", "password")):
                skipped += 1
                continue
            if info.st_size > MAX_FILE_BYTES or total_bytes + info.st_size > MAX_TOTAL_BYTES:
                skipped += 1
                continue
            try:
                resolve_within(path, roots)
                with path.open("rb") as file_handle:
                    content_bytes = file_handle.read(MAX_FILE_BYTES + 1)
                if len(content_bytes) > MAX_FILE_BYTES or total_bytes + len(content_bytes) > MAX_TOTAL_BYTES or b"\x00" in content_bytes:
                    skipped += 1
                    continue
                content = content_bytes.decode("utf-8")
            except (OSError, UnicodeDecodeError, AppError):
                skipped += 1
                continue

            relative_path = path.relative_to(root).as_posix()
            total_bytes += len(content_bytes)
            documents.append({
                "relative_path": relative_path,
                "title": path.stem[:200],
                "content": content,
                "sha256": hashlib.sha256(content_bytes).hexdigest(),
                "byte_count": len(content_bytes),
                "modified_at": _modified_at(path),
            })
            if len(documents) >= MAX_DOCUMENTS_PER_SCAN:
                truncated = bool(child_directories or entry_index < len(entries) - 1 or pending)
                break

        if truncated:
            break
        pending.extend(reversed(child_directories))

    return documents, skipped, truncated


def _project_or_404(db: DatabaseDep, project_id: str):
    project = db.fetch_one("SELECT id,status,local_path FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    return project


@router.post("/index", status_code=status.HTTP_200_OK)
def index_project_documents(
    project_id: str,
    payload: DocumentIndexRequest,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    roots: WorkspaceRootsDep,
) -> dict[str, Any]:
    project = _project_or_404(db, project_id)
    if project["status"] != "ACTIVE":
        raise ConflictError("Cannot index documentation for an archived project", code="PROJECT_ARCHIVED")
    root = resolve_within(payload.workspace_path, roots)
    if project["local_path"]:
        project_root = resolve_within(str(project["local_path"]), roots)
        if root != project_root and project_root not in root.parents:
            raise AppError(
                "The selected documentation root must be inside this project's configured workspace.",
                status_code=400,
                code="PROJECT_WORKSPACE_MISMATCH",
            )
    if not root.is_dir() or _is_reparse_point(root) or root.name.startswith(".") or root.name.casefold() in IGNORED_DIRECTORIES:
        raise AppError("The selected documentation root must be a regular directory.", status_code=422, code="DOCUMENT_ROOT_INVALID")

    documents, skipped_count, truncated = _scan_documents(root, roots)
    now = utc_now_iso()
    indexed_count = 0
    unchanged_count = 0
    with db.transaction() as conn:
        project_count = conn.execute(
            "SELECT COUNT(*) FROM project_documents WHERE project_id=?", (project_id,)
        ).fetchone()[0]
        existing = {
            str(row["relative_path"]): row
            for row in conn.execute(
                "SELECT id,relative_path,sha256 FROM project_documents WHERE project_id=? AND workspace_path=?",
                (project_id, str(root)),
            )
        }
        new_paths = sum(1 for item in documents if item["relative_path"] not in existing)
        if int(project_count) + new_paths > MAX_DOCUMENTS_PER_PROJECT:
            raise AppError(
                "The project documentation index is full; remove old snapshots before indexing more files.",
                status_code=409,
                code="DOCUMENT_INDEX_LIMIT",
            )

        for item in documents:
            old = existing.get(item["relative_path"])
            if old is not None and old["sha256"] == item["sha256"]:
                unchanged_count += 1
                continue
            document_id = str(old["id"]) if old is not None else new_id("doc")
            conn.execute(
                "INSERT INTO project_documents(id,project_id,workspace_path,relative_path,title,content,sha256,byte_count,modified_at,indexed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(project_id,workspace_path,relative_path) DO UPDATE SET "
                "title=excluded.title,content=excluded.content,sha256=excluded.sha256,byte_count=excluded.byte_count,modified_at=excluded.modified_at,indexed_at=excluded.indexed_at",
                (document_id, project_id, str(root), item["relative_path"], item["title"], item["content"], item["sha256"], item["byte_count"], item["modified_at"], now),
            )
            indexed_count += 1

    audit.record(AuditEntry(
        actor=auth.user.id,
        action="project.documents.index",
        entity_type="project",
        entity_id=project_id,
        detail={"indexed": indexed_count, "unchanged": unchanged_count, "skipped": skipped_count, "truncated": truncated},
    ))
    events.emit(
        channel="system",
        event_type="project.documents_indexed",
        payload={"project_id": project_id, "indexed": indexed_count, "unchanged": unchanged_count, "skipped": skipped_count, "truncated": truncated},
    )
    return {
        "project_id": project_id,
        "indexed_count": indexed_count,
        "unchanged_count": unchanged_count,
        "skipped_count": skipped_count,
        "truncated": truncated,
    }


@router.get("")
def list_project_documents(
    project_id: str,
    auth: AuthDep,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _project_or_404(db, project_id)
    total = db.fetch_one("SELECT COUNT(*) AS n FROM project_documents WHERE project_id=?", (project_id,))
    rows = db.fetch_all(
        "SELECT id,relative_path,title,sha256,byte_count,modified_at,indexed_at FROM project_documents "
        "WHERE project_id=? ORDER BY relative_path LIMIT ? OFFSET ?",
        (project_id, limit, offset),
    )
    return {"items": [dict(row) for row in rows], "total": int(total["n"] if total else 0), "limit": limit, "offset": offset}


@router.get("/search")
def search_project_documents(
    project_id: str,
    auth: AuthDep,
    db: DatabaseDep,
    query: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    _project_or_404(db, project_id)
    term = query.strip()
    if not term:
        raise AppError("Search text cannot be blank.", status_code=422, code="DOCUMENT_QUERY_EMPTY")
    if not any(character.isalnum() for character in term):
        # FTS tokenizers discard punctuation-only input. Preserve the previous
        # literal lookup behavior for this narrow case without invoking MATCH.
        rows = db.fetch_all(
            "SELECT id,relative_path,title,content,sha256,indexed_at FROM project_documents "
            "WHERE project_id=? AND instr(content,?)>0 ORDER BY indexed_at DESC,relative_path LIMIT ?",
            (project_id, term, limit),
        )
        items = []
        for row in rows:
            content = str(row["content"])
            position = content.find(term)
            start, end = max(0, position - 180), min(len(content), position + len(term) + 320)
            snippet = ("…" if start else "") + content[start:end] + ("…" if end < len(content) else "")
            items.append({
                "id": row["id"],
                "relative_path": row["relative_path"],
                "title": row["title"],
                "sha256": row["sha256"],
                "indexed_at": row["indexed_at"],
                "snippet": snippet,
            })
    else:
        # Quote the input as one phrase so FTS syntax in user text is always
        # treated as search text. Search only indexed document bodies here.
        phrase = '"' + term.replace('"', '""') + '"'
        fts_query = f"content : {phrase}"
        rows = db.fetch_all(
            "SELECT d.id,d.relative_path,d.title,d.sha256,d.indexed_at, "
            "snippet(project_documents_fts,1,'','','…',48) AS snippet "
            "FROM project_documents_fts JOIN project_documents d "
            "ON d.rowid=project_documents_fts.rowid "
            "WHERE project_documents_fts MATCH ? AND d.project_id=? "
            "ORDER BY bm25(project_documents_fts),d.indexed_at DESC,d.relative_path LIMIT ?",
            (fts_query, project_id, limit),
        )
        items = [dict(row) for row in rows]
    return {"project_id": project_id, "query": term, "items": items, "count": len(items)}


@router.get("/{document_id}")
def get_project_document(
    project_id: str,
    document_id: str,
    auth: AuthDep,
    db: DatabaseDep,
) -> dict[str, Any]:
    _project_or_404(db, project_id)
    row = db.fetch_one(
        "SELECT id,relative_path,title,content,sha256,byte_count,modified_at,indexed_at "
        "FROM project_documents WHERE id=? AND project_id=?",
        (document_id, project_id),
    )
    if row is None:
        raise NotFoundError("Indexed document not found", code="DOCUMENT_NOT_FOUND")
    return dict(row)
