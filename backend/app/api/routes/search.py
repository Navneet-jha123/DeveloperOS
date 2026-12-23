"""Authenticated, bounded search across local Developer OS records."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.dependencies import AuthDep, DatabaseDep

router = APIRouter(prefix="/search", tags=["search"])


@router.get("")
def search_records(
    auth: AuthDep,
    db: DatabaseDep,
    q: str = Query(min_length=2, max_length=120),
    limit: int = Query(default=8, ge=1, le=20),
) -> dict:
    """Search display fields only; never return prompts, outputs or credentials."""
    needle = q.strip()
    if len(needle) < 2:
        return {"query": needle, "items": []}
    escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    domains = (
        ("project", "SELECT id,name AS title,description AS detail,updated_at FROM projects WHERE status='ACTIVE' AND (name LIKE ? ESCAPE '\\' OR key LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern, pattern)),
        ("task", "SELECT id,title,description AS detail,updated_at FROM tasks WHERE status NOT IN ('COMPLETED','CANCELLED') AND (title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern)),
        ("plan", "SELECT id,title,objective AS detail,updated_at FROM project_plans WHERE status NOT IN ('COMPLETED','ARCHIVED') AND (title LIKE ? ESCAPE '\\' OR objective LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern)),
        ("memory", "SELECT id,title,content AS detail,updated_at FROM project_memory WHERE archived_at IS NULL AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern)),
        # Keep global search lightweight: file body matches are handled by the
        # project-scoped document search endpoint, while this index surfaces
        # active-project document titles and relative paths only.
        ("document", "SELECT d.id,d.title,d.relative_path AS detail,d.indexed_at AS updated_at FROM project_documents d JOIN projects p ON p.id=d.project_id WHERE p.status='ACTIVE' AND (d.title LIKE ? ESCAPE '\\' OR d.relative_path LIKE ? ESCAPE '\\') ORDER BY d.indexed_at DESC", (pattern, pattern)),
        ("learning", "SELECT id,title,objective AS detail,updated_at FROM learning_plans WHERE status NOT IN ('COMPLETED','ARCHIVED') AND (title LIKE ? ESCAPE '\\' OR objective LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern)),
        ("learning", "SELECT id,title,notes AS detail,updated_at FROM learning_revisions WHERE status='SCHEDULED' AND (title LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\') ORDER BY due_at ASC", (pattern, pattern)),
        ("learning", "SELECT a.id,s.name AS title,a.summary AS detail,a.assessed_at AS updated_at FROM learning_assessments a JOIN learning_skills s ON s.id=a.skill_id WHERE (s.project_id IS NULL OR s.project_id IN (SELECT id FROM projects WHERE status='ACTIVE')) AND (s.name LIKE ? ESCAPE '\\' OR a.summary LIKE ? ESCAPE '\\') ORDER BY a.assessed_at DESC", (pattern, pattern)),
        ("opportunity", "SELECT id,title,organization AS detail,updated_at FROM opportunities WHERE status NOT IN ('CLOSED','INELIGIBLE') AND (title LIKE ? ESCAPE '\\' OR organization LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\') ORDER BY updated_at DESC", (pattern, pattern, pattern)),
        ("execution", "SELECT e.id,t.title,e.status AS detail,e.updated_at FROM executions e JOIN tasks t ON t.id=e.task_id WHERE t.title LIKE ? ESCAPE '\\' ORDER BY e.updated_at DESC", (pattern,)),
    )
    items: list[dict[str, str]] = []
    for kind, statement, params in domains:
        rows = db.fetch_all(statement + " LIMIT ?", (*params, limit))
        for row in rows:
            items.append({"kind": kind, "id": str(row["id"]), "title": str(row["title"])[:200], "detail": str(row["detail"] or "")[:240], "updated_at": str(row["updated_at"])})
    items.sort(key=lambda item: item["updated_at"], reverse=True)
    return {"query": needle, "items": items[: limit * 3]}
