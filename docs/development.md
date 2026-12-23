# Development guide

## Prerequisites

| Tool | Verified version | Notes |
|---|---|---|
| Python | 3.14.7 | `python --version` |
| Git | 2.56.0 | |
| PowerShell | 5.1 | Windows built-in |

Nothing else is required for the backend. Node and the Android SDK are needed
only from Phase 6.

## First-time setup

```powershell
# Virtual environment lives outside Dropbox (see architecture.md §4)
python -m venv "$env:LOCALAPPDATA\DeveloperOS\venv"

& "$env:LOCALAPPDATA\DeveloperOS\venv\Scripts\python.exe" -m pip install `
    -r backend\requirements-dev.txt
```

## Everyday commands

```powershell
.\scripts\start-backend.ps1     # run the API with reload
.\scripts\run-tests.ps1         # full pytest suite
.\scripts\backup-db.ps1         # consistent copy of the database (manual)
```

## Configuration

All settings come from environment variables prefixed `DEVELOPEROS_`, or an
optional `backend\.env` file (git-ignored).

| Variable | Default | Purpose |
|---|---|---|
| `DEVELOPEROS_RUNTIME_ROOT` | `%LOCALAPPDATA%\DeveloperOS` | Where data, logs and tmp live |
| `DEVELOPEROS_DATABASE_FILENAME` | `developer_os.db` | Database file name |
| `DEVELOPEROS_LOG_LEVEL` | `INFO` | `DEBUG`…`CRITICAL` |
| `DEVELOPEROS_LOG_TO_FILE` | `true` | Rotating file logging |
| `DEVELOPEROS_ENVIRONMENT` | `local` | Free-form label |
| `DEVELOPEROS_RECOVER_INTERRUPTED_TASKS` | `true` | Startup reconciliation |
| `DEVELOPEROS_DEFAULT_PAGE_SIZE` | `50` | |
| `DEVELOPEROS_MAX_PAGE_SIZE` | `200` | |

Example `backend\.env`:

```
DEVELOPEROS_LOG_LEVEL=DEBUG
DEVELOPEROS_ENVIRONMENT=dev
```

Never commit `.env`. Never put secrets in it while it sits inside Dropbox —
Phase 2 moves secrets to a dedicated local store.

## Project conventions

* **Type hints everywhere.** `from __future__ import annotations` at the top of
  every module.
* **Layering.** `api → services / task_engine → database`. The database layer
  must not import FastAPI; the state machine must not import either.
* **One error type per situation.** Raise `AppError` subclasses; never return
  ad-hoc `{"detail": ...}` payloads.
* **Small functions.** If a service method exceeds roughly 60 lines, split it.
* **No silent exception swallowing.** The two deliberate exceptions are audit
  writes and file-logging setup, both documented in place.
* **Tests for every behaviour change.** A bug fix without a failing-then-passing
  test is incomplete.

## Adding a database migration

1. Open `backend/app/database/migrations.py`.
2. Append a new `Migration(n, "description", [sql, ...])` to `MIGRATIONS`.
3. **Never edit an existing migration** — it may already have run elsewhere.
4. New columns should be nullable or have a `DEFAULT`, so existing rows stay
   valid.
5. Run the tests: they assert that migrations are idempotent and that
   `LATEST_VERSION` is reached.

`PRAGMA user_version` is the authoritative applied version;
`schema_migrations` mirrors it for humans.

## Adding an endpoint

1. Schema in `app/schemas/`.
2. Logic in `app/services/` or `app/task_engine/` — not in the route.
3. Route in `app/api/routes/`, registered in `app/api/router.py`.
4. Dependencies from `app/api/dependencies.py`.
5. Tests in `backend/tests/`.

## Testing notes

* Each test gets a temporary runtime root (`conftest.py`), so tests never touch
  the real database.
* `TestClient(app)` runs the real lifespan: migrations and reconciliation
  execute exactly as in production.
* To assert on a 500 response, construct the client with
  `raise_server_exceptions=False`, otherwise the exception is re-raised instead
  of returned.
* Restart behaviour is tested by building a second app against the same
  temporary directory — the closest cheap approximation of a reboot.

## Troubleshooting

**`ModuleNotFoundError: app`** — run pytest from `backend\`; `pytest.ini` sets
`pythonpath = .`.

**`sqlite3.OperationalError: database is locked`** — another process holds a
write lock. Check for a second backend instance; WAL should make this rare.

**Database file not where expected** — check `DEVELOPEROS_RUNTIME_ROOT`. The
default is `%LOCALAPPDATA%\DeveloperOS\data\`, **not** the repository's `data\`
folder.

**Tests leave files behind** — they use pytest's `tmp_path`, which the OS
cleans up. If the repository's `data\` folder fills up, something is
misconfigured.

**Port 8000 already in use** — `uvicorn ... --port 8010`.

## Windows notes

* Use `&` to invoke executables by path in PowerShell.
* `Ctrl+C` stops uvicorn; if it hangs, `Stop-Process -Name python`.
* Avoid running the backend from a OneDrive/Dropbox-synced path with a live
  database — that is exactly why runtime state lives in `%LOCALAPPDATA%`.
