# Roadmap

> **Current status:** the phase checklist below is historical planning context,
> not an acceptance claim. M01–M12 remain in progress; use
> [module-status.md](module-status.md) for the current criterion-level audit.
> Full backend regression on 2026-12-08 passed 325 tests with one upstream
> Starlette/httpx deprecation warning; see [module-status.md](module-status.md).

Twelve modules, six phases. Each phase is reviewed and tested before the next
begins. Dates assume steady part-time work and are targets, not commitments.

## Phase 1 — Foundation  COMPLETE (commit `0e7ce4d`)

Backend skeleton that everything else attaches to. Committed and tested.

- [x] Repository, `.gitignore`, documentation set
- [x] FastAPI app factory, config, logging, error envelope
- [x] SQLite connection management, WAL, versioned migrations
- [x] Schema: `projects`, `tasks`, `task_events`, `modules`, `approvals`,
      `audit_logs`
- [x] Projects API (create/list/get/update/archive)
- [x] Task engine: create/list/get/update/cancel, events, history
- [x] State machine with rejected invalid transitions
- [x] Startup reconciliation of interrupted tasks
- [x] Dropbox integration design (not yet enabled)
- [x] 65 pytest tests at the Phase 1 checkpoint; current full suite passes 325
      tests across the implemented modules (the detailed matrix still lists
      partial and missing acceptance criteria)

## Phase 2 — Identity, approvals and audit  COMPLETE (schema v4)

Makes the platform safe to expose beyond `127.0.0.1`. Everything here is
implemented and covered by executed tests.

- [x] Local authentication: owner account, scrypt password hashes, session
      tokens stored as SHA-256, login lockout
- [x] Device pairing with single-use codes and per-device revocation
- [x] Approval workflow with parameter-bound fingerprints, expiry and single use
- [x] Risk classification and the approval gate on prompt submission
- [x] Audit log for every mutating operation
- [x] Private-network design (overlay network; no port forwarding)
- [x] Backup/restore with integrity manifests and verified restores
- [x] Laptop-only guard for device management and database restore

**Deliberately not done:** HTTPS termination (the overlay network handles
transport), global rate limiting, and encryption at rest. See
[security.md](security.md) for the honest list.

## Phase 3 — M01 Remote OpenCode Controller  COMPLETE (source, uncommitted)

The reason the platform exists: drive OpenCode on the laptop from the phone.

- [x] OpenCode HTTP adapter with credential discovery from `service.json`
- [x] Idempotent prompt submission (client-supplied ids, no invented mechanism)
- [x] Approval-gated execution with an exact-parameter fingerprint
- [x] Event log with monotonic `seq`, REST replay and WebSocket streaming
- [x] Path-traversal-safe workspace validation (`PATH_NOT_ALLOWED`)
- [x] `INTERRUPTED` reconciliation wired to real execution
- [x] React + TypeScript web dashboard (builds clean, contract-tested)
- [ ] Tauri desktop shell — **not implemented** (no Rust toolchain installed)
- [ ] Kotlin/Compose Android app — **not implemented** (no device, no Gradle CLI)

## Phase 4 — M02 Planner, M06 Memory, M04 Orchestrator

M02 planning, M06 project memory and M12 learning now have additive SQLite APIs and initial web workflows. Remaining planner dependency graphs, semantic memory and orchestration work are still open; see [ecosystem-workflows.md](ecosystem-workflows.md).

- Task decomposition and dependency graphs
- Project memory: notes, decisions, architecture records
- Agent registry and a single-at-a-time agent scheduler (respecting 16 GB RAM)
- Model/provider registry (M03) for local and remote models

## Phase 5 — M05 Quality, M07 Release, M12 Learning

- Test/lint execution with results attached to tasks
- Build and release artefacts, version stamping
- Learning plans linked to active projects

## Phase 6 — M08–M11 and remaining clients

- Opportunity intelligence, creator/account manager
- Personal command centre dashboard
- Reliability centre: health, recovery drills, security posture
- Tauri desktop shell and Android app, once the toolchains are in place

## Ordering rationale

Execution (Phase 3) came before intelligence (Phases 4–6) because the task
engine and audit trail must be proven against real work before more layers are
stacked on them. Clients come last because a stable API is cheaper to build
against than a moving one — which is why the web dashboard was built against the
finished M01 API rather than in parallel with it.

## Hard constraints carried through every phase

* ₹0 budget — no paid services, ever, including "free tier" dependencies that
  expire.
* Runs offline; network is optional and failure is a normal state.
* Nothing destructive without explicit approval.
* Single laptop, 16 GB RAM — one heavy workload at a time.
