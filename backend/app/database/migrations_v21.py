"""Migration 21: allow persisted task-failure notifications."""

V21_STATEMENTS: list[str] = [
    """
    CREATE TABLE notifications__new (
        id              TEXT PRIMARY KEY,
        event_seq       INTEGER NOT NULL UNIQUE REFERENCES events(seq) ON DELETE CASCADE,
        category        TEXT NOT NULL CHECK (category IN ('approval','execution','quality','release','reminder','task')),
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
