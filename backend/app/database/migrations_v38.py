"""Migration 38: local resource thresholds and system inbox alerts."""

from __future__ import annotations

V38_STATEMENTS: list[str] = [
    """
    CREATE TABLE system_resource_thresholds (
        metric              TEXT PRIMARY KEY CHECK (metric IN ('memory_used_percent','disk_used_percent')),
        threshold_percent   REAL NOT NULL CHECK (threshold_percent >= 5 AND threshold_percent <= 100),
        recovery_percent    REAL NOT NULL CHECK (recovery_percent >= 0 AND recovery_percent < threshold_percent),
        breached            INTEGER NOT NULL DEFAULT 0 CHECK (breached IN (0,1)),
        observed_percent    REAL CHECK (observed_percent IS NULL OR (observed_percent >= 0 AND observed_percent <= 100)),
        configured_at       TEXT NOT NULL,
        configured_by       TEXT NOT NULL,
        last_transition_at  TEXT
    )
    """,
    """
    CREATE TABLE notifications__new (
        id              TEXT PRIMARY KEY,
        event_seq       INTEGER NOT NULL UNIQUE REFERENCES events(seq) ON DELETE CASCADE,
        category        TEXT NOT NULL CHECK (category IN ('approval','execution','quality','release','reminder','task','system')),
        tone            TEXT NOT NULL CHECK (tone IN ('info','ok','warn','danger')),
        title           TEXT NOT NULL,
        body            TEXT NOT NULL,
        source_type     TEXT NOT NULL,
        source_id       TEXT,
        created_at      TEXT NOT NULL,
        read_at         TEXT,
        dismissed_at    TEXT
    )
    """,
    "INSERT INTO notifications__new SELECT * FROM notifications",
    "DROP TABLE notifications",
    "ALTER TABLE notifications__new RENAME TO notifications",
    "CREATE INDEX idx_notifications_inbox ON notifications(dismissed_at, created_at DESC)",
    "CREATE INDEX idx_notifications_unread ON notifications(read_at, dismissed_at, created_at DESC)",
]
