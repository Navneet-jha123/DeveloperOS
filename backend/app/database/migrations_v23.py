"""Migration 23: bounded, project-scoped local documentation snapshots."""

from __future__ import annotations

V23_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS project_documents (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        workspace_path  TEXT NOT NULL,
        relative_path   TEXT NOT NULL,
        title           TEXT NOT NULL,
        content         TEXT NOT NULL,
        sha256          TEXT NOT NULL,
        byte_count      INTEGER NOT NULL CHECK (byte_count BETWEEN 0 AND 262144),
        modified_at     TEXT,
        indexed_at      TEXT NOT NULL,
        UNIQUE(project_id, workspace_path, relative_path)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_project_documents_project ON project_documents(project_id, indexed_at DESC)",
]
