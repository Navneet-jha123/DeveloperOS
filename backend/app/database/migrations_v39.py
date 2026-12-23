"""Migration 39: bounded, explicit local snapshots of OpenCode messages."""

from __future__ import annotations

V39_STATEMENTS: list[str] = [
    """
    CREATE TABLE opencode_session_archives (
        session_id      TEXT PRIMARY KEY,
        title           TEXT NOT NULL DEFAULT '',
        messages_json   TEXT NOT NULL,
        message_count   INTEGER NOT NULL CHECK (message_count >= 0),
        payload_bytes   INTEGER NOT NULL CHECK (payload_bytes >= 0),
        captured_at     TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_opencode_session_archives_captured ON opencode_session_archives(captured_at DESC)",
]
