# M01 Implementation Plan — Remote OpenCode Controller

Written after inspecting the Phase 1 baseline and the installed toolchain.
Baseline commit: `0e7ce4d`. Working tree was clean at inspection time.

## 1. Verified environment (7 Dec 2026)

| Item | Verified value |
|---|---|
| Python | 3.14.7, venv at `%LOCALAPPDATA%\DeveloperOS\venv` |
| Git | 2.56.0, clean tree, one commit |
| Node / npm | v22.23.2 / 10.9.8, registry reachable |
| OpenCode | **v2.4.4**, CLI at `%APPDATA%\npm\opencode.ps1` |
| OpenCode service | Running, `http://127.0.0.1:28894`, pid 16192 |
| Rust toolchain | **Not installed** (no `rustc`, `cargo`, `rustup`) |
| Android SDK | `%LOCALAPPDATA%\Android\Sdk`, platforms 36 + 37, build-tools 35/36, adb 37.0.1 |
| Android Studio | 262.9437.185.0-AI installed |
| Android devices attached | **None** (`adb devices` empty) |
| JDK | OpenJDK 21.0.12 (Microsoft) |
| Gradle CLI | Not on PATH (no Android project or wrapper in this checkout) |
| Tailscale / WireGuard | **Not installed** |
| Free disk | 213.3 GB |

## 2. OpenCode integration — what actually exists

I did not assume capabilities. I pulled the live OpenAPI document from the
running server and confirmed behaviour with real requests.

**Transport.** The service is plain HTTP on loopback, protected by
**HTTP Basic auth**: username `opencode`, password read from
`%LOCALAPPDATA%\..\.local\state\opencode\service.json` (`password` field).
The OpenAPI document declares `security: []` on every route, but raw requests
without the header return **401**. The CLI obtains the password from
`service.json` automatically. This is the supported auth path and the one the
adapter uses.

