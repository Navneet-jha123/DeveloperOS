"""Migration 7: local build and release artifact history."""

from __future__ import annotations

V7_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS releases (
        id                  TEXT PRIMARY KEY,
        version             TEXT NOT NULL UNIQUE,
        status              TEXT NOT NULL CHECK (status IN ('RUNNING','BUILT','FAILED','TIMED_OUT','UNAVAILABLE')),
        artifact_filename   TEXT,
        artifact_bytes      INTEGER NOT NULL DEFAULT 0,
        sha256              TEXT,
        output_text         TEXT NOT NULL DEFAULT '',
        rollback_to_id      TEXT REFERENCES releases(id) ON DELETE SET NULL,
        started_at          TEXT NOT NULL,
        finished_at         TEXT,
        actor               TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_releases_started ON releases(started_at DESC)",
]
