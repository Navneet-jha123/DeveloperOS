"""Database schema definitions and the migration runner.

Migration strategy
------------------
* The schema version is tracked in ``PRAGMA user_version`` (an integer stored in
  the database header) and mirrored in the ``schema_migrations`` table for
  human-readable history.
* Each migration is an ordered, append-only list of SQL statements. Once a
  migration has shipped it is never edited; new changes are added as a new
  numbered migration. This gives forward-only, verifiable upgrades without
  pulling in a migration framework.
* All tables are created with an explicit ``id`` and timestamp columns, and
  extensible ``metadata`` JSON columns where appropriate. Adding tables or
  nullable columns later is therefore purely additive.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.core.utils import utc_now_iso
from app.database.connection import Database
from app.database.migrations_v3 import V3_STATEMENTS
from app.database.migrations_v4 import V4_STATEMENTS
from app.database.migrations_v5 import V5_STATEMENTS
from app.database.migrations_v6 import V6_STATEMENTS
from app.database.migrations_v7 import V7_STATEMENTS
from app.database.migrations_v8 import V8_STATEMENTS
from app.database.migrations_v9 import V9_STATEMENTS
from app.database.migrations_v10 import V10_STATEMENTS
from app.database.migrations_v11 import V11_STATEMENTS
from app.database.migrations_v12 import V12_STATEMENTS
from app.database.migrations_v13 import V13_STATEMENTS
from app.database.migrations_v14 import V14_STATEMENTS
from app.database.migrations_v15 import V15_STATEMENTS
from app.database.migrations_v16 import V16_STATEMENTS
from app.database.migrations_v17 import V17_STATEMENTS
from app.database.migrations_v18 import V18_STATEMENTS
from app.database.migrations_v19 import V19_STATEMENTS
from app.database.migrations_v20 import V20_STATEMENTS
from app.database.migrations_v21 import V21_STATEMENTS
from app.database.migrations_v22 import V22_STATEMENTS
from app.database.migrations_v23 import V23_STATEMENTS
from app.database.migrations_v24 import V24_STATEMENTS
from app.database.migrations_v25 import V25_STATEMENTS
from app.database.migrations_v26 import V26_STATEMENTS
from app.database.migrations_v27 import V27_STATEMENTS
from app.database.migrations_v28 import V28_STATEMENTS
from app.database.migrations_v29 import V29_STATEMENTS
from app.database.migrations_v30 import V30_STATEMENTS
from app.database.migrations_v31 import V31_STATEMENTS
from app.database.migrations_v32 import V32_STATEMENTS
from app.database.migrations_v33 import V33_STATEMENTS
from app.database.migrations_v34 import V34_STATEMENTS
from app.database.migrations_v35 import V35_STATEMENTS
from app.database.migrations_v36 import V36_STATEMENTS
from app.database.migrations_v37 import V37_STATEMENTS
from app.database.migrations_v38 import V38_STATEMENTS
from app.database.migrations_v39 import V39_STATEMENTS
from app.database.migrations_v40 import V40_STATEMENTS
from app.database.migrations_v41 import V41_STATEMENTS
from app.database.migrations_v42 import V42_STATEMENTS
from app.database.migrations_v43 import V43_STATEMENTS

logger = logging.getLogger(__name__)

# Column types are intentionally TEXT for timestamps (ISO-8601 UTC, which sorts
# correctly) and JSON payloads, keeping the schema portable and inspectable.

V1_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS projects (
        id              TEXT PRIMARY KEY,
        key             TEXT NOT NULL UNIQUE,
        name            TEXT NOT NULL,
        description     TEXT NOT NULL DEFAULT '',
        status          TEXT NOT NULL DEFAULT 'ACTIVE'
                        CHECK (status IN ('ACTIVE', 'ARCHIVED')),
        repository_url  TEXT,
        local_path      TEXT,
        tags            TEXT NOT NULL DEFAULT '[]',
        metadata        TEXT NOT NULL DEFAULT '{}',
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        archived_at     TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status)",
    "CREATE INDEX IF NOT EXISTS idx_projects_updated_at ON projects(updated_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS modules (
        key             TEXT PRIMARY KEY,
        code            TEXT NOT NULL UNIQUE,
        name            TEXT NOT NULL,
        description     TEXT NOT NULL DEFAULT '',
        status          TEXT NOT NULL DEFAULT 'PLANNED'
                        CHECK (status IN ('PLANNED', 'ACTIVE', 'DISABLED')),
        version         TEXT NOT NULL DEFAULT '0.0.0',
        config          TEXT NOT NULL DEFAULT '{}',
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
        module_key      TEXT REFERENCES modules(key) ON DELETE SET NULL,
        title           TEXT NOT NULL,
        description     TEXT NOT NULL DEFAULT '',
        priority        TEXT NOT NULL DEFAULT 'MEDIUM'
                        CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        status          TEXT NOT NULL DEFAULT 'CREATED'
                        CHECK (status IN (
                            'CREATED', 'QUEUED', 'PLANNING', 'WAITING_FOR_APPROVAL',
                            'RUNNING', 'VERIFYING', 'COMPLETED', 'FAILED',
                            'CANCELLED', 'INTERRUPTED', 'WAITING_FOR_NETWORK'
                        )),
        assigned_agent  TEXT,
        attempts        INTEGER NOT NULL DEFAULT 0,
        error_code      TEXT,
        error_message   TEXT,
        result          TEXT NOT NULL DEFAULT '{}',
        metadata        TEXT NOT NULL DEFAULT '{}',
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        started_at      TEXT,
        finished_at     TEXT,
        cancelled_at    TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC)",
    """
    CREATE TABLE IF NOT EXISTS task_events (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id         TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        event_type      TEXT NOT NULL,
        from_status     TEXT,
        to_status       TEXT,
        actor           TEXT NOT NULL DEFAULT 'system',
        message         TEXT NOT NULL DEFAULT '',
        payload         TEXT NOT NULL DEFAULT '{}',
        created_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id)",
    """
    CREATE TABLE IF NOT EXISTS approvals (
        id              TEXT PRIMARY KEY,
        task_id         TEXT REFERENCES tasks(id) ON DELETE SET NULL,
        project_id      TEXT REFERENCES projects(id) ON DELETE SET NULL,
        action          TEXT NOT NULL,
        risk_level      TEXT NOT NULL DEFAULT 'MEDIUM'
                        CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
        status          TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED')),
        requested_by    TEXT NOT NULL DEFAULT 'system',
        reason          TEXT NOT NULL DEFAULT '',
        payload         TEXT NOT NULL DEFAULT '{}',
        decision_note   TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        expires_at      TEXT,
        decided_at      TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status)",
    """
    CREATE TABLE IF NOT EXISTS audit_logs (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        actor           TEXT NOT NULL DEFAULT 'system',
        action          TEXT NOT NULL,
        entity_type     TEXT NOT NULL,
        entity_id       TEXT,
        outcome         TEXT NOT NULL DEFAULT 'SUCCESS',
        detail          TEXT NOT NULL DEFAULT '{}',
        source          TEXT NOT NULL DEFAULT 'backend',
        created_at      TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_logs_entity ON audit_logs(entity_type, entity_id)",
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version         INTEGER PRIMARY KEY,
        description     TEXT NOT NULL,
        applied_at      TEXT NOT NULL
    )
    """,
]

MODULE_SEED: list[tuple[str, str, str, str]] = [
    ("remote_opencode_controller", "M01", "Remote OpenCode Controller",
     "Drive OpenCode sessions running on the laptop."),
    ("developer_planner", "M02", "Developer Planner & Discovery",
     "Plan work, break down tasks and discover opportunities."),
    ("model_provider_manager", "M03", "AI Model & Provider Manager",
     "Register local and remote model providers and their capabilities."),
    ("agent_orchestrator", "M04", "AI Agent Orchestrator",
     "Coordinate specialised agents over shared tasks and memory."),
    ("quality_centre", "M05", "Testing & Quality Centre",
     "Run and track tests, linting and quality gates."),
    ("project_memory", "M06", "Project Memory & Knowledge Base",
     "Persistent notes, decisions and architecture knowledge."),
    ("release_manager", "M07", "Build & Release Manager",
     "Build artefacts, manage versions and produce releases."),
    ("opportunity_intelligence", "M08", "Opportunity Intelligence",
     "Track and evaluate opportunities that match project goals."),
    ("account_creator_manager", "M09", "Account & Creator Manager",
     "Manage creator accounts and content workflows."),
    ("command_centre", "M10", "Personal Command Centre",
     "Aggregate dashboard across projects, tasks and devices."),
    ("reliability_centre", "M11", "System Reliability, Security & Recovery Centre",
     "Backups, health checks, security posture and recovery."),
    ("learning_manager", "M12", "Learning & Skill Development Manager",
     "Structured learning plans tied to active projects."),
]


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    statements: list[str]
    # Table-rebuild migrations cannot run inside a transaction: SQLite ignores
    # ``PRAGMA foreign_keys`` within one, and DROP/RENAME would then cascade.
    rebinds_foreign_keys: bool = False


def build_v2_statements() -> list[str]:
    """Seed the module catalogue. Idempotent by primary key."""
    statements: list[str] = []
    now = utc_now_iso()
    for key, code, name, description in MODULE_SEED:
        statements.append(
            "INSERT OR IGNORE INTO modules "
            "(key, code, name, description, status, version, config, created_at, updated_at) "
            f"VALUES ('{key}', '{code}', '{name.replace(chr(39), chr(39) * 2)}', "
            f"'{description.replace(chr(39), chr(39) * 2)}', 'PLANNED', '0.0.0', '{{}}', "
            f"'{now}', '{now}')"
        )
    return statements


MIGRATIONS: list[Migration] = [
    Migration(1, "core tables: projects, modules, tasks, task_events, approvals, audit_logs", V1_STATEMENTS),
    Migration(2, "seed the twelve module catalogue entries in PLANNED state", build_v2_statements()),
    Migration(3, "security, executions, events, backups and settings", V3_STATEMENTS),
    Migration(
        4,
        "widen tasks/approvals status constraints for the execution lifecycle",
        V4_STATEMENTS,
        rebinds_foreign_keys=True,
    ),
    Migration(5, "project planning, isolated memory and learning records", V5_STATEMENTS),
    Migration(6, "bounded local quality-run history", V6_STATEMENTS),
    Migration(7, "local build and release artifacts", V7_STATEMENTS),
    Migration(8, "opportunity tracking and plan links", V8_STATEMENTS),
    Migration(9, "creator references and approval-linked content planning", V9_STATEMENTS),
    Migration(10, "learning revision schedules and skill assessments", V10_STATEMENTS),
    Migration(11, "bounded sequential agent workflows", V11_STATEMENTS),
    Migration(12, "link learning steps to central task records", V12_STATEMENTS),
    Migration(13, "persistent event-backed notification inbox", V13_STATEMENTS),
    Migration(14, "durable reminders and reminder notifications", V14_STATEMENTS),
    Migration(15, "link learning revisions to personal reminders", V15_STATEMENTS),
    Migration(16, "persist system error feed acknowledgements", V16_STATEMENTS),
    Migration(17, "scope recovery acknowledgements to failure occurrences", V17_STATEMENTS),
    Migration(18, "persist assessment-backed spaced learning reviews", V18_STATEMENTS),
    Migration(19, "add explicit task deadlines for daily priorities", V19_STATEMENTS),
    Migration(20, "link deadline reminders to saved opportunities", V20_STATEMENTS),
    Migration(21, "add task failure category to notification inbox", V21_STATEMENTS),
    Migration(22, "persist workflow dependencies and preserve existing chains", V22_STATEMENTS),
    Migration(23, "add bounded project documentation snapshots", V23_STATEMENTS),
    Migration(24, "add a synchronized local full-text index for project documents", V24_STATEMENTS),
    Migration(25, "add append-only project-memory revision history", V25_STATEMENTS),
    Migration(26, "add local calendar event scheduling", V26_STATEMENTS),
    Migration(27, "persist bounded on-demand system resource samples", V27_STATEMENTS),
    Migration(28, "link creator schedules to local review reminders", V28_STATEMENTS),
    Migration(29, "add bounded local project source symbol indexing", V29_STATEMENTS),
    Migration(30, "add local project-idea evidence reviews and plan promotion", V30_STATEMENTS),
    Migration(31, "persist latest OpenCode session usage snapshots", V31_STATEMENTS),
    Migration(32, "persist task-specific model preferences and fallbacks", V32_STATEMENTS),
    Migration(33, "allow task-model policies on agent workflow steps", V33_STATEMENTS),
    Migration(34, "persist notes with local release artifacts", V34_STATEMENTS),
    Migration(35, "add approval-bound project context to workflow steps", V35_STATEMENTS),
    Migration(36, "support idempotent project-memory JSON imports", V36_STATEMENTS),
    Migration(37, "persist guided requirements for project plans", V37_STATEMENTS),
    Migration(
        38,
        "persist local resource thresholds and allow system inbox alerts",
        V38_STATEMENTS,
        rebinds_foreign_keys=True,
    ),
    Migration(39, "bounded local OpenCode message snapshots", V39_STATEMENTS),
    Migration(40, "configurable workspace-scoped Vite release targets", V40_STATEMENTS),
    Migration(41, "expand bounded project code-index language coverage", V41_STATEMENTS),
    Migration(42, "persist user-entered creator performance snapshots", V42_STATEMENTS),
    Migration(43, "retain curated exercise provenance on learning steps", V43_STATEMENTS),
]

LATEST_VERSION = MIGRATIONS[-1].version


def current_version(db: Database) -> int:
    return db.schema_version()


def apply_migrations(db: Database) -> list[int]:
    """Apply every pending migration and return the applied versions."""
    db.ensure_parent()
    with db.connection() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")

    applied: list[int] = []
    for migration in MIGRATIONS:
        version = db.schema_version()
        if version >= migration.version:
            continue
        logger.info("Applying migration %s: %s", migration.version, migration.description)
        if migration.rebinds_foreign_keys:
            _apply_rebuild_migration(db, migration)
        else:
            _apply_transactional_migration(db, migration)
        applied.append(migration.version)

    if not applied:
        logger.debug("Database schema already at version %s", db.schema_version())
    return applied


def _apply_transactional_migration(db: Database, migration: Migration) -> None:
    with db.transaction() as conn:
        for statement in migration.statements:
            conn.execute(statement)
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, description, applied_at) "
            "VALUES (?, ?, ?)",
            (migration.version, migration.description, utc_now_iso()),
        )
        # PRAGMA does not accept bound parameters.
        conn.execute(f"PRAGMA user_version = {int(migration.version)}")


def _apply_rebuild_migration(db: Database, migration: Migration) -> None:
    """Apply a table-rebuild migration with foreign keys disabled.

    ``PRAGMA foreign_keys`` is silently ignored inside a transaction, and the
    rebuild drops and renames tables that other tables reference. The pragma must
    therefore be toggled, and the work done, on a single connection outside any
    implicit transaction. ``foreign_key_check`` runs before the version is
    bumped: a migration that orphaned rows is rolled back rather than recorded.
    """
    conn = db.connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN")
        try:
            for statement in migration.statements:
                conn.execute(statement)

            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError(
                    f"Migration {migration.version} left foreign-key violations: "
                    f"{[tuple(row) for row in violations][:5]}"
                )

            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, description, applied_at) "
                "VALUES (?, ?, ?)",
                (migration.version, migration.description, utc_now_iso()),
            )
            conn.execute(f"PRAGMA user_version = {int(migration.version)}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.close()
