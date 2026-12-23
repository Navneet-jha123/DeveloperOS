# Developer OS M01–M12 requirement matrix

Audit date: 2026-12-22. This matrix maps each requested capability to the
current implementation evidence and records the gaps. A module is complete
only when every row is verified; **no module currently meets that bar**.

**Status:** `VERIFIED` means implemented and exercised by an automated test;
`PARTIAL` means working source exists but the stated requirement is not fully
met; `MISSING` means no implementation was found; `BLOCKED` means a required
platform toolchain is absent. The latest full backend suite passed **479 tests,
0 failed, 1 warning** in 1,266.51 seconds using the existing project virtual
environment. Frontend lint and production build passed; the production bundle
contains 50 transformed modules. The HTTP dashboard smoke passed **95/95
checks**, including the current calendar, recovery, notifications, creator
schedule, and task flows. A read-only probe found the OpenCode service
unavailable, so permission API compatibility against the installed service is
not verified. Live opportunity-feed access and browser/visual verification also
remain pending. Remaining gaps are explicit.

## M01 — Remote OpenCode Controller

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| OpenCode connection management | PARTIAL | `opencode/adapter.py` discovers local `service.json`, uses Basic auth, and reports status; the request-scoped FastAPI dependency closes each HTTP client on success and error paths. The SSE monitor reconnects while executions are active; catalogue/session API calls have no persistent connection manager. `test_opencode_adapter.py`, `test_opencode_models_api.py`. |
| Session creation and management | PARTIAL | Sessions are created idempotently when a prompt is submitted; list/detail/messages/diff/active reads, authenticated idle-session rename, reversible archive/restore and archive-state filtering exist. Up to 200 explicit local history snapshots can be retained with bounded storage; deleting an upstream OpenCode session is not exposed. `test_opencode_adapter.py`, `test_opencode_session_controls.py`. |
| Prompt submission | VERIFIED | Authenticated, workspace-checked, approval-gated, idempotent execution route; `test_execution_api.py`, `test_security.py`. |
| Live output streaming | PARTIAL | A filtered OpenCode SSE connection wakes snapshot synchronization for matching active sessions; only authoritative assistant-text/status changes are stored and published to authenticated clients. `POST /executions/{id}/sync` and the five-second monitor remain fallback paths. Upstream events are not replayed or forwarded raw. |
| Execution monitoring | PARTIAL | A reconnecting SSE monitor watches active work while a bounded worker checks up to 16 in-flight sessions every 5 seconds, including runs with no open dashboard. Recognized terminal outcomes and missing sessions are persisted; there is no upstream event cursor/replay across disconnects. |
| Session history | PARTIAL | Owner-triggered snapshots accumulate the latest messages by upstream ID (200 messages / 2 MiB per capture; 8 MiB per session; 200 snapshots / 256 MiB total) and remain readable after upstream removal. Transcript content is omitted from audit/events. The API has no verified cursor/total, so snapshots are always labeled incomplete. Migration 39; covered by `test_opencode_session_controls.py` and the full suite. |
| Stop and cancellation controls | VERIFIED | Authenticated cancel sends OpenCode interrupt and records a terminal cancellation; covered in `test_execution_api.py`. |
| Error recovery | PARTIAL | Startup marks stranded work interrupted and does not auto-retry. The monitor retries transient failures on its next pass and marks 404/missing sessions interrupted; it does not replay missed OpenCode event deltas. |
| Remote control through authenticated clients | PARTIAL | Login, device pairing/revocation, authenticated REST/WebSocket and private-overlay guidance exist. No native clients or verified remote-device end-to-end run. |

