# Architecture

## Shape

A **modular monolith**. One process, one database, one deployment. The twelve
future modules are not separate services; they are namespaces inside this
application that share the task engine, the audit trail, the approval system
and the event log. Twelve backends would mean twelve sets of migrations, twelve
auth implementations and twelve things to keep running on a 16 GB laptop.

```
┌─────────────────────────────────────────────────────────┐
│ Clients                                                 │
│  React web dashboard │ Tauri desktop │ Android (Kotlin) │
└───────────────────────────┬─────────────────────────────┘
                            │ HTTP/JSON + WebSockets
┌───────────────────────────▼─────────────────────────────┐
│ FastAPI application                                     │
│                                                         │
│  api/          routing, dependencies, error envelope    │
│  services/     project, task, auth, approval, execution │
│  task_engine/  state machine + task lifecycle           │
│  security/     passwords, tokens, paths, permissions    │
│  opencode/     adapter for the local OpenCode service   │
├─────────────────────────────────────────────────────────┤
│  database/     connection mgmt + versioned migrations   │
└───────────────────────────┬─────────────────────────────┘
                            │
                    SQLite (WAL) on local disk
```

Layers only depend downward: `api → services/task_engine → database`. The
database layer knows nothing about HTTP; the state machine knows nothing about
either.

## Key decisions

### 1. Raw `sqlite3` instead of an ORM

**Decision.** Use Python's standard-library `sqlite3` behind a thin
`Database` class, with explicit SQL.

**Why.** The schema is small and deliberately stable. An ORM plus a migration
framework (SQLAlchemy + Alembic) would add two large dependencies, a second
source of truth for the schema, and autogenerate behaviour that is hard to
verify offline. Explicit SQL is inspectable, has no version-compatibility
surprises, and installs in seconds — which matters on a poor connection.

**Cost.** No automatic relationship loading or query composition. Mitigated by
keeping queries inside service classes and mapping rows to dataclasses in one
place (`models/entities.py`).

### 2. Forward-only migrations keyed on `PRAGMA user_version`

**Decision.** Migrations are an append-only list of numbered SQL batches.
The applied version lives in SQLite's own header (`PRAGMA user_version`) and is
mirrored into `schema_migrations` for human-readable history.

**Why.** No third-party migration tool, no `alembic.ini`, no environment
juggling. Upgrades run automatically on startup and are idempotent: a second
run applies nothing.

**Rule.** A shipped migration is never edited. Changes arrive as a new numbered
entry. `LATEST_VERSION` in `database/migrations.py` is the expected version.

### 3. Per-request connections, WAL journaling

**Decision.** Each request opens a short-lived connection with
`PRAGMA foreign_keys = ON` and `busy_timeout = 5000`. The database runs in WAL
mode with `synchronous = NORMAL`.

**Why.** SQLite connections are cheap; connection pooling adds lifetime bugs
without measurable benefit here. WAL lets the desktop app read while a write is
in progress, which is the actual concurrency pattern (one writer, several
readers). `foreign_keys` is off by default in SQLite and silent FK violations
corrupt data relationships quietly, so it is switched on per connection.

### 4. Runtime state lives outside the repository

**Decision.** The repository is at `C:\Users\YourName\Dropbox\DeveloperOS`, but the
venv, database, logs and temp files live in
`%LOCALAPPDATA%\DeveloperOS`. The path is configurable via
`DEVELOPEROS_RUNTIME_ROOT`.

**Why.** The repository is inside Dropbox. A live SQLite database being synced
mid-write is a corruption vector, and the WAL sidecar files (`-wal`, `-shm`)
must not be copied independently of the main file. A venv is tens of thousands
of files that would consume bandwidth for no benefit. Code and docs sync; state
does not.

### 5. One error envelope everywhere

**Decision.** Every failure returns
`{"error": {"code", "message", "details"}}`, including 404s on unknown routes,
validation failures, method errors and unhandled exceptions.

**Why.** Clients (web, Tauri, Android) can branch on a stable `code` string
rather than parsing prose or guessing from status codes. Internal exception
text is never leaked to the client; it is logged with a stack trace instead.

### 6. Status changes only through the state machine

**Decision.** `PATCH /tasks/{id}` rejects a `status` field outright. Status
changes go through `POST /tasks/{id}/transition`, which consults
`TASK_TRANSITIONS`.

