"""Migration 36: idempotency records for project-memory JSON imports."""

from __future__ import annotations

V36_STATEMENTS: list[str] = [
    """
    CREATE TABLE project_memory_imports (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        sha256          TEXT NOT NULL CHECK(length(sha256) = 64),
        entry_count     INTEGER NOT NULL CHECK(entry_count >= 0),
        history_count   INTEGER NOT NULL CHECK(history_count >= 0),
        id_map          TEXT NOT NULL,
        imported_by     TEXT NOT NULL,
        imported_at     TEXT NOT NULL,
        UNIQUE(project_id, sha256)
    )
    """,
    "CREATE INDEX idx_project_memory_imports_project ON project_memory_imports(project_id, imported_at DESC)",
]
