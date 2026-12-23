"""Migration 27: bounded history of explicitly sampled local resources."""

from __future__ import annotations

V27_STATEMENTS: list[str] = [
    """
    CREATE TABLE system_resource_samples (
        id                      INTEGER PRIMARY KEY AUTOINCREMENT,
        sampled_at              TEXT NOT NULL,
        actor                   TEXT NOT NULL,
        memory_total_bytes      INTEGER,
        memory_available_bytes  INTEGER,
        memory_used_percent     REAL,
        disk_total_bytes        INTEGER NOT NULL,
        disk_used_bytes         INTEGER NOT NULL,
        disk_free_bytes         INTEGER NOT NULL,
        disk_used_percent       REAL,
        runtime_bytes           INTEGER NOT NULL,
        database_bytes          INTEGER NOT NULL,
        database_wal_bytes      INTEGER NOT NULL,
        backup_bytes            INTEGER NOT NULL
    )
    """,
    "CREATE INDEX idx_system_resource_samples_time ON system_resource_samples(sampled_at DESC,id DESC)",
]
