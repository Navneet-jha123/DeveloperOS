# Documentation index

| Document | Read this when |
|---|---|
| [architecture.md](architecture.md) | You need to understand how the backend is structured, why raw `sqlite3` was chosen, the schema, or the task state machine. **Start here.** |
| [roadmap.md](roadmap.md) | You want the phase plan and where the twelve modules land. |
| [security.md](security.md) | You are about to expose the API, add execution, or handle credentials. |
| [dropbox-integration.md](dropbox-integration.md) | You are working on backup, sync or restore. |
| [api.md](api.md) | You are calling the HTTP API from a client. |
| [development.md](development.md) | You are setting up, adding a migration, or something is broken. |

## The one thing to know

This repository is inside `C:\Users\YourName\Dropbox\DeveloperOS`, so **code and
documentation sync to Dropbox**, but **runtime state does not**. The live
database, venv, logs and caches live in `%LOCALAPPDATA%\DeveloperOS`.

Why, and what else is excluded: [architecture.md §4](architecture.md#4-runtime-state-lives-outside-the-repository).

## Status

Phase 1 (Foundation) — backend core tested and working. No UI, no
authentication, no execution. See [roadmap.md](roadmap.md).
