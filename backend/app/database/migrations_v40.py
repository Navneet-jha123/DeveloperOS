"""Migration 40: configurable, workspace-scoped local Vite build targets."""

from __future__ import annotations

V40_STATEMENTS: list[str] = [
    """
    CREATE TABLE release_build_targets (
        id              TEXT PRIMARY KEY,
        name            TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK(length(name) BETWEEN 1 AND 80),
        workspace_path  TEXT NOT NULL,
        build_system    TEXT NOT NULL DEFAULT 'vite' CHECK(build_system = 'vite'),
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_release_build_targets_updated ON release_build_targets(updated_at DESC)",
    "ALTER TABLE releases ADD COLUMN build_target_id TEXT REFERENCES release_build_targets(id) ON DELETE SET NULL",
    "ALTER TABLE releases ADD COLUMN build_target_name TEXT NOT NULL DEFAULT 'Developer OS Frontend'",
]
