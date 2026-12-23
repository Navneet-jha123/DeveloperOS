# DeveloperOS

DeveloperOS brings task planning, project context and approval requests into a local dashboard. A React client calls a FastAPI service backed by SQLite. The service coordinates tasks and can use an OpenCode adapter for approved development work.

**In development.** This snapshot covers the backend and web client. Native clients remain planned. The local workspace allowlist starts empty. Choose a disposable project directory before trying execution features.

For a first walkthrough, sign in locally, create a project and add a task. Inspect the task state and any approval request before permitting changes.

## Repository layout

```
DeveloperOS/
├── backend/
│   ├── app/
│   │   ├── api/            HTTP layer: routers, dependencies, error handlers
│   │   ├── core/           config, logging, enums, errors, small helpers
│   │   ├── database/       connection manager + versioned migrations
│   │   ├── models/         row-backed domain dataclasses
│   │   ├── schemas/        Pydantic request/response models
│   │   ├── services/       project, task, auth, approval, execution, backup
│   │   ├── task_engine/    state machine + task service
│   │   ├── security/       passwords, tokens, path safety, permissions
│   │   ├── opencode/       adapter for the local OpenCode service
│   │   └── main.py         application factory
│   ├── tests/              pytest suite (current count in module-status.md)
│   ├── requirements.txt
│   └── pytest.ini
├── docs/                   architecture, roadmap, security, Dropbox design, API
├── frontend/               React + TypeScript dashboard
├── scripts/                PowerShell helpers + dashboard smoke test
```

## Important: where the mutable data lives

If you clone into Dropbox, files in the checkout may sync. The runtime state deliberately does **not** live here:

```
%LOCALAPPDATA%\DeveloperOS\
├── venv\        Python virtual environment
├── data\        developer_os.db  (live SQLite database, WAL files)
├── logs\        rotating log files
└── tmp\         scratch space
```

An open SQLite database in a synchronising folder is a data-corruption risk,
and a venv is thousands of small files that would waste Dropbox bandwidth. See
[docs/architecture.md](docs/architecture.md) and
[docs/dropbox-integration.md](docs/dropbox-integration.md).

Override the runtime root with `DEVELOPEROS_RUNTIME_ROOT` if needed.

## Setup (Windows, PowerShell)

```powershell
# 1. Create the virtual environment outside Dropbox
python -m venv "$env:LOCALAPPDATA\DeveloperOS\venv"

# 2. Install dependencies
& "$env:LOCALAPPDATA\DeveloperOS\venv\Scripts\python.exe" -m pip install `
    -r backend\requirements-dev.txt

# 3. Start the backend
.\scripts\start-backend.ps1
```

The database, folders and schema are created automatically on first start.

## Run the backend

```powershell
.\scripts\start-backend.ps1
# or, explicitly:
& "$env:LOCALAPPDATA\DeveloperOS\venv\Scripts\python.exe" -m uvicorn `
    app.main:app --host 127.0.0.1 --port 8000 --reload
```

Run that from the `backend` directory. Then:

* API root — <http://127.0.0.1:8000/>
* Interactive docs — <http://127.0.0.1:8000/docs>
* Health — <http://127.0.0.1:8000/api/v1/health>
* Readiness — <http://127.0.0.1:8000/api/v1/health/ready>

The server binds to `127.0.0.1` only. For remote access, put the laptop and the
phone on a private overlay network (Tailscale/WireGuard free tier) and connect to
the laptop's overlay address. Never port-forward and never bind to `0.0.0.0`.
Everything except three health probes requires a bearer token.

## Run the dashboard

```powershell
cd frontend
npm install
npm run dev        # http://localhost:5173
```

Point it at the backend on the login screen. The first password is in
`%LOCALAPPDATA%\DeveloperOS\secrets\bootstrap.txt`; delete that file after you
sign in.

To check the built dashboard against a real backend without a browser:

```powershell
python scripts/dashboard_smoke.py
```

## Run the tests

```powershell
.\scripts\run-tests.ps1
# or
cd backend
& "$env:LOCALAPPDATA\DeveloperOS\venv\Scripts\python.exe" -m pytest -q
```

Tests never touch the real database; each test gets a temporary runtime root.

## API overview