**Endpoints confirmed working with auth** (subset used by M01):

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/info` | Server identity, version, pid, urls |
| GET | `/api/agent` | Registered agents (build, general, explore, …) |
| GET | `/api/model` , `/api/model/default` | Available models |
| GET | `/api/project` | Projects |
| GET | `/api/session` | List sessions (cursor pagination) |
| POST | `/api/session` | Create session (accepts client `id` — retry-safe) |
| GET | `/api/session/{id}` | Session detail |
| GET | `/api/session/active` | Sessions currently running |
| POST | `/api/session/{id}/prompt` | Submit prompt (accepts `id` — retry-safe) |
| GET | `/api/session/{id}/message` | Message history |
| POST | `/api/session/{id}/interrupt` | Interrupt execution |
| GET | `/api/session/{id}/diff` | Turn diff |
| GET | `/api/session/{id}/permission` | Pending permission requests |
| POST | `/api/session/{id}/permission/{rid}/reply` | Reply: `once`/`always`/`reject` |
| GET | `/api/event` | SSE event stream (typed, streaming deltas) |
| GET | `/api/vcs/status`, `/api/vcs/diff` | Git status/diff |

**Both `session.create` and `session.prompt` accept a client-supplied ID and
return the original item on retry.** That is the natural idempotency mechanism
and M01 uses it rather than inventing one.

**SSE, not WebSocket.** OpenCode exposes events as Server-Sent Events. Developer
OS consumes SSE in the agent and re-publishes to clients over WebSockets with
its own monotonic sequence numbers.

**Not available / not used:** no documented arbitrary-shell endpoint is exposed
to Developer OS, `opencode api` is a thin client over the same HTTP API, and
`opencode pair --remote` would expose the server to the internet — deliberately
**not** used.

## 3. Reused from Phase 1

| Component | Reuse |
|---|---|
| `Database`, migrations, `PRAGMA user_version` | Unchanged; migration **3** is additive |
| `TaskEngine` + state machine | Extended, not replaced. Two new statuses required (below) |
| `task_events`, `audit_logs` | Reused; execution events attach to the same task |
| Error envelope | Unchanged shape; new `code`s added |
| `AppError` hierarchy | Extended |
| Test harness (`tmp_path` runtime root, restart simulation) | Reused |

### Task state machine change (documented before changing)

M01 needs two states the Phase 1 table does not have:

| New status | Why the existing states do not fit |
|---|---|
| `DISPATCHED` | Between `QUEUED` and `RUNNING`: the agent has accepted the prompt and OpenCode is working, but Developer OS has not yet received a step event. Without it, a prompt lost in transit is indistinguishable from one that is running. |
| `WAITING_FOR_DEVICE` | The laptop is offline/unreachable. `WAITING_FOR_NETWORK` describes the *executor* lacking network; this describes the *control channel* lacking the executor. Conflating them would make "laptop asleep" look like "task broken". |

Transitions added (all others unchanged):
`QUEUED → DISPATCHED`, `DISPATCHED → RUNNING`, `DISPATCHED → FAILED`,
`DISPATCHED → INTERRUPTED`, `DISPATCHED → QUEUED` (retry), and
`WAITING_FOR_DEVICE → QUEUED | CANCELLED | FAILED` from `CREATED`/`QUEUED`.

`INTERRUPTED` still requires an explicit human decision to resume.

## 4. Missing components to build

**Security (Phase 2 prerequisite, built first)**
- Users with `scrypt` password hashes (stdlib — no new dependency)
- Opaque session tokens, stored as SHA-256 hashes, with expiry and revocation
- Device pairing: short-lived single-use codes → per-device revocable tokens
- Login throttling (failed-attempt lockout)
- Permission/risk engine + approval lifecycle bound to an operation hash

**Reliability**
- Backup via `sqlite3.Connection.backup`, SHA-256 manifest, integrity check
- Restore with pre-restore safety copy and verification
- `BackupTarget` protocol; `LocalFolderTarget` + `DropboxFolderTarget`

**Execution**
- Laptop agent: queue (concurrency 1 by default), OpenCode adapter, SSE → DB
- Idempotency keys for prompt submission
- Execution records linking Developer OS task ↔ OpenCode session

**Delivery**
- REST + WebSocket with monotonic sequence + `since=` replay
- React + TypeScript dashboard (real API calls, no mock data)

## 5. Client architecture decision

One React SPA serves both the browser dashboard and the Tauri shell, consuming
the same REST/WebSocket API with a bearer token. No client-side business rules:
permissions are enforced server-side.

**Tauri status:** Rust is not installed. Installing a toolchain is a
multi-hundred-MB global install requiring approval, so desktop packaging is
**NOT IMPLEMENTED** and documented with exact steps.

**Android status:** SDK and Studio are present but **no device is attached**.
The app can be written and compiled in principle, but nothing can be verified
on hardware, and a Gradle/AGP download is large. Android is **NOT IMPLEMENTED**
this pass, with the API contract and connection steps documented so it can be
built against a stable, tested backend.

## 6. API design (all under `/api/v1`)

```
auth       POST /auth/login   POST /auth/refresh   POST /auth/logout
           GET  /auth/me
pairing    POST /pairing/code            (authenticated, laptop only)
           POST /pairing/redeem          (code → device token)
devices    GET  /devices   DELETE /devices/{id}   POST /devices/{id}/revoke
agent      GET  /agent/health   GET /agent/status
opencode   GET  /opencode/status  GET /opencode/sessions  POST /opencode/sessions
           GET  /opencode/sessions/{id}  GET /opencode/sessions/{id}/messages
           GET  /opencode/sessions/{id}/diff
executions POST /executions        (submit prompt; Idempotency-Key required)
           GET  /executions  GET /executions/{id}
           POST /executions/{id}/cancel
events     GET  /events?since=N    WS /ws/events?token=…&since=N
approvals  GET  /approvals  POST /approvals  POST /approvals/{id}/approve
           POST /approvals/{id}/reject  POST /approvals/{id}/cancel
backups    GET  /backups  POST /backups  POST /backups/{id}/verify
           POST /backups/{id}/restore