## M02 — Developer Planner & Discovery

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Project idea discovery | PARTIAL | Authenticated local idea intake stores user-supplied problem, audience, proposed solution, source and evidence; no external discovery connector or invented results. `test_ideas_api.py`. |
| Project evaluation | PARTIAL | Append-only user-scored five-factor review computes an equal-weight summary and records rationale; no automatic evidence grading or research. `test_ideas_api.py`. |
| Requirements gathering | VERIFIED | Each plan has a fixed ten-question guide with four required answers; authenticated reads and replacements persist per-question answers, report completeness, preserve freeform plan requirements, and audit/event only counts. No model invents requirements. `test_ecosystem_api.py`, migration 37. |
| Technical feasibility analysis | PARTIAL | The structured review captures a user-entered feasibility rating tied to an idea revision; no automatic code, cost or integration analysis. `test_ideas_api.py`. |
| Architecture planning | PARTIAL | User-authored architecture field is persisted; no generated or validated architecture plan. |
| Roadmap generation | PARTIAL | `GET /plans/{id}/roadmap` derives deterministic dependency stages from saved task breakdowns and current task states, while preserving user-authored milestones. It does not invent dates or effort estimates; `test_ecosystem_api.py`. |
| Task breakdown | VERIFIED | Plan breakdown is validated, cycle-checked, and handed off idempotently to ordinary central tasks; `test_ecosystem_api.py`. |
| Dependency tracking | VERIFIED | Plan dependencies persist and block dispatch until prerequisites complete; tested in `test_ecosystem_api.py`. |
| Priority management | VERIFIED | Plan task priorities are validated, handed off, and stored by the task engine. |
| Progress monitoring | VERIFIED | `GET /plans/{id}/progress` derives completion and blockers from actual linked task records; the Planning page can refresh and display it. |

