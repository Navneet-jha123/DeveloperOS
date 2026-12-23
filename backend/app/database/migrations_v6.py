"""Migration 6: bounded quality-check history."""

from __future__ import annotations

V6_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS quality_runs (
        id              TEXT PRIMARY KEY,
        profile         TEXT NOT NULL CHECK (profile IN ('backend_tests','frontend_lint','frontend_build')),
        status          TEXT NOT NULL CHECK (status IN ('RUNNING','PASSED','FAILED','TIMED_OUT','UNAVAILABLE')),
        command_label   TEXT NOT NULL,
        exit_code       INTEGER,
        duration_ms     INTEGER NOT NULL DEFAULT 0,
        output_text     TEXT NOT NULL DEFAULT '',
        started_at      TEXT NOT NULL,
        finished_at     TEXT,
        actor           TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_quality_runs_started ON quality_runs(started_at DESC)",
]
