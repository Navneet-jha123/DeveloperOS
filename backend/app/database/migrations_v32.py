"""Migration 32: user-owned task-to-model preference and fallback profiles."""

from __future__ import annotations

V32_STATEMENTS: list[str] = [
    "ALTER TABLE executions ADD COLUMN model_task_type TEXT",
    """
    CREATE TABLE model_task_policies (
        task_type               TEXT PRIMARY KEY CHECK (length(task_type) BETWEEN 2 AND 32),
        preferred_provider_id   TEXT NOT NULL CHECK (length(preferred_provider_id) BETWEEN 1 AND 120),
        preferred_model_id      TEXT NOT NULL CHECK (length(preferred_model_id) BETWEEN 1 AND 200),
        fallback_provider_id    TEXT CHECK (fallback_provider_id IS NULL OR length(fallback_provider_id) BETWEEN 1 AND 120),
        fallback_model_id       TEXT CHECK (fallback_model_id IS NULL OR length(fallback_model_id) BETWEEN 1 AND 200),
        updated_by              TEXT NOT NULL,
        updated_at              TEXT NOT NULL,
        CHECK (
            (fallback_provider_id IS NULL AND fallback_model_id IS NULL)
            OR (fallback_provider_id IS NOT NULL AND fallback_model_id IS NOT NULL)
        )
    )
    """,
    "CREATE INDEX idx_model_task_policies_updated ON model_task_policies(updated_at DESC)",
]
