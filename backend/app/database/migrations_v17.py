"""Migration 17: bind recovery acknowledgements to a failure occurrence."""

from __future__ import annotations

V17_STATEMENTS: list[str] = [
    "ALTER TABLE system_error_acknowledgements ADD COLUMN failure_at TEXT NOT NULL DEFAULT ''",
    """
    UPDATE system_error_acknowledgements
    SET failure_at = CASE source_kind
        WHEN 'task' THEN COALESCE(
            (SELECT updated_at FROM tasks WHERE id=system_error_acknowledgements.source_id
             AND status IN ('FAILED','INTERRUPTED')
             AND updated_at <= system_error_acknowledgements.acknowledged_at), acknowledged_at)
        WHEN 'execution' THEN COALESCE(
            (SELECT updated_at FROM executions WHERE id=system_error_acknowledgements.source_id
             AND status IN ('FAILED','INTERRUPTED')
             AND updated_at <= system_error_acknowledgements.acknowledged_at), acknowledged_at)
        WHEN 'quality' THEN COALESCE(
            (SELECT started_at FROM quality_runs WHERE id=system_error_acknowledgements.source_id
             AND status IN ('FAILED','TIMED_OUT','UNAVAILABLE')
             AND started_at <= system_error_acknowledgements.acknowledged_at), acknowledged_at)
        WHEN 'release' THEN COALESCE(
            (SELECT started_at FROM releases WHERE id=system_error_acknowledgements.source_id
             AND status IN ('FAILED','TIMED_OUT','UNAVAILABLE')
             AND started_at <= system_error_acknowledgements.acknowledged_at), acknowledged_at)
        WHEN 'agent_workflow_attempt' THEN COALESCE(
            (SELECT updated_at FROM agent_workflow_attempts WHERE id=system_error_acknowledgements.source_id
             AND status IN ('FAILED','INTERRUPTED','REJECTED','EXPIRED')
             AND updated_at <= system_error_acknowledgements.acknowledged_at), acknowledged_at)
        ELSE acknowledged_at
    END
    WHERE failure_at=''
    """,
]
