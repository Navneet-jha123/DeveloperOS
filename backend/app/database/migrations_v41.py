"""Migration 41: expand the bounded local code-index language set."""

from __future__ import annotations

V41_STATEMENTS: list[str] = [
    """
    CREATE TABLE project_code_files_v41 (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        workspace_path  TEXT NOT NULL,
        relative_path   TEXT NOT NULL,
        language        TEXT NOT NULL CHECK (language IN (
            'python','javascript','typescript','go','rust','java','csharp'
        )),
        sha256          TEXT NOT NULL,
        byte_count      INTEGER NOT NULL CHECK (byte_count BETWEEN 0 AND 524288),
        modified_at     TEXT,
        indexed_at      TEXT NOT NULL,
        is_current      INTEGER NOT NULL DEFAULT 1 CHECK (is_current IN (0,1)),
        UNIQUE(project_id,workspace_path,relative_path)
    )
    """,
    """
    INSERT INTO project_code_files_v41
        (id,project_id,workspace_path,relative_path,language,sha256,byte_count,modified_at,indexed_at,is_current)
    SELECT id,project_id,workspace_path,relative_path,language,sha256,byte_count,modified_at,indexed_at,is_current
    FROM project_code_files
    """,
    """
    CREATE TABLE project_code_symbols_v41 (
        id              TEXT PRIMARY KEY,
        code_file_id    TEXT NOT NULL REFERENCES project_code_files_v41(id) ON DELETE CASCADE,
        ordinal         INTEGER NOT NULL CHECK (ordinal >= 0),
        name            TEXT NOT NULL,
        kind            TEXT NOT NULL CHECK (kind IN ('class','function','method','interface','type','enum','function_variable')),
        line            INTEGER NOT NULL CHECK (line > 0),
        UNIQUE(code_file_id,ordinal)
    )
    """,
    """
    INSERT INTO project_code_symbols_v41
        (id,code_file_id,ordinal,name,kind,line)
    SELECT id,code_file_id,ordinal,name,kind,line
    FROM project_code_symbols
    """,
    "DROP TABLE project_code_symbols",
    "DROP TABLE project_code_files",
    "ALTER TABLE project_code_files_v41 RENAME TO project_code_files",
    "ALTER TABLE project_code_symbols_v41 RENAME TO project_code_symbols",
    "CREATE INDEX idx_project_code_files_project ON project_code_files(project_id,is_current,indexed_at DESC)",
    "CREATE INDEX idx_project_code_symbols_name ON project_code_symbols(name,code_file_id)",
]
