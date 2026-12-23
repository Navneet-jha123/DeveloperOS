"""Bounded project-local source-symbol indexing for common languages."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import AuditDep, AuthDep, DatabaseDep, EventsDep, WorkspaceRootsDep, require_auth
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.utils import new_id, utc_now_iso
from app.models.entities import AuditEntry
from app.security.paths import PathViolationError, resolve_within

router = APIRouter(
    prefix="/projects/{project_id}/code-index",
    tags=["project code index"],
    dependencies=[Depends(require_auth)],
)

MAX_CODE_FILES_PER_SCAN = 1_000
MAX_DIRECTORIES_PER_SCAN = 2_000
MAX_ENTRIES_PER_SCAN = 20_000
MAX_CODE_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_SYMBOLS_PER_SCAN = 10_000
MAX_CODE_FILES_PER_PROJECT = 10_000
CODE_LANGUAGES = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".cs": "csharp",
}
IGNORED_DIRECTORIES = {
    ".git", ".codex", ".ssh", ".vscode", ".idea", ".cache", ".next", ".nuxt",
    ".venv", "venv", "virtualenv", "node_modules", "vendor", "third_party",
    "third-party", "dist", "build", "target", "coverage", "secrets", "backups",
    "data", "logs", "tmp", "runtime",
}
_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_SENSITIVE_COMPONENT = re.compile(r"(?:secret|credential|password|(^|[._-])tokens?([._-]|$))")
_JS_PATTERNS = (
    ("class", re.compile(rf"^(?:(?:export|declare|abstract|default)\s+)*class\s+({_IDENTIFIER})\b")),
    ("function", re.compile(rf"^(?:(?:export|declare|default|async)\s+)*function\*?\s+({_IDENTIFIER})\b")),
    ("interface", re.compile(rf"^(?:(?:export|declare|default)\s+)*interface\s+({_IDENTIFIER})\b")),
    ("type", re.compile(rf"^(?:(?:export|declare|default)\s+)*type\s+({_IDENTIFIER})\s*=")),
    ("enum", re.compile(rf"^(?:(?:export|declare|const|default)\s+)*enum\s+({_IDENTIFIER})\b")),
    ("function_variable", re.compile(
        rf"^(?:(?:export|declare)\s+)*(?:const|let|var)\s+({_IDENTIFIER})\s*=\s*(?:async\s*)?(?:function\b|\([^\n]*\)\s*=>|{_IDENTIFIER}\s*=>)"
    )),
)
_GO_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"
_GO_PATTERNS = (
    ("method", re.compile(rf"^func\s+\([^)]{{1,256}}\)\s*({_GO_IDENTIFIER})\s*\(")),
    ("function", re.compile(rf"^func\s+({_GO_IDENTIFIER})\s*\(")),
    ("class", re.compile(rf"^type\s+({_GO_IDENTIFIER})(?:\[[^\]\n]{{1,256}}\])?\s+struct\b")),
    ("interface", re.compile(rf"^type\s+({_GO_IDENTIFIER})(?:\[[^\]\n]{{1,256}}\])?\s+interface\b")),
    ("type", re.compile(rf"^type\s+({_GO_IDENTIFIER})(?:\[[^\]\n]{{1,256}}\])?\s+[^\s{{=]+")),
)
_RUST_MODIFIERS = r"(?:(?:pub(?:\([^)]*\))?|async|unsafe|const|auto)\s+)*"
_RUST_PATTERNS = (
    ("interface", re.compile(rf"^{_RUST_MODIFIERS}trait\s+({_IDENTIFIER})\b")),
    ("class", re.compile(rf"^{_RUST_MODIFIERS}(?:struct|union)\s+({_IDENTIFIER})\b")),
    ("enum", re.compile(rf"^{_RUST_MODIFIERS}enum\s+({_IDENTIFIER})\b")),
    ("type", re.compile(rf"^{_RUST_MODIFIERS}type\s+({_IDENTIFIER})\b")),
    ("function", re.compile(rf"^{_RUST_MODIFIERS}fn\s+({_IDENTIFIER})\b")),
)
_JAVA_CSHARP_MODIFIERS = (
    r"(?:(?:public|protected|private|internal|static|final|abstract|sealed|partial|"
    r"async|virtual|override|synchronized|default|extern|unsafe|readonly|new)\s+)*"
)
_JAVA_CSHARP_PATTERNS = (
    ("interface", re.compile(rf"^{_JAVA_CSHARP_MODIFIERS}interface\s+({_IDENTIFIER})\b")),
    ("enum", re.compile(rf"^{_JAVA_CSHARP_MODIFIERS}enum\s+({_IDENTIFIER})\b")),
    ("class", re.compile(rf"^{_JAVA_CSHARP_MODIFIERS}(?:class|record|struct)\s+({_IDENTIFIER})\b")),
    (
        "method",
        re.compile(
            rf"^(?!return\b|throw\b|new\b|if\b|for\b|while\b|switch\b|catch\b)"
            rf"{_JAVA_CSHARP_MODIFIERS}(?:[A-Za-z_$][\w$.]*(?:<[^>\n]{{1,256}}>)?(?:\[\])?\s+)+"
            rf"({_IDENTIFIER})\s*\("
        ),
    ),
)
_DECLARATION_PATTERNS = {
    "go": _GO_PATTERNS,
    "rust": _RUST_PATTERNS,
    "java": _JAVA_CSHARP_PATTERNS,
    "csharp": _JAVA_CSHARP_PATTERNS,
}


class CodeIndexRequest(BaseModel):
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


def _python_symbols(source: str) -> list[tuple[str, str, int]]:
    tree = ast.parse(source)
    symbols: list[tuple[str, str, int]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append((node.name, "function", node.lineno))
        elif isinstance(node, ast.ClassDef):
            symbols.append((node.name, "class", node.lineno))
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append((member.name, "method", member.lineno))
    return symbols


def _javascript_symbols(source: str) -> list[tuple[str, str, int]]:
    symbols: list[tuple[str, str, int]] = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        candidate = line.strip()
        if len(candidate) > 8_192:
            continue
        for kind, pattern in _JS_PATTERNS:
            match = pattern.match(candidate)
            if match:
                name = match.group(1)
                if len(name) <= 160:
                    symbols.append((name, kind, line_number))
                break
    return symbols


def _declaration_symbols(
    source: str,
    patterns: tuple[tuple[str, re.Pattern[str]], ...],
) -> list[tuple[str, str, int]]:
    symbols: list[tuple[str, str, int]] = []
    for line_number, line in enumerate(source.splitlines(), start=1):
        candidate = line.strip()
        if not candidate or len(candidate) > 8_192:
            continue
        for kind, pattern in patterns:
            match = pattern.match(candidate)
            if match:
                name = match.group(1)
                if len(name) <= 160:
                    symbols.append((name, kind, line_number))
                break
    return symbols


def _symbols(source: str, language: str) -> list[tuple[str, str, int]]:
    if language == "python":
        return _python_symbols(source)
    if language in {"javascript", "typescript"}:
        return _javascript_symbols(source)
    return _declaration_symbols(source, _DECLARATION_PATTERNS[language])


def _scan_code(root: Path, roots: list[str]) -> tuple[list[dict[str, Any]], int, bool]:
    files: list[dict[str, Any]] = []
    skipped = 0
    total_bytes = 0
    total_symbols = 0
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
            try:
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
            except OSError:
                skipped += 1
                continue
            if stat.S_ISDIR(info.st_mode):
                if entry.name.startswith(".") or entry.name.casefold() in IGNORED_DIRECTORIES or _is_reparse_point(path):
                    skipped += 1
                    continue
                child_directories.append(path)
                continue
            if not stat.S_ISREG(info.st_mode) or _is_reparse_point(path):
                skipped += 1
                continue
            language = CODE_LANGUAGES.get(path.suffix.casefold())
            if language is None:
                continue
            relative_parts = path.relative_to(root).parts
            if any(part.startswith(".") or _SENSITIVE_COMPONENT.search(part.casefold()) for part in relative_parts):
                skipped += 1
                continue
            if info.st_size > MAX_CODE_FILE_BYTES or total_bytes + info.st_size > MAX_TOTAL_BYTES:
                skipped += 1
                continue
            try:
                safe_file = resolve_within(path, roots)
                with safe_file.open("rb") as file_handle:
                    source_bytes = file_handle.read(MAX_CODE_FILE_BYTES + 1)
                if len(source_bytes) > MAX_CODE_FILE_BYTES or total_bytes + len(source_bytes) > MAX_TOTAL_BYTES or b"\x00" in source_bytes:
                    skipped += 1
                    continue
                source = source_bytes.decode("utf-8")
                extracted = _symbols(source, language)
            except (OSError, UnicodeDecodeError, SyntaxError, AppError, RecursionError):
                skipped += 1
                continue

            extracted.sort(key=lambda item: (item[2], item[0].casefold(), item[1]))
            if total_symbols + len(extracted) > MAX_SYMBOLS_PER_SCAN:
                allowed = max(0, MAX_SYMBOLS_PER_SCAN - total_symbols)
                extracted = extracted[:allowed]
                truncated = True
            relative_path = path.relative_to(root).as_posix()
            total_bytes += len(source_bytes)
            total_symbols += len(extracted)
            files.append({
                "relative_path": relative_path,
                "language": language,
                "sha256": hashlib.sha256(source_bytes).hexdigest(),
                "byte_count": len(source_bytes),
                "modified_at": _modified_at(safe_file),
                "symbols": extracted,
            })
            if len(files) >= MAX_CODE_FILES_PER_SCAN or truncated:
                truncated = bool(truncated or child_directories or entry_index < len(entries) - 1 or pending)
                break

        if truncated:
            break
        pending.extend(reversed(child_directories))

    return files, skipped, truncated


def _project_or_404(db: DatabaseDep, project_id: str):
    project = db.fetch_one("SELECT id,status,local_path FROM projects WHERE id=?", (project_id,))
    if project is None:
        raise NotFoundError("Project not found", code="PROJECT_NOT_FOUND")
    return project


def _resolve_code_path(candidate: str, roots: list[str]) -> Path:
    try:
        return resolve_within(candidate, roots)
    except PathViolationError as exc:
        # The shared validator includes absolute paths in its diagnostic details;
        # this API keeps local workspace roots private in client responses.
        raise AppError(
            "Path is outside the configured workspace roots.",
            status_code=400,
            code="PATH_NOT_ALLOWED",
        ) from exc


def _scoped_root(project, requested_path: str, roots: list[str]) -> Path:
    root = _resolve_code_path(requested_path, roots)
    if project["local_path"]:
        project_root = _resolve_code_path(str(project["local_path"]), roots)
        if root != project_root and project_root not in root.parents:
            raise AppError(
                "The selected code root must be inside this project's configured workspace.",
                status_code=400,
                code="PROJECT_WORKSPACE_MISMATCH",
            )
    if not root.is_dir() or _is_reparse_point(root) or root.name.startswith(".") or root.name.casefold() in IGNORED_DIRECTORIES:
        raise AppError("The selected code root must be a regular directory.", status_code=422, code="CODE_ROOT_INVALID")
    return root


@router.post("/index", status_code=status.HTTP_200_OK)
def index_project_code(
    project_id: str,
    payload: CodeIndexRequest,
    auth: AuthDep,
    db: DatabaseDep,
    audit: AuditDep,
    events: EventsDep,
    roots: WorkspaceRootsDep,
) -> dict[str, Any]:
    project = _project_or_404(db, project_id)
    if project["status"] != "ACTIVE":
        raise ConflictError("Cannot index code for an archived project", code="PROJECT_ARCHIVED")
    root = _scoped_root(project, payload.workspace_path, roots)
    files, skipped_count, truncated = _scan_code(root, roots)
    now = utc_now_iso()
    indexed_count = unchanged_count = symbol_count = 0
    with db.transaction() as conn:
        project_count = int(conn.execute("SELECT COUNT(*) FROM project_code_files WHERE project_id=?", (project_id,)).fetchone()[0])
        existing = {
            str(row["relative_path"]): row
            for row in conn.execute(
                "SELECT id,relative_path,sha256 FROM project_code_files WHERE project_id=? AND workspace_path=?",
                (project_id, str(root)),
            )
        }
        new_paths = sum(1 for item in files if item["relative_path"] not in existing)
        if project_count + new_paths > MAX_CODE_FILES_PER_PROJECT:
            raise AppError("The project code index is full; no files were indexed.", status_code=409, code="CODE_INDEX_LIMIT")
        if not truncated and not skipped_count:
            conn.execute("UPDATE project_code_files SET is_current=0 WHERE project_id=? AND workspace_path=?", (project_id, str(root)))

        for item in files:
            old = existing.get(item["relative_path"])
            if old is not None and old["sha256"] == item["sha256"]:
                conn.execute("UPDATE project_code_files SET is_current=1 WHERE id=?", (old["id"],))
                unchanged_count += 1
                symbol_count += len(item["symbols"])
                continue
            file_id = str(old["id"]) if old is not None else new_id("code")
            if old is None:
                conn.execute(
                    "INSERT INTO project_code_files(id,project_id,workspace_path,relative_path,language,sha256,byte_count,modified_at,indexed_at,is_current) "
                    "VALUES(?,?,?,?,?,?,?,?,?,1)",
                    (file_id, project_id, str(root), item["relative_path"], item["language"], item["sha256"], item["byte_count"], item["modified_at"], now),
                )
            else:
                conn.execute(
                    "UPDATE project_code_files SET language=?,sha256=?,byte_count=?,modified_at=?,indexed_at=?,is_current=1 WHERE id=?",
                    (item["language"], item["sha256"], item["byte_count"], item["modified_at"], now, file_id),
                )
                conn.execute("DELETE FROM project_code_symbols WHERE code_file_id=?", (file_id,))
            conn.executemany(
                "INSERT INTO project_code_symbols(id,code_file_id,ordinal,name,kind,line) VALUES(?,?,?,?,?,?)",
                [(new_id("sym"), file_id, ordinal, name, kind, line) for ordinal, (name, kind, line) in enumerate(item["symbols"])],
            )
            indexed_count += 1
            symbol_count += len(item["symbols"])

    result = {
        "project_id": project_id,
        "indexed_count": indexed_count,
        "unchanged_count": unchanged_count,
        "symbol_count": symbol_count,
        "skipped_count": skipped_count,
        "truncated": truncated,
    }
    audit.record(AuditEntry(
        actor=auth.user.id, action="project.code.index", entity_type="project", entity_id=project_id,
        detail={key: value for key, value in result.items() if key != "project_id"},
    ))
    events.emit(channel="system", event_type="project.code_indexed", payload=result)
    return result


@router.get("")
def list_project_code(
    project_id: str,
    auth: AuthDep,
    db: DatabaseDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _project_or_404(db, project_id)
    total = db.fetch_one("SELECT COUNT(*) AS n FROM project_code_files WHERE project_id=? AND is_current=1", (project_id,))
    rows = db.fetch_all(
        "SELECT f.id,f.relative_path,f.language,f.sha256,f.byte_count,f.modified_at,f.indexed_at, "
        "(SELECT COUNT(*) FROM project_code_symbols s WHERE s.code_file_id=f.id) AS symbol_count "
        "FROM project_code_files f WHERE f.project_id=? AND f.is_current=1 ORDER BY f.relative_path LIMIT ? OFFSET ?",
        (project_id, limit, offset),
    )
    return {"project_id": project_id, "items": [dict(row) for row in rows], "total": int(total["n"] if total else 0), "limit": limit, "offset": offset}


@router.get("/search")
def search_project_code(
    project_id: str,
    auth: AuthDep,
    db: DatabaseDep,
    query: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=20, ge=1, le=50),
) -> dict[str, Any]:
    _project_or_404(db, project_id)
    needle = query.strip()
    if not needle:
        raise AppError("Search text cannot be blank.", status_code=422, code="CODE_QUERY_EMPTY")
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    rows = db.fetch_all(
        "SELECT s.id,s.name,s.kind,s.line,f.id AS file_id,f.relative_path,f.language,f.indexed_at "
        "FROM project_code_symbols s JOIN project_code_files f ON f.id=s.code_file_id "
        "WHERE f.project_id=? AND f.is_current=1 AND (s.name LIKE ? ESCAPE '\\' OR f.relative_path LIKE ? ESCAPE '\\') "
        "ORDER BY f.indexed_at DESC,f.relative_path,s.line LIMIT ?",
        (project_id, pattern, pattern, limit),
    )
    return {"project_id": project_id, "query": needle, "items": [dict(row) for row in rows], "count": len(rows)}


@router.get("/{file_id}")
def get_project_code_file(project_id: str, file_id: str, auth: AuthDep, db: DatabaseDep) -> dict[str, Any]:
    _project_or_404(db, project_id)
    row = db.fetch_one(
        "SELECT id,relative_path,language,sha256,byte_count,modified_at,indexed_at,is_current "
        "FROM project_code_files WHERE id=? AND project_id=?",
        (file_id, project_id),
    )
    if row is None:
        raise NotFoundError("Indexed source file not found", code="CODE_FILE_NOT_FOUND")
    symbols = db.fetch_all(
        "SELECT id,name,kind,line FROM project_code_symbols WHERE code_file_id=? ORDER BY ordinal",
        (file_id,),
    )
    return {**dict(row), "symbols": [dict(item) for item in symbols]}
