"""Migration 25: append-only project-memory revision history."""

from __future__ import annotations

V25_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS project_memory_revisions (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id       TEXT NOT NULL REFERENCES project_memory(id) ON DELETE RESTRICT,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        revision        INTEGER NOT NULL CHECK (revision >= 1),
        change_type     TEXT NOT NULL CHECK (change_type IN ('BASELINE','CREATED','UPDATED','ARCHIVED')),
        kind            TEXT NOT NULL CHECK (kind IN ('NOTE','DECISION','ARCHITECTURE','REFERENCE')),
        title           TEXT NOT NULL,
        content         TEXT NOT NULL,
        tags            TEXT NOT NULL DEFAULT '[]',
        source_uri      TEXT,
        archived_at     TEXT,
        actor           TEXT NOT NULL,
        recorded_at     TEXT NOT NULL,
        UNIQUE(memory_id, revision)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_project_memory_revisions_project ON project_memory_revisions(project_id,memory_id,revision)",
    """
    INSERT INTO project_memory_revisions(
        memory_id,project_id,revision,change_type,kind,title,content,tags,source_uri,archived_at,actor,recorded_at
    )
    SELECT id,project_id,1,'BASELINE',kind,title,content,tags,source_uri,archived_at,created_by,updated_at
    FROM project_memory
    """,
    """
    CREATE TRIGGER IF NOT EXISTS project_memory_revisions_no_update
    BEFORE UPDATE ON project_memory_revisions
    BEGIN
        SELECT RAISE(ABORT,'project memory revisions are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS project_memory_revisions_no_delete
    BEFORE DELETE ON project_memory_revisions
    BEGIN
        SELECT RAISE(ABORT,'project memory revisions are append-only');
    END
    """,
]
