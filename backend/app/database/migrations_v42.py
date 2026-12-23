"""Migration 42: persist user-entered creator performance snapshots."""

from __future__ import annotations

V42_STATEMENTS: list[str] = [
    """
    CREATE TABLE creator_metric_snapshots (
        id              TEXT PRIMARY KEY,
        account_id      TEXT NOT NULL REFERENCES creator_accounts(id) ON DELETE CASCADE,
        content_id      TEXT REFERENCES creator_content(id) ON DELETE SET NULL,
        observed_at     TEXT NOT NULL,
        followers       INTEGER CHECK(followers IS NULL OR followers >= 0),
        impressions     INTEGER CHECK(impressions IS NULL OR impressions >= 0),
        views           INTEGER CHECK(views IS NULL OR views >= 0),
        likes           INTEGER CHECK(likes IS NULL OR likes >= 0),
        comments        INTEGER CHECK(comments IS NULL OR comments >= 0),
        shares          INTEGER CHECK(shares IS NULL OR shares >= 0),
        clicks          INTEGER CHECK(clicks IS NULL OR clicks >= 0),
        notes           TEXT NOT NULL DEFAULT '',
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        CHECK (
            followers IS NOT NULL OR impressions IS NOT NULL OR views IS NOT NULL OR
            likes IS NOT NULL OR comments IS NOT NULL OR shares IS NOT NULL OR clicks IS NOT NULL
        )
    )
    """,
    "CREATE INDEX idx_creator_metrics_account_observed ON creator_metric_snapshots(account_id,observed_at DESC,id DESC)",
    "CREATE INDEX idx_creator_metrics_content_observed ON creator_metric_snapshots(content_id,observed_at DESC,id DESC)",
]
