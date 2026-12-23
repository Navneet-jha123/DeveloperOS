"""Migration 26: local calendar events for command-centre planning."""

from __future__ import annotations

V26_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS calendar_events (
        id              TEXT PRIMARY KEY,
        project_id      TEXT REFERENCES projects(id) ON DELETE SET NULL,
        title           TEXT NOT NULL,
        description     TEXT NOT NULL DEFAULT '',
        starts_at       TEXT NOT NULL,
        ends_at         TEXT NOT NULL,
        timezone_name   TEXT NOT NULL DEFAULT 'UTC',
        status          TEXT NOT NULL DEFAULT 'SCHEDULED'
                        CHECK (status IN ('SCHEDULED','COMPLETED','CANCELLED')),
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        completed_at    TEXT,
        cancelled_at    TEXT,
        CHECK (starts_at < ends_at)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_calendar_events_time ON calendar_events(status,starts_at,ends_at)",
    "CREATE INDEX IF NOT EXISTS idx_calendar_events_project ON calendar_events(project_id,starts_at)",
]