```

## 7. Testing strategy

* Unit: hashing, token lifecycle, risk classification, operation hashing,
  path validation, state machine additions.
* API: every endpoint's happy path, auth failure, permission denial,
  approval expiry, idempotent replay, revocation.
* Adapter: against a **fake OpenCode server** (a small ASGI app) so tests are
  deterministic and never touch the user's real sessions.
* Integration: agent ↔ adapter ↔ DB, restart reconciliation, WS replay.
* Backup: create → verify → restore → verify round trip.
* Real OpenCode: a single read-only smoke check (`/api/info`, session list)
  executed against the live service, recorded verbatim.

## 8. Stages

| Stage | Content | Verifiable here |
|---|---|---|
| A | Inspection + this plan | Yes |
| B | Auth, pairing, devices, permissions, approvals | Yes |
| C | Backup / restore / verify | Yes |
| D | Agent + OpenCode adapter | Yes |
| E | Sessions, prompts, events, cancel, diff | Yes |
| F | WebSocket + replay | Yes |
| G | React dashboard | Yes (build + API contract) |
| H | Tauri | **Blocked** — no Rust |
| I | Android | **Blocked** — no device, large SDK download |
| J | Integration, docs, commit | Yes |

## 9. Risks and limitations

| Risk | Handling |
|---|---|
| `service.json` password is plaintext on disk | Read at runtime, never logged, never stored in Developer OS DB |
| OpenCode service can be restarted and change port | Re-read `service.json` on each connect; report `unavailable` |
| SSE stream drops (poor Wi-Fi) | Reconnect with backoff; `/api/session/{id}/message` recovery |
| User prompt could exceed context | Reject > 32k chars with a clear error |
| Agent crash mid-execution | Task → `INTERRUPTED`; never auto-resumed |
| Real OpenCode runs cost money | Only local-service-free models are used; M01 never initiates paid calls |
| Backup restore destroys current DB | Pre-restore snapshot always taken first |

## 10. Explicitly out of scope

M02–M12 features (planner, memory, agents orchestration, releases, learning),
automatic Dropbox uploads, production publishing, and any paid service.

---

## 11. Status at completion of the build (8 Dec 2026)

This section is the honest ledger the project rules require. "Verified" means
the behaviour was executed, not reasoned about.

### Implemented and verified

| Area | Evidence |
|---|---|
| Password and token storage | scrypt + SHA-256; login, lockout and revocation proven by `test_auth_api.py` |
| Device pairing and revocation | Single-use codes, expiry, and a revoked token returning 401, proven end to end |
| Laptop-only guard | Pairing-code creation, device listing/revocation and DB restore refused from a device token (403) |
| Approval engine | Binding, expiry, rejection, single use, fingerprint mismatch and duplicate collapsing all covered by `test_approvals.py` |
| Approval-gated execution | 428 before approval, nothing dispatched on refusal, 201 after approval, no reuse — `test_execution_api.py` |
| Idempotent submission | Same `Idempotency-Key` returns the original with no second prompt (`test_execution_api.py`) |
| Path safety | Out-of-root workspace rejected with `PATH_NOT_ALLOWED` |
| OpenCode adapter | 17 tests against a fake over a real socket: Basic auth, 401 on wrong user, idempotent create/prompt, interrupt, unavailable |
| Event log and replay | Monotonic `seq`, REST `since` replay, WebSocket backlog then live push, survives restart — `test_events.py` |
| Backup, verify, restore | Round trip proving restored state, tampered file refused, safety copy written, DB still passes integrity after restore — `test_backup.py` |
| Frontend contract | 11 tests pinning every field the dashboard reads (`test_frontend_contract.py`) |
| Dashboard build | `npm run build` succeeds with TypeScript checking; 238 kB bundle |
| Live OpenCode read | Real service v2.4.4 at `127.0.0.1:28894` read via the adapter (sessions listed) |
| Real server smoke test | Uvicorn on a loopback port: login, pairing, revocation, backup create + verify over HTTP |
| Full suite | **241 tests, all passing** (`pytest tests/ -q`) |

### Implemented but not verified on the real target

| Item | Why not verified |
|---|---|
| Phone-to-laptop over a private network | No Tailscale/WireGuard installed; the API is ready but the transport was not exercised |
| Dashboard rendering in a real browser | Built and contract-tested against the API; not driven by a headless browser, so no screenshot proof |
| 8-hour idle stability | Not run long enough to claim |

### Not implemented

| Item | Reason |
|---|---|
| Tauri desktop shell | No Rust toolchain; a large global install needs approval |
| Kotlin/Compose Android app | No device attached, no Gradle CLI, large SDK download |

### Bugs found and fixed during this phase

These are recorded because they were real defects, not test noise:

1. `POST /backups` returned a different shape than `GET /backups` (`status` and
   `verified_at` were missing), so a dashboard rendering a freshly created
   backup showed `undefined`. Both now share one shape.
2. A paired device could mint pairing codes, list devices and revoke siblings —
   one compromised phone could have locked the owner out. Now laptop-only.
3. Execution rows were built with a column/value mismatch that only appeared
   once a real dispatch ran; caught by the end-to-end execution tests.
4. A backup test relied on two calls landing in the same wall-clock second and
   was flaky; it now freezes both the clock and the id generator.