**Why.** A single choke point means the event log cannot be bypassed, illegal
states cannot be written, and the approval gate has exactly one place to hook
into. The gate is enforced in the execution route, and the state machine is what
records the resulting `RUNNING` / `FAILED` / `CANCELLED` transitions.

### 7. Startup reconciliation instead of auto-resume

**Decision.** On startup, tasks in `RUNNING`, `VERIFYING`, `PLANNING`,
`DISPATCHED` or `WAITING_FOR_DEVICE` are moved to `INTERRUPTED` with
`error_code = PROCESS_INTERRUPTED`. Executions in a non-terminal state are
marked the same way. Nothing is re-executed.

**Why.** A task that was mid-execution may have applied partial side effects.
Re-running it automatically could duplicate them. A human — or a future
idempotent worker — must decide. The reconciliation is itself recorded as a
`RECONCILED` event on the task and a `task.reconcile` audit entry.

### 8. Timestamps as ISO-8601 UTC text

**Decision.** All timestamps are `TEXT` holding ISO-8601 UTC with millisecond
precision (`2026-12-06T14:30:00.000+00:00`).

**Why.** They sort lexicographically, so `ORDER BY created_at` is correct
without conversion, and they remain readable when someone opens the database
with any SQLite browser during a recovery situation.

## Task state machine

| From | Allowed next |
|---|---|
| `CREATED` | `QUEUED`, `PLANNING`, `CANCELLED`, `WAITING_FOR_NETWORK` |
| `QUEUED` | `PLANNING`, `RUNNING`, `CANCELLED`, `WAITING_FOR_NETWORK`, `INTERRUPTED` |
| `PLANNING` | `RUNNING`, `WAITING_FOR_APPROVAL`, `FAILED`, `CANCELLED`, `WAITING_FOR_NETWORK`, `INTERRUPTED` |
| `WAITING_FOR_APPROVAL` | `PLANNING`, `QUEUED`, `CANCELLED`, `FAILED` |
| `RUNNING` | `VERIFYING`, `COMPLETED`, `FAILED`, `CANCELLED`, `INTERRUPTED`, `WAITING_FOR_APPROVAL` |
| `VERIFYING` | `COMPLETED`, `FAILED`, `CANCELLED`, `INTERRUPTED` |
| `WAITING_FOR_NETWORK` | `QUEUED`, `PLANNING`, `RUNNING`, `CANCELLED`, `FAILED` |
| `INTERRUPTED` | `QUEUED`, `CANCELLED`, `FAILED` |
| `COMPLETED` / `FAILED` / `CANCELLED` | none (terminal) |

Notes:

* `WAITING_FOR_NETWORK` exists because connectivity is explicitly unreliable;
  it is a first-class resting state, not an error.
* `INTERRUPTED` can only be left deliberately (human or supervisor), never by an
  automatic retry.
* Same-status transitions are rejected as invalid rather than treated as no-ops,
  so a double-submit from the phone is visible instead of silent.

## Database schema

```
projects ──1:N──> tasks ──1:N──> task_events
    │                │
    │                └──N:1──> modules (optional link)
    │
    └──1:N──> approvals (optional)

audit_logs   (independent, append-only)
schema_migrations (migration history)
```

### `projects`

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | `prj_<hex>` |
| `key` | TEXT UNIQUE | URL-safe slug, auto-suffixed on collision |
| `name` | TEXT | required |
| `description` | TEXT | default `''` |
| `status` | TEXT | `ACTIVE` \| `ARCHIVED`, CHECK-constrained |
| `repository_url`, `local_path` | TEXT NULL | |
| `tags` | TEXT | JSON array |
| `metadata` | TEXT | JSON object, free-form extension point |
| `created_at`, `updated_at`, `archived_at` | TEXT | ISO-8601 UTC |