All endpoints are prefixed with `/api/v1`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/health/ready` | Database integrity + schema version |
| POST | `/projects` | Create a project |
| GET | `/projects` | List / search / filter projects |
| GET | `/projects/{id}` | Project detail with task counts |
| PATCH | `/projects/{id}` | Update permitted fields |
| POST | `/projects/{id}/archive` | Soft archive (`?force=true` to override) |
| GET | `/projects/{id}/tasks` | Tasks in a project |
| POST | `/tasks?project_id=` | Create a task |
| GET | `/tasks` | List tasks (filter by project/status/priority) |
| GET | `/tasks/{id}` | Task detail + legal next statuses |
| PATCH | `/tasks/{id}` | Update non-lifecycle fields |
| POST | `/tasks/{id}/transition` | Validated status change |
| POST | `/tasks/{id}/cancel` | Cancel a task |
| GET | `/tasks/{id}/events` | Full task history |
| POST | `/auth/login` | Sign in, returns a bearer token |
| GET | `/auth/me` | Current identity |
| POST | `/pairing/code` | Mint a single-use device pairing code (laptop only) |
| POST | `/pairing/redeem` | Exchange a code for a device token |
| GET | `/devices` | List paired devices (laptop only) |
| DELETE | `/devices/{id}` | Revoke a device (laptop only) |
| GET | `/approvals` | List approvals, filterable by status |
| POST | `/approvals/{id}/approve` | Approve a pending request |
| POST | `/approvals/{id}/reject` | Reject it permanently |
| POST | `/approvals/{id}/cancel` | Withdraw it |
| POST | `/executions` | Submit a prompt (approval-gated, idempotent) |
| GET | `/executions` | List executions |
| GET | `/executions/{id}` | Execution detail with output |
| POST | `/executions/{id}/cancel` | Interrupt a running execution |
| GET | `/executions/{id}/events` | Execution event history |
| GET | `/opencode/status` | Live OpenCode availability and version |
| GET | `/opencode/sessions` | Sessions read from OpenCode |
| GET | `/opencode/agents` | Safe, workspace-scoped selectable-agent metadata from OpenCode |
| GET | `/agent/health` | Public liveness + schema version |
| GET | `/agent/status` | Agent, OpenCode and table counts |
| GET | `/agent/settings` | Local execution concurrency setting |
| PATCH | `/agent/settings` | Update bounded concurrency (laptop session only) |
| GET | `/learning/revisions` | Due-date ordered revision queue |
| POST | `/learning/revisions` | Schedule a skill review |
| GET | `/learning/assessments` | Skill assessment and evidence history |
| POST | `/learning/assessments` | Record a score/reflection, optionally linked to completed work |
| POST | `/learning/assessments/{id}/schedule-review` | Schedule an idempotent, score-based spaced review |
| GET | `/events` | Replay events after a `seq` |
| WS | `/ws/events` | Live event stream with backlog replay |
| POST | `/backups` | Create and verify a snapshot |
| GET | `/backups` | List snapshots |
| POST | `/backups/{id}/verify` | Re-verify a snapshot |
| POST | `/backups/{id}/restore` | Restore (laptop only, needs `"confirm": "RESTORE"`) |

Full reference with request/response examples:
[docs/api.md](docs/api.md).

## Task lifecycle

```
CREATED  ──> QUEUED ──> RUNNING ──> VERIFYING ──> COMPLETED
   │            │          │
   │            │          ├──> COMPLETED
   │            │          ├──> FAILED
   │            │          ├──> INTERRUPTED ──> QUEUED  (deliberate re-queue)
   │            │          └──> WAITING_FOR_APPROVAL
   │            ├──> PLANNING
   │            ├──> DISPATCHED ──> RUNNING
   │            └──> INTERRUPTED
   ├──> PLANNING
   ├──> WAITING_FOR_NETWORK
   ├──> WAITING_FOR_DEVICE
   └──> CANCELLED

Any non-terminal state may go to CANCELLED.
```

`COMPLETED`, `FAILED` and `CANCELLED` are terminal. The authoritative allowed set
for a specific task is `allowed_transitions` in `GET /tasks/{id}`, generated from
`TASK_TRANSITIONS`; the sketch above is a summary and does not list every edge.

Two states are M01 additions:

* `DISPATCHED` — the prompt was accepted by OpenCode but no step event has
  arrived yet.
* `WAITING_FOR_DEVICE` — no executor is attached to the control channel, which
  is distinct from `WAITING_FOR_NETWORK` (the laptop is unreachable).

Full table: [docs/architecture.md](docs/architecture.md#task-state-machine).

## Safety rules

* Execution only happens through the OpenCode adapter, and only after an
  approval bound to the exact operation parameters. There is no endpoint that
  accepts an arbitrary shell command.
* A workspace path must resolve inside an approved root; anything else is
  rejected before a row is written.
* Archiving never deletes data.
* Tasks that were `RUNNING` or `DISPATCHED` when the process died become
  `INTERRUPTED`; they are never silently retried.
* Device management (pairing codes, listing, revocation) and database restore
  are laptop-only, so a stolen phone cannot escalate or lock you out.
* Significant actions are written to `audit_logs`.
* Prompts are untrusted data: they cannot change permissions or approval state.
* No credentials in source control, no plaintext secrets, no paid services.

See [docs/security.md](docs/security.md).

## Documentation

| File | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Layers, decisions, schema, state machine |
| [docs/roadmap.md](docs/roadmap.md) | Phases and the twelve modules |
| [docs/security.md](docs/security.md) | Threat model, autonomy rules, secrets |
| [docs/dropbox-integration.md](docs/dropbox-integration.md) | Backup/sync design |
| [docs/m01-implementation-plan.md](docs/m01-implementation-plan.md) | M01 plan and verified status |
| [docs/api.md](docs/api.md) | Endpoint reference |
| [docs/development.md](docs/development.md) | Conventions, migrations, troubleshooting |

## Author and acknowledgements

[Navneet Jha](https://github.com/Navneet-jha123) maintains this project.
OpenAI Codex assisted with repository preparation, documentation and privacy review.
See the dependency manifests for the libraries used by the project.