## M03 — AI Model & Provider Manager

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Provider configuration | MISSING | OpenCode remains the configuration authority and documents `/connect` for credential setup. Developer OS has no credential/config editing workflow; its catalogue API excludes provider settings, headers and credentials. See the [OpenCode provider guide](https://opencode.ai/docs/providers). |
| Model discovery | VERIFIED | Provider/model inventory is read live from OpenCode; malformed enabled flags, capabilities, limits and cost fields are rejected instead of coerced into usable metadata. `test_opencode_models_api.py`. |
| Model selection | VERIFIED | A validated enabled model can be selected for an idle session; tested in `test_opencode_models_api.py`. |
| Capability tracking | PARTIAL | Catalogue capabilities are returned when OpenCode reports them; unknown values remain unknown. |
| Context and output limits | PARTIAL | Catalogue limits are displayed when reported; absence is not inferred. |
| Provider health checks | MISSING | Catalogue connectivity is not an inference health probe; no inference request is sent. |
| Availability tracking | PARTIAL | OpenCode service health and provider `connected` metadata are shown; no verified per-model inference availability. |
| Usage and cost tracking | PARTIAL | Authenticated manual sync persists the latest per-session OpenCode cost/token snapshots, upserts by session to avoid duplicate cumulative accounting, and aggregates stored totals. Only allowlisted model/provider IDs and finite non-negative values are stored; no prompts, titles, workspace paths or credentials. `test_opencode_models_api.py`, migration 31. Sync is bounded to the newest requested session page; no per-message ledger or independently verified billing statement. |
| Model-to-task suitability | VERIFIED | Laptop-owner APIs persist task-type model profiles; direct execution and optional M04 workflow steps resolve an enabled connected preferred model, bind the selection to approval, select it before dispatch, and return it in execution history. `test_model_task_policies.py`. |
| Fallback selection | PARTIAL | An enabled connected fallback is selected when the preferred provider is disconnected or its model is unavailable; inference failures are not retried automatically. `test_model_task_policies.py`. |
| Local model support | PARTIAL | Local providers/models reported by OpenCode appear in its live catalogue; local inference is not independently tested here. |

## M04 — AI Agent Orchestrator

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Agent definitions | PARTIAL | Live visible OpenCode agents are discovered; Developer OS cannot define/manage independent agents. |
| Agent task assignment | PARTIAL | The chosen OpenCode profile is bound to approvals and execution history. No assignment scheduler. |
| Multi-agent workflows | VERIFIED | Authenticated workflow supports up to ten approval-gated steps with acyclic prerequisites; ready steps run sequentially in ordinal order within one shared OpenCode session. A step may optionally choose a configured M03 task model, bound by that step's approval; `test_execution_api.py`, `test_model_task_policies.py`. |
| Execution coordination | VERIFIED | One eligible workflow step runs at a time in a shared OpenCode session; atomic claims prevent duplicate dispatch, and `agent.max_concurrency` is enforced centrally for direct and workflow reservations. |
| Tool permissions | PARTIAL | Authenticated `GET /opencode/permissions` lists pending requests only for active Developer OS executions; reply permits one-time approval or rejection and disallows persistent `always` grants. Audit/events omit resource strings. OpenCode still owns permission rules, and Developer OS has no per-agent policy editor. `test_execution_api.py`, `test_opencode_adapter.py`. The upstream permission API is experimental. |
| Agent status tracking | PARTIAL | Workflow, approval and execution states are persisted; no independent agent heartbeat/health state. |
| Context sharing | VERIFIED | Sequential steps share the same OpenCode session. |
| Task dependencies | VERIFIED | M02 task dependencies and M04 workflow-step prerequisites are cycle-checked, persisted, and enforced before dispatch; migration 22 backfills existing workflows as chains, and omitted prerequisites preserve that behavior. |
| Failure handling | VERIFIED | Rejection/failure pauses a workflow and requires explicit retry; startup pauses stranded dispatch claims. |
| Approval checkpoints | VERIFIED | Every workflow prompt has a separate exact-parameter approval. |
| Execution history | VERIFIED | Attempts, approval IDs, execution IDs, outcomes and timestamps are persisted. |
| Conflict/autonomy controls | PARTIAL | Workflow dispatch is serialized and bounded; direct and workflow execution share an atomic 1–8 global limit configurable by the laptop owner; every prompt remains approval-gated. Pending OpenCode tool permissions can be reviewed and answered once or rejected; per-agent tool policy editing and agent heartbeats remain absent. |

## M05 — Testing & Quality Centre

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Test execution | PARTIAL | Fixed-profile backend pytest runner is owner-authenticated, capped at 20 minutes, and does not mark a live full-suite run stale before 25 minutes; arbitrary commands are not accepted. `test_quality_api.py`. |
| Test result collection | VERIFIED | Bounded run output, exit status and duration persist; `test_quality_api.py`. |
| Build verification | PARTIAL | Fixed frontend TypeScript/Vite build exists; backend/native builds are not integrated. |
| Static analysis | VERIFIED | Fixed backend quality runs parse all Python app/test files with the standard-library AST parser without importing or executing them; frontend Oxlint and TypeScript checks are also available. This covers syntax/lint checks, not security analysis. `scripts/check_backend_syntax.py`, `test_quality_api.py`. |
| Code quality checks | PARTIAL | Frontend lint and TypeScript checks; no cross-language quality policy. |
| Regression tracking | PARTIAL | Backend pytest runs now compare observed failure node IDs with the prior completed, observable suite and report introduced/resolved IDs. Syntax failures and interrupted/unavailable pytest output are not treated as a clean baseline; lint/build profiles remain status-only. `test_quality_api.py`. |
| Failure analysis | PARTIAL | Quality run records classify failed fixed profiles and expose up to 12 sanitized pytest/lint/build output lines; no root-cause inference or automated fix. `test_quality_api.py`. |
| Test history | VERIFIED | Authenticated bounded run history exists. |
| Quality reports | VERIFIED | Latest result per required profile is reported. |
| Release readiness checks | VERIFIED | Latest required local checks gate M07 packaging; `test_releases_api.py`. |

## M06 — Project Memory & Knowledge Base

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Project-specific memory | VERIFIED | Notes, decisions, architecture and references are project-scoped; `test_ecosystem_api.py`. |
| Documentation indexing | VERIFIED | Authenticated, bounded project-local UTF-8 documentation snapshots support safe re-indexing and detail reads; `test_documents_api.py`. |
| Decision history | VERIFIED | Migration 25 stores append-only project memory snapshots; create/edit/archive events are revisioned and paginated history plus version-2 project export are available. Legacy records receive an explicit baseline snapshot. `test_ecosystem_api.py`, `test_migrations.py`. |
| Codebase knowledge | PARTIAL | Bounded project-scoped indexing covers Python AST plus JavaScript/TypeScript, Go, Rust, Java and C# declarations, returning symbol metadata without source text. It does not build call graphs or use compiler-backed parsers. Migration 41 widens the stored language constraint without dropping existing files or symbols; covered by `test_code_index.py` and `test_migrations.py`. |
| Search | PARTIAL | Project-scoped SQLite FTS5 phrase search, source-symbol name/path search, and cross-module title/content search exist; no semantic index. |
| Context retrieval | PARTIAL | Direct and M04 workflow executions can explicitly attach same-project memory/documents or opt in to bounded lexical retrieval (up to eight prompt terms and three records per source). Resolved IDs and composed content hash are approval-bound and text is labeled untrusted; semantic search remains absent. `test_execution_api.py`. |
| Knowledge updates | VERIFIED | Create, update and archive operations exist. |
| Memory export and backup | VERIFIED | Selected-project JSON export includes archived entries and full immutable revision history; authenticated project import validates and restores into a destination project with ID remapping, append-only snapshots and digest-based idempotency. The authenticated M11 SQLite backup/restore flow also covers full database recovery. `test_ecosystem_api.py`, migration 36, `test_backup.py`. |
| Project isolation | VERIFIED | Project filter and scope tests verify unrelated project records are excluded. |

## M07 — Build & Release Manager

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Build configuration | PARTIAL | Laptop-owner CRUD stores named Vite targets inside configured workspace roots; release requests can select a saved target, and audit/events omit its path. Only Vite targets are supported. Migration 40; `test_releases_api.py`. |
| Build execution | PARTIAL | Owner-authenticated quality-gated release builds the default frontend or a selected configured Vite project into an isolated temporary stage; no backend or desktop package build. `test_releases_api.py`. |
| Build logs | PARTIAL | Bounded process output persists; no streamed build-log channel. |
| Artifact management | VERIFIED | Local ZIP artifacts, per-file manifest, digest and download are paired with configurable keep-last retention, a bounded preview/confirmation flow, stale-preview detection, and path checks that restrict deletion to the runtime releases directory. Pruning preserves release history metadata. `test_releases_api.py`. |
| Version management | PARTIAL | User-supplied unique version and release history exist; no version lineage/semver policy. |
| Release preparation | PARTIAL | Local packages accept bounded release notes, persist them with the release, and include them in the artifact manifest; external publication approvals are not integrated. `test_releases_api.py`, migration 34. |
| Validation | PARTIAL | Latest passing quality profiles are required; no artifact install/start validation. |
| Packaging | VERIFIED | Versioned frontend ZIP with per-file SHA-256 manifest and release notes is produced; `test_releases_api.py`. |
| Release history | VERIFIED | Local release state and artifact metadata persist. |
| Rollback planning | PARTIAL | Previous artifact is referenced for manual rollback; no apply/rollback workflow. External publishing is not implemented. |

## M08 — Opportunity Intelligence

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Discover relevant opportunities | PARTIAL | Authenticated `GET /opportunities/discover` explicitly refreshes the public Hack Club Hackathons upcoming-events feed, enforces source attribution, marks stale/unavailable connectivity and matches already-saved canonical URLs. It is one source and only hackathons; tests stub the HTTP boundary, so a live request from this backend environment remains unverified. `test_opportunity_discovery.py`. |
| Search internships/competitions/programs/projects | PARTIAL | Local title/location filtering is available for the live Hack Club hackathon feed. No broader internship, competition, program or project source catalogue exists. |
| Track deadlines | VERIFIED | User-entered dates can have linked M10 reminders; scheduling rejects dates after the recorded deadline, and the opportunity list shows reminder state. |
| Save opportunities | VERIFIED | Authenticated local opportunity records persist; `test_opportunities_api.py`. |
| Evaluate eligibility | PARTIAL | User-authored eligibility note; no rules-based or AI evaluation. |
| Rank relevance | PARTIAL | User-supplied relevance score is stored, not computed. |
| Avoid duplicates | VERIFIED | Canonical source links are deduplicated and tested. |
| Maintain application status | VERIFIED | Application lifecycle/status updates are persisted. |
| Generate preparation plans | PARTIAL | Opportunity can link to an M02 plan in the same project; no plan generation. |
| Use free sources without fabricating data | PARTIAL | The live feed is public and keyless; the response carries attribution and reports unavailable/stale status. Registration deadlines and eligibility remain null when absent at source. Other source categories are not connected. |

## M09 — Account & Creator Manager

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Manage connected creator accounts | PARTIAL | Credential-free account references only; no platform authentication. |
| Organize account information | VERIFIED | Platform, handle, profile URL and notes persist; `test_creator_api.py`. |
| Content planning and drafts | VERIFIED | Drafts and planned timestamps persist. |
| Publishing schedules | PARTIAL | A future planned time creates a durable M10 reminder for manual review; changing or clearing the time cancels/replaces it. This never publishes automatically and no platform connector exists. `test_creator_api.py`. |
| Local schedule reminders | VERIFIED | Reminder rows, due events and inbox notices are linked to creator content and delivered by the existing local worker; approval state remains unchanged. |
| Performance tracking | PARTIAL | Authenticated create/list APIs persist user-entered, timestamped followers/impressions/views/likes/comments/shares/clicks snapshots for an account and optional content item. Values are not fetched or inferred; no OAuth platform analytics connector or automatic sync. Migration 42; `test_creator_api.py`, `test_migrations.py`. |
| Platform integration status | MISSING | No connected-platform status because connectors are absent. |
| Permission management | PARTIAL | Exact content/destination approval exists; no platform OAuth scopes or permission lifecycle. |
| No plaintext account passwords | VERIFIED | Schema/API has no password field and does not accept credentials. |
| No external action without approval | PARTIAL | Exact publish approval request exists, but no external publishing action is implemented. |

## M10 — Personal Command Centre

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Unified dashboard | PARTIAL | Web Overview aggregates existing endpoints; it does not cover all module activity. |
| Central notifications | PARTIAL | Migrations 13/14/21/38 add an event-backed inbox with read/dismiss state and safe notices for approvals, executions, failed quality/release runs, failed/interrupted tasks (including startup recovery), paused agent workflows, due reminders, and resource threshold breach/recovery transitions. Runtime/release failure statuses are covered without raw messages. Broader activity coverage and OS push channels remain open. `test_notifications.py`. |
| Personal task overview | PARTIAL | Authenticated `GET /system/priorities/today` aggregates saved tasks across projects, separates failed/interrupted work for review, and includes explicitly dated active tasks, scheduled reminders due by local midnight, and scheduled calendar events overlapping the local day. It is read-only and bounded; generated priorities remain absent. |
| Project activity | VERIFIED | Event replay/WebSocket and activity UI exist; `test_events.py`. |
| System status | VERIFIED | Health/readiness/OpenCode status are available. |
| Calendar and planning | PARTIAL | Migration 26 adds authenticated local calendar records with project scoping, bounded range reads, edit/complete/cancel lifecycle, audit/events, a functional web route, and local-day Overview integration. No external calendar provider sync, recurrence, or OS notifications. `test_calendar_api.py`, `test_migrations.py`, `test_daily_priorities.py`. |
| Reminders | VERIFIED | Authenticated one-shot reminders persist in migration 14 and a 15-second local worker atomically delivers due events and inbox notices while the backend is running; the app lifespan worker, cancellation and migration are tested. External calendar sync, recurrence and OS push remain open. |
| Daily priorities | PARTIAL | Overview consumes a deterministic local-day projection ranked by saved task priority and actual reminder/task due times, with scheduled calendar events overlapping that day. Deadlines and event times are user-supplied and timezone-aware. No generated priorities. `test_daily_priorities.py`. |
| Cross-module search | VERIFIED | Authenticated bounded search covers active projects, central work, learning, opportunities, executions and indexed document title/path metadata; document body search stays project-scoped; `test_search_api.py`. |
| Central activity history | VERIFIED | Monotonic persisted event log supports replay and WebSocket delivery. |

## M11 — System Reliability, Security & Recovery

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Health monitoring | VERIFIED | Public liveness and database readiness endpoints; `test_health_and_database.py`. |
| Service monitoring | PARTIAL | Authenticated `GET /system/services` reports database integrity and live/failed/stopped state for the reminder, execution, OpenCode event and resource-monitor tasks. The OpenCode connection health remains separately available from `GET /opencode/status`; this endpoint does not supervise/restart workers or check all connectors. `test_health_and_database.py`. |
| Structured logs | VERIFIED | Configurable structured/rotating local application logs exist. |
| Error reporting | PARTIAL | Authenticated bounded `GET /system/errors` categorizes task/execution/quality/release/workflow failures without raw logs/messages/prompts; migrations 16–17 persist occurrence-scoped idempotent review acknowledgements with an unacknowledged filter, audit record and event. A retry's later failure reappears. Settings includes a functional recovery-review list. Acknowledgement is not retry/resolution; service-health history remains absent. |
| Database backups | VERIFIED | Local backup manifests and authenticated creation; `test_backup.py`. |
| Backup verification | VERIFIED | Manifest/hash and SQLite integrity verification are implemented and tested. |
| Restore workflows | VERIFIED | Owner/laptop-only restore requires explicit confirmation and verifies before replacement. |
| Recovery procedures | PARTIAL | Laptop-owner `POST /system/recovery/drill` requires explicit confirmation, creates a fresh local backup, checks live database integrity, proves the snapshot can be restored into a scratch database, and reports interrupted tasks, executions and paused workflows. It never replaces the live database or retries work. Broader service restart and recovery automation remain absent; `test_system_recovery_drill.py`. |
| Security audit | PARTIAL | Mutations write audit records; laptop-only `GET /system/audit` provides bounded filtered review of action metadata and omits stored details. Settings exposes recent entries only to laptop sessions. No security posture report or audit integrity signature. `test_system_audit.py`. |
| Permission management | PARTIAL | Owner/device tokens and route guards exist; no granular per-module policy editor. |
| Session management | PARTIAL | Authentication sessions expire/revoke; device listing/revocation exists. |
| Resource/storage monitoring | VERIFIED | Authenticated samples and a low-frequency background sampler persist bounded memory/disk/database/backup history (latest 1,000) with audit/event records. Laptop sessions can set optional 5–100% memory/disk thresholds; breach and recovery transitions use a 2-point hysteresis, persist with the sample, and create one inbox notice per transition. Missing readings do not clear state. Settings exposes the controls; paired devices cannot change them. `test_health_and_database.py`, `test_migrations.py`, migration 38. |
| Interrupted-operation recovery | VERIFIED | Startup marks in-flight tasks/executions interrupted and pauses stranded workflow claims; no automatic retry. |
| Never auto-restart interrupted/rejected work | VERIFIED | Reconciliation marks/pauses and requires explicit user retry; covered in task/execution/workflow tests. |

## M12 — Learning & Skill Development Manager

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| Skill tracking | PARTIAL | Skill records and user-selected level persist; `GET /learning/skills/{id}/progress` derives a transparent 0–5 suggestion from the latest saved score band without mutating the selected level. It does not infer mastery from independent objective evidence. `test_ecosystem_api.py`. |
| Learning roadmaps | PARTIAL | User-authored plans and ordered steps persist. |
| Personalized study plans | PARTIAL | Assessment scores now personalize SM-2 review intervals; plan objectives and practice steps remain user-authored and are not auto-generated. |
| Course/resource discovery | PARTIAL | Authenticated query/topic search now uses a small checked-in free-resource catalogue with source, evidence note and verification date. It works offline without provider calls; it is not a live feed and needs periodic manual freshness checks. `test_ecosystem_api.py`. |
| Practical exercises | VERIFIED | An offline authored exercise bank supports search, level/topic filters and recommendations against saved skill names, levels and latest assessment scores. Attaching an exercise persists its source ID on one plan step; retries return the existing step and the existing central-task handoff works. No generated work or progress is claimed. `test_ecosystem_api.py`, migration 43. |
| Project-based learning | VERIFIED | Project-scoped practice step creates one idempotently linked central task; `test_ecosystem_api.py`. |
| Progress tracking | PARTIAL | Authenticated plan and skill progress report step/evidence counts, latest score-derived level suggestion, revision state and next due date. Projections are read-only; skill level remains user-selected. `test_ecosystem_api.py`. |
| Revision scheduling | VERIFIED | Latest assessment scores map to documented recall quality and SM-2 ease/interval updates; assessment-linked revision snapshots, review state, reminder and event are written atomically. Retries are idempotent; stale evidence and overlapping open reviews are rejected. Covered by `test_ecosystem_api.py`; user must record fresh evidence and close a review before advancing. |
| Skill assessments | VERIFIED | Score/reflection history and completed-task evidence are scope-checked and persisted. |
| Learning history/free-resource prioritization | PARTIAL | The checked-in free catalogue is prioritized against actual saved skill names, levels and latest assessment scores, with optional project-plus-global scope. Evidence and matching skills are returned; empty skills produce no invented recommendations. Catalogue freshness is not dynamically checked. `test_ecosystem_api.py`. |

## Cross-module integrations

| Lifecycle connection | Status | Evidence and remaining work |
|---|---|---|
| M08 opportunity → M02 plan / M10 reminder | VERIFIED | User links a saved opportunity to a same-project plan and schedules/cancels linked M10 reminders; covered by `test_reminders.py`. Discovered events can be saved by canonical source URL, then linked; preparation-plan generation remains absent. |
| M02 plan → central tasks | VERIFIED | Idempotent handoff, priority/dependency metadata and dispatch gating are tested. |
| M02 selected idea → project plan | VERIFIED | Current evidence review and explicit selection gate one transactional, idempotent plan promotion; unique source link preserves provenance. `test_ideas_api.py`, `test_migrations.py`. |
| M06 memory/docs → execution context | VERIFIED | Explicit selection and opt-in lexical retrieval are project-scoped, composed into the execution prompt as untrusted text, and bound to the approval fingerprint and resolved IDs. |
| M03 model → M01/M04 execution | VERIFIED | Direct executions and optional M04 workflow-step policies resolve task types and bind the selected model to their approvals. Existing steps without a task type keep OpenCode's default. |
| M04 workflow → M01 execution | VERIFIED | Workflow dispatch uses the shared approval, execution and OpenCode session services. |
| M05 verification → M07 package | VERIFIED | Latest passing quality results gate local packaging. |
| M07 release → external publish/rollback | MISSING | No deployment or artifact rollback action. |
| M09 content → approval | PARTIAL | Exact content/destination approval is created; no external connector consumes it. |
| M09 schedule → M10 reminder | VERIFIED | Future creator schedules create linked local review reminders; migration 28 backfills eligible future legacy schedules, and rescheduling/clearing cancels or replaces a reminder transactionally. Delivery only adds an inbox/event notice. |
| M10 activity/search → modules | PARTIAL | Event history, bounded search, reminder delivery, local calendar events and persistent notification inbox are integrated; M12 revisions create/cancel linked reminders. External calendar sync remains absent. |
| M11 recovery → all workflows | PARTIAL | Tasks, executions and agent workflow claims recover; quality/release and all external integrations lack full recovery. |
| M12 exercise → plan → central tasks | VERIFIED | Skill-matched curated exercises attach idempotently to persisted learning steps with exercise provenance; project steps create one central task with event and persistent back-link. |
| Full DISCOVER → PLAN → EXECUTE → VERIFY → PUBLISH → LEARN path | MISSING | Individual local links exist, but discovery, context retrieval, verification attachment, publishing and evidence-driven learning do not form a complete path. |

## Clients, access, verification

| Area | Status | Evidence and remaining work |
|---|---|---|
| Web client/API integration | PARTIAL | React/TypeScript app has 17 functional routes, including local calendar create/edit/filter/complete/cancel, M11 service/resource/recovery API contracts, M02 roadmap/model policies, M05 test-node regression metadata, and M08 discovery/M09 metric contracts. Current frontend lint and production build pass; the dashboard HTTP smoke passed 95/95 checks against the current production bundle. Real-browser route, live discovery connectivity and visual review remain pending. |
| Windows desktop client | MISSING | No Tauri source/config in the repository. Current probe: `rustc` and `cargo` are not on PATH; no desktop source exists, so implementation and build verification remain. |
| Android client | MISSING | No Kotlin/Compose source or Android project. Current probe: Java 21 is installed; `gradle`, `adb`, and `kotlinc` are not on PATH. Native source and build verification remain. |
| Remote access | PARTIAL | Loopback default, authenticated device pairing and WebSocket replay exist; only private-overlay access is documented. No real remote device test was run. |
| Runtime data outside Dropbox | VERIFIED | Config defaults to `%LOCALAPPDATA%\DeveloperOS`; tests use isolated temp roots. |
| Final automated verification | PARTIAL | Current full backend suite: **479 passed, 0 failed, 1 Starlette/httpx deprecation warning in 1,266.51s** using the project venv. Frontend `npm run lint` passed; `npm run build` passed with 50 transformed modules and a 450.71 kB JavaScript bundle. The dashboard HTTP smoke passed **95/95** checks after the M04 typed API change. A read-only probe returned `permission_api=service_unavailable`, so live upstream compatibility remains unverified. These checks also do not establish live external-feed availability, browser rendering, WebSocket behavior, reduced-motion behavior, or visual correctness. |
| Browser/visual verification | PENDING | The existing browser verifier was interrupted after a screenshot-output override error, before route, console, responsive, or reduced-motion assertions completed. It overwrote the pre-existing runtime screenshot `screenshots/00-login.png`; the earlier contents are not available to restore from this run. No screenshot was inspected and no visual-perfection claim is made. OpenCode/user visual review remains pending. |

