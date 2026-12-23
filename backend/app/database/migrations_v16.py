"""Migration 16: persist acknowledgements in the local recovery feed."""

from __future__ import annotations

V16_STATEMENTS: list[str] = [
    """
    CREATE TABLE system_error_acknowledgements (
        source_kind       TEXT NOT NULL CHECK (source_kind IN ('task','execution','quality','release','agent_workflow_attempt')),
        source_id         TEXT NOT NULL,
        acknowledged_by   TEXT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        acknowledged_at   TEXT NOT NULL,
        PRIMARY KEY(source_kind, source_id)
    )
    """,
    "CREATE INDEX idx_system_error_acknowledged_at ON system_error_acknowledgements(acknowledged_at DESC)",
]
