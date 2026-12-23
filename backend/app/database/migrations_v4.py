"""Migration 4: widen status CHECK constraints on ``tasks`` and ``approvals``.

Why this exists
---------------
Migration 1 created ``tasks.status`` with a ``CHECK`` list that predates the
execution lifecycle, so ``DISPATCHED`` and ``WAITING_FOR_DEVICE`` were rejected
by SQLite even though the Python state machine allowed them. The same applies to
``approvals.status``, which had no ``CANCELLED`` member. The failure mode was an
opaque ``Integrity constraint failed: CHECK constraint failed`` at the exact
moment a prompt should have been dispatched.

SQLite cannot alter a ``CHECK`` constraint in place, so this migration rebuilds
both tables using the documented procedure:

1. ``PRAGMA foreign_keys = OFF`` (must happen outside a transaction).
2. Create the replacement table with the corrected constraint.
3. Copy every row.
4. Drop the old table.
5. Rename the replacement into place.
6. Recreate the indexes.
7. ``PRAGMA foreign_key_check`` to prove nothing was orphaned.
8. ``PRAGMA foreign_keys = ON``.

The runner performs this without the usual implicit transaction, because
``foreign_keys`` is a no-op inside one.

No column is added or removed, so the copy is a straight ``SELECT *`` and the
only change is the constraint text.
"""

from __future__ import annotations

# The rebuilt tables. Column order matches migration 1 plus the columns added in
# migration 3, so ``INSERT ... SELECT *`` is positionally correct.
TASKS_REBUILD: str = """
CREATE TABLE tasks__new (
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
                        'WAITING_FOR_DEVICE', 'DISPATCHED', 'RUNNING', 'VERIFYING',
                        'COMPLETED', 'FAILED', 'CANCELLED', 'INTERRUPTED',
                        'WAITING_FOR_NETWORK'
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
"""

APPROVALS_REBUILD: str = """
CREATE TABLE approvals__new (
    id                  TEXT PRIMARY KEY,
    task_id             TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    project_id          TEXT REFERENCES projects(id) ON DELETE SET NULL,
    action              TEXT NOT NULL,
    risk_level          TEXT NOT NULL DEFAULT 'MEDIUM'
                        CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    status              TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED', 'CANCELLED')),
    requested_by        TEXT NOT NULL DEFAULT 'system',
    reason              TEXT NOT NULL DEFAULT '',
    payload             TEXT NOT NULL DEFAULT '{}',
    decision_note       TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    expires_at          TEXT,
    decided_at          TEXT,
    operation           TEXT,
    parameters          TEXT NOT NULL DEFAULT '{}',
    fingerprint         TEXT,
    device_id           TEXT,
    requested_by_user   TEXT,
    consumed_at         TEXT,
    cancelled_at        TEXT
)
"""

V4_STATEMENTS: list[str] = [
    # ------------------------------------------------------------------ tasks
    "DROP TABLE IF EXISTS tasks__new",
    TASKS_REBUILD,
    "INSERT INTO tasks__new SELECT * FROM tasks",
    "DROP TABLE tasks",
    "ALTER TABLE tasks__new RENAME TO tasks",
    "CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC)",
    # -------------------------------------------------------------- approvals
    "DROP TABLE IF EXISTS approvals__new",
    APPROVALS_REBUILD,
    "INSERT INTO approvals__new SELECT * FROM approvals",
    "DROP TABLE approvals",
    "ALTER TABLE approvals__new RENAME TO approvals",
    "CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status)",
    "CREATE INDEX IF NOT EXISTS idx_approvals_fingerprint ON approvals(fingerprint)",
]
