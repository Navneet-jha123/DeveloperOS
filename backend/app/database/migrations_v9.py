"""Migration 9: creator account references and approval-linked content plans."""

from __future__ import annotations

V9_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS creator_accounts (
        id              TEXT PRIMARY KEY,
        platform        TEXT NOT NULL CHECK (platform IN ('YOUTUBE','INSTAGRAM','TIKTOK','LINKEDIN','GITHUB','OTHER')),
        display_name    TEXT NOT NULL,
        handle          TEXT NOT NULL DEFAULT '',
        profile_url     TEXT NOT NULL DEFAULT '',
        notes           TEXT NOT NULL DEFAULT '',
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_creator_accounts_platform ON creator_accounts(platform,updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS creator_content (
        id              TEXT PRIMARY KEY,
        account_id      TEXT NOT NULL REFERENCES creator_accounts(id) ON DELETE RESTRICT,
        title           TEXT NOT NULL,
        body            TEXT NOT NULL,
        scheduled_at    TEXT,
        status          TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','SCHEDULED','AWAITING_APPROVAL')),
        approval_id     TEXT REFERENCES approvals(id) ON DELETE SET NULL,
        created_by      TEXT NOT NULL,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        CHECK (status != 'AWAITING_APPROVAL' OR approval_id IS NOT NULL)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_creator_content_account ON creator_content(account_id,status,scheduled_at)",
]
