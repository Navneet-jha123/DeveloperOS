"""Migration 29: bounded project-scoped source-file and symbol metadata."""

from __future__ import annotations

V29_STATEMENTS: list[str] = [
    """
    CREATE TABLE project_code_files (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        workspace_path  TEXT NOT NULL,
        relative_path   TEXT NOT NULL,
        language        TEXT NOT NULL CHECK (language IN ('python','javascript','typescript')),
        sha256          TEXT NOT NULL,
        byte_count      INTEGER NOT NULL CHECK (byte_count BETWEEN 0 AND 524288),
        modified_at     TEXT,
        indexed_at      TEXT NOT NULL,
        is_current      INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0,1)),
        UNIQUE(project_id,workspace_path,relative_path)
    )
    """,
    "CREATE INDEX idx_project_code_files_project ON project_code_files(project_id,is_current,indexed_at DESC)",
    """
    CREATE TABLE project_code_symbols (
        id              TEXT PRIMARY KEY,
        code_file_id    TEXT NOT NULL REFERENCES project_code_files(id) ON DELETE CASCADE,
        ordinal         INTEGER NOT NULL CHECK (ordinal >= 0),
        name            TEXT NOT NULL,
        kind            TEXT NOT NULL CHECK (kind IN ('class','function','method','interface','type','enum','function_variable')),
        line            INTEGER NOT NULL CHECK (line > 0),
        UNIQUE(code_file_id,ordinal)
    )
    """,
    "CREATE INDEX idx_project_code_symbols_name ON project_code_symbols(name,code_file_id)",
]
