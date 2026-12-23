"""Migration 14: reminder scheduling and reminder inbox category."""

V14_STATEMENTS: list[str] = [
    """
    CREATE TABLE notifications__new (
        id              TEXT PRIMARY KEY,
        event_seq       INTEGER NOT NULL UNIQUE REFERENCES events(seq) ON DELETE CASCADE,
        category        TEXT NOT NULL CHECK (category IN ('approval','execution','quality','release','reminder')),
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
    """
    CREATE TABLE reminders (
        id                  TEXT PRIMARY KEY,
        project_id          TEXT REFERENCES projects(id) ON DELETE SET NULL,
        task_id             TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        created_by          TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        title               TEXT NOT NULL,
        body                TEXT NOT NULL DEFAULT '',
        due_at              TEXT NOT NULL,
        status              TEXT NOT NULL DEFAULT 'SCHEDULED'
                            CHECK (status IN ('SCHEDULED','DELIVERED','CANCELLED')),
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        delivered_at        TEXT,
        cancelled_at        TEXT,
        delivery_event_seq  INTEGER UNIQUE REFERENCES events(seq) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX idx_reminders_due ON reminders(status, due_at, id)",
    "CREATE INDEX idx_reminders_project ON reminders(project_id, due_at DESC)",
]
