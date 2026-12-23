"""Migration 31: latest local snapshots of OpenCode-reported session usage."""

from __future__ import annotations

V31_STATEMENTS: list[str] = [
    """
    CREATE TABLE opencode_usage_snapshots (
        session_id          TEXT PRIMARY KEY,
        model_provider      TEXT,
        model_id            TEXT,
        input_tokens        INTEGER CHECK (input_tokens IS NULL OR input_tokens >= 0),
        output_tokens       INTEGER CHECK (output_tokens IS NULL OR output_tokens >= 0),
        reasoning_tokens    INTEGER CHECK (reasoning_tokens IS NULL OR reasoning_tokens >= 0),
        cache_read_tokens   INTEGER CHECK (cache_read_tokens IS NULL OR cache_read_tokens >= 0),
        cache_write_tokens  INTEGER CHECK (cache_write_tokens IS NULL OR cache_write_tokens >= 0),
        reported_cost_usd   REAL CHECK (reported_cost_usd IS NULL OR reported_cost_usd >= 0),
        usage_available     INTEGER NOT NULL CHECK (usage_available IN (0,1)),
        observed_at         TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_opencode_usage_observed ON opencode_usage_snapshots(observed_at DESC)",
]
