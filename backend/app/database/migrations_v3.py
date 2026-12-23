"""Database migration 3: security, execution and reliability tables.

Kept in its own module so the Phase 1 migration module stays untouched; the
registry in ``database/migrations.py`` imports and appends it.

Design notes
------------
* Secrets are stored only as SHA-256 hashes; a plaintext token never reaches
  the database.
* ``executions`` is the join between a Developer OS task and an OpenCode
  session, and owns the idempotency key.
* ``events`` is the replay log behind REST polling and the WebSocket fan-out. An
  autoincrement primary key gives a monotonic sequence that survives restarts.
"""

from __future__ import annotations

from app.core.utils import utc_now_iso

V3_STATEMENTS: list[str] = [
    # ---------------------------------------------------------------- users
    """
    CREATE TABLE IF NOT EXISTS users (
        id              TEXT PRIMARY KEY,
        username        TEXT NOT NULL UNIQUE,
        password_hash   TEXT NOT NULL,
        display_name    TEXT NOT NULL DEFAULT '',
        role            TEXT NOT NULL DEFAULT 'owner'
                        CHECK (role IN ('owner', 'operator', 'viewer')),
        is_active       INTEGER NOT NULL DEFAULT 1,
        failed_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until    TEXT,
        last_login_at   TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    # ------------------------------------------------------------- devices
    """
    CREATE TABLE IF NOT EXISTS devices (
        id              TEXT PRIMARY KEY,
        user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name            TEXT NOT NULL,
        platform        TEXT NOT NULL DEFAULT 'unknown'
                        CHECK (platform IN ('web', 'windows', 'android', 'unknown')),
        token_hash      TEXT NOT NULL UNIQUE,
        token_preview   TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE', 'REVOKED')),
        paired_at       TEXT NOT NULL,
        last_seen_at    TEXT,
        last_ip         TEXT,
        revoked_at      TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_devices_user ON devices(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_devices_token ON devices(token_hash)",
    # ------------------------------------------------------ session tokens
    """
    CREATE TABLE IF NOT EXISTS auth_sessions (
        id              TEXT PRIMARY KEY,
        user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        device_id       TEXT REFERENCES devices(id) ON DELETE CASCADE,
        token_hash      TEXT NOT NULL UNIQUE,
        status          TEXT NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE', 'REVOKED', 'EXPIRED')),
        issued_at       TEXT NOT NULL,
        expires_at      TEXT NOT NULL,
        last_used_at    TEXT,
        revoked_at      TEXT,
        user_agent      TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_auth_sessions_hash ON auth_sessions(token_hash)",
    "CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id)",
    # ------------------------------------------------------- pairing codes
    """
    CREATE TABLE IF NOT EXISTS pairing_codes (
        id              TEXT PRIMARY KEY,
        user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash       TEXT NOT NULL UNIQUE,
        status          TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'REDEEMED', 'EXPIRED', 'CANCELLED')),
        created_at      TEXT NOT NULL,
        expires_at      TEXT NOT NULL,
        redeemed_at     TEXT,
        redeemed_device TEXT REFERENCES devices(id) ON DELETE SET NULL,
        attempts        INTEGER NOT NULL DEFAULT 0
    )
    """,
    # ----------------------------------------------------------- approvals
    "ALTER TABLE approvals ADD COLUMN operation TEXT",
    "ALTER TABLE approvals ADD COLUMN parameters TEXT NOT NULL DEFAULT '{}'",
    "ALTER TABLE approvals ADD COLUMN fingerprint TEXT",
    "ALTER TABLE approvals ADD COLUMN device_id TEXT",
    "ALTER TABLE approvals ADD COLUMN requested_by_user TEXT",
    "ALTER TABLE approvals ADD COLUMN consumed_at TEXT",
    "ALTER TABLE approvals ADD COLUMN cancelled_at TEXT",
    "CREATE INDEX IF NOT EXISTS idx_approvals_fingerprint ON approvals(fingerprint)",
    # ---------------------------------------------------------- executions
    """
    CREATE TABLE IF NOT EXISTS executions (
        id                  TEXT PRIMARY KEY,
        task_id             TEXT NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
        project_id          TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        opencode_session_id TEXT,
        opencode_message_id TEXT,
        workspace_path      TEXT NOT NULL,
        agent               TEXT,
        model_id            TEXT,
        model_provider      TEXT,
        prompt_text         TEXT NOT NULL,
        prompt_sha256       TEXT NOT NULL,
        idempotency_key     TEXT NOT NULL UNIQUE,
        status              TEXT NOT NULL DEFAULT 'PENDING'
                            CHECK (status IN (
                                'PENDING', 'DISPATCHED', 'RUNNING', 'COMPLETED',
                                'FAILED', 'CANCELLED', 'INTERRUPTED'
                            )),
        exit_reason         TEXT,
        output_text         TEXT NOT NULL DEFAULT '',
        output_tokens       INTEGER NOT NULL DEFAULT 0,
        changes_summary     TEXT NOT NULL DEFAULT '{}',
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        dispatched_at       TEXT,
        started_at          TEXT,
        finished_at         TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_executions_task ON executions(task_id)",
    "CREATE INDEX IF NOT EXISTS idx_executions_status ON executions(status)",
    # --------------------------------------------------------------- events
    """
    CREATE TABLE IF NOT EXISTS events (
        seq             INTEGER PRIMARY KEY AUTOINCREMENT,
        channel         TEXT NOT NULL,
        event_type      TEXT NOT NULL,
        execution_id    TEXT,
        task_id         TEXT,
        device_id       TEXT,
        payload         TEXT NOT NULL DEFAULT '{}',
        created_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_execution ON events(execution_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_events_channel ON events(channel, seq)",
    # -------------------------------------------------------------- backups
    """
    CREATE TABLE IF NOT EXISTS backups (
        id                  TEXT PRIMARY KEY,
        filename            TEXT NOT NULL,
        target              TEXT NOT NULL,
        status              TEXT NOT NULL DEFAULT 'PENDING'
                            CHECK (status IN ('PENDING', 'COMPLETE', 'FAILED', 'VERIFIED')),
        bytes               INTEGER NOT NULL DEFAULT 0,
        sha256              TEXT,
        schema_version      INTEGER,
        integrity_check     TEXT,
        manifest            TEXT NOT NULL DEFAULT '{}',
        created_at          TEXT NOT NULL,
        verified_at         TEXT
    )
    """,
    # ------------------------------------------------------- agent settings
    """
    CREATE TABLE IF NOT EXISTS settings (
        key             TEXT PRIMARY KEY,
        value           TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
]

# Seed the single owner account. The password hash is injected by the
# migration runner because it needs the hashing routine and a generated
# bootstrap password, neither of which belongs in a SQL literal.
DEFAULT_WORKSPACE_ROOTS = []


def seed_default_settings() -> list[tuple[str, str]]:
    import json

    now = utc_now_iso()
    return [
        ("agent.max_concurrency", "1"),
        ("agent.enabled", "0"),
        ("workspace.roots", json.dumps(DEFAULT_WORKSPACE_ROOTS)),
        ("opencode.service_path", ""),
        ("network.mode", "loopback"),
        ("_seed_time", now),
    ]
