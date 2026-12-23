"""Migration 13: persistent, event-backed notification inbox."""

V13_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS notifications (
        id              TEXT PRIMARY KEY,
        event_seq       INTEGER NOT NULL UNIQUE REFERENCES events(seq) ON DELETE CASCADE,
        category        TEXT NOT NULL CHECK (category IN ('approval','execution','quality','release')),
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
    "CREATE INDEX IF NOT EXISTS idx_notifications_inbox ON notifications(dismissed_at, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_unread ON notifications(read_at, dismissed_at, created_at DESC)",
]