### `tasks`

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | `tsk_<hex>` |
| `project_id` | TEXT FK | `ON DELETE RESTRICT` |
| `module_key` | TEXT FK NULL | `ON DELETE SET NULL` |
| `title`, `description` | TEXT | |
| `priority` | TEXT | `LOW` \| `MEDIUM` \| `HIGH` \| `CRITICAL` |
| `status` | TEXT | CHECK-constrained to the 11 states |
| `assigned_agent` | TEXT NULL | Phase 4 hook |
| `attempts` | INTEGER | incremented on entry to `RUNNING` |
| `error_code`, `error_message` | TEXT NULL | populated on failure/interruption |
| `result`, `metadata` | TEXT | JSON |
| `created_at`, `updated_at` | TEXT | |
| `started_at`, `finished_at`, `cancelled_at` | TEXT NULL | lifecycle stamps |

### `task_events`

Append-only. `id INTEGER PK AUTOINCREMENT` gives a total order per task and
survives clock adjustments. Columns: `task_id`, `event_type`, `from_status`,
`to_status`, `actor`, `message`, `payload` (JSON), `created_at`.
`ON DELETE CASCADE` from `tasks`.

### `modules`

Seed data for M01–M12, all `PLANNED` / `0.0.0`. Columns: `key` (PK), `code`,
`name`, `description`, `status`, `version`, `config` (JSON).

### `approvals`

Fully wired. `task_id`/`project_id` nullable FKs; `operation` (the exact
permission key), `parameters` (JSON, with secrets hashed rather than stored),
`fingerprint` (SHA-256 over operation + canonical parameters), `device_id`,
`action`, `risk_level`, `status`, `requested_by`, `reason`, `decision_note`,
`expires_at`, `decided_at`, `consumed_at`, `cancelled_at`.

The fingerprint is the security property: approval is bound to the exact
parameters, so an approved operation cannot be replayed with different ones.
Consumption is a conditional `UPDATE ... WHERE consumed_at IS NULL`, which makes
double-spend impossible even under concurrent requests.

### `executions`

One row per prompt submission. `task_id` (unique), `project_id`,
`opencode_session_id`, `opencode_message_id`, `workspace_path`, `prompt_text`,
`prompt_sha256`, `idempotency_key` (unique), `status`, `exit_reason`,
`output_text`, `changes_summary`, plus timestamps.

The unique `idempotency_key` is the whole duplicate-prevention story: a retry
loses the insert race and returns the existing row instead of dispatching twice.

### `events`

Append-only, with an `INTEGER PRIMARY KEY` `seq` that is the ordering authority.
`channel`, `type`, `execution_id`, `task_id`, `payload`. `seq` is monotonic
because it is the rowid; a client resumes from the last `seq` it saw. Because the
log is a table, a restart loses no history and replay is a plain indexed query.

### `users`, `devices`, `auth_sessions`, `pairing_codes`

`users` holds the owner with a scrypt hash. `devices` holds a SHA-256 token hash
and `token_preview` (a prefix, never the token). `auth_sessions` is the live
session with an expiry; revoking a device deletes the sessions that reference
it. `pairing_codes` holds a hashed single-use code with an expiry.

### `backups`

`filename`, `target`, `status`, `bytes`, `sha256`, `schema_version`,
`integrity_check`, `manifest` (JSON), `created_at`, `verified_at`. A backup is
only `VERIFIED` after its hash matches and it has been restored into a scratch
file and passed `PRAGMA integrity_check`.

### `audit_logs`

`id`, `actor`, `action`, `entity_type`, `entity_id`, `outcome`, `detail`
(JSON), `source`, `created_at`. Written by every mutating operation and by the
recovery routine. Audit writes never break a successful operation.

## Extension without redesign

* New module = new row in `modules` + new router namespace. No schema change.
* New task field = nullable column in a new migration.
* New event types = new `TaskEventType` member; the column is free text.
* New provider for backups = implement the storage interface described in
  [dropbox-integration.md](dropbox-integration.md); core code stays unchanged.
* WebSockets attach as another consumer of the same service layer — this is how
  the event broker was added without touching the task engine.
* A new execution backend (another agent, another model provider) implements the
  adapter interface; nothing else changes.

## Deliberate exclusions

Still absent, each for a stated reason:

* **Tauri desktop shell** — no Rust toolchain on the machine; installing one is a
  large global install that needs approval.
* **Android app** — no device attached and no Gradle CLI; the SDK download is
  large. The API and pairing flow are ready for it.
* **HTTPS termination** — delegated to the private overlay network.
* **Scheduler and dependency graphs** — Phase 4.
* **File/media storage** — Phase 5 and later.
