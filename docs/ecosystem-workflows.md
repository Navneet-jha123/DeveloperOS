# Local ecosystem workflows: M02, M03, M05, M06, M07, M08, M10, M11 and M12

This change adds the first usable, local-only project planning, project memory,
and learning workflows to the M01 dashboard. It does not use a model to invent
plans: plan content is entered by the user, and task handoff calls the existing
task engine.

## Implemented

- Schema migration 5 adds `project_plans`, `project_memory`, `learning_skills`,
  `learning_plans` and `learning_steps`; migration 6 adds `quality_runs`;
  migration 7 adds local release history; migration 8 adds source-tracked
  opportunities with M02 plan links; migration 9 adds creator references and
  content plans linked to approvals; migration 10 adds learning revision
  schedules and assessment history with optional links to completed tasks;
  migration 12 adds a unique index for links from learning practice steps into
  the central task engine (the nullable `task_id` column was already present in
  migration 5); migration 13 adds an event-backed notification inbox; migration
  14 adds durable one-shot reminders and widens the inbox category constraint;
  migration 15 links learning revisions to their reminders; migration 16 adds
  durable acknowledgement metadata for the system recovery feed; migration 17
  binds acknowledgements to a specific failure occurrence so a later retry
  failure reappears for review; migration 18 stores per-skill spaced-review
  state and assessment-linked review snapshots; migration 19 adds nullable,
  indexed UTC deadlines to central tasks, migration 20 adds opportunity links
  to reminders, migration 21 adds the task-failure notification category while
  preserving existing inbox rows, migration 22 persists validated M04
  workflow-step dependency ordinals while backfilling pre-existing workflows
  as their original ordered chains, and migration 23 adds project-scoped
  documentation snapshots; migration 24 adds a synchronized local FTS index,
  migration 25 adds append-only project-memory history, migration 26 adds local
  calendar event scheduling, migration 27 adds bounded system-resource sample
  history, migration 28 links creator schedule reminders and backfills future
  plans, and migration 29 adds bounded source-symbol metadata. Migrations remain
  append-only; migration 30 adds user-sourced idea records, revision-bound
  evidence reviews and a unique provenance link from promoted ideas to plans;
  migration 31 adds redacted, per-session OpenCode usage snapshots, migration 32
  adds task-specific model preferences plus the selected task type to execution
  history, and migration 33 adds optional model task types to workflow steps.
  Migration 34 adds backward-compatible bounded release-note persistence for M07;
  migration 35 adds optional per-step M06 memory/document context and opt-in
  lexical retrieval to M04 workflows; migration 36 adds idempotent project-memory
  import records with stable ID maps; migration 37 adds per-plan guided
  requirement answers.
- Authenticated project plan create/list/read/update endpoints are available at
  `/api/v1/projects/{project_id}/plans` and `/api/v1/plans/{plan_id}`.
- M02 plan requirements have a fixed ten-question guide at
  `GET /api/v1/plans/{plan_id}/requirements`; `PUT` replaces the saved answers
  for that plan. Four answers are required for `complete: true`; partial answers
  can be saved. The guide stores user text separately from freeform `requirements`
  and task breakdown data. Audit/event records contain only the answered count
  and completion flag; no model call or automatic requirement generation occurs.
- M02 captures locally supplied ideas and source/evidence notes at
  `/api/v1/ideas`. Five equal-weight ratings are user judgments with an
  append-only rationale and content-revision binding; a selected, current
  review can be promoted transactionally into one existing project plan.
  Promotion does not generate requirements, research or tasks. External idea
  discovery remains absent.
- M06 memory and documentation can be attached by explicit IDs or, when the
  caller opts in with `auto_context`, retrieved lexically from the selected
  project. Auto-retrieval is capped at three memory records and three indexed
  documents using at most eight prompt terms. All selected text is labeled
  untrusted reference data and bound by the approval's resolved IDs and composed
  prompt hash; cross-project, archived, duplicate and oversized selections are
  rejected.
- `/api/v1/plans/{plan_id}/handoff` creates ordinary project tasks from the
  saved task breakdown. Each breakdown item has a stable key, so repeating a
  completed handoff returns the same tasks. The task breakdown locks after the
  first handoff. Task priorities and a cycle-checked dependency graph are stored
  in task metadata, and the task engine blocks dispatch until each prerequisite
  plan task is completed.

- M05 provides authenticated fixed-profile backend AST parsing and pytest,
  frontend lint and a TypeScript/Vite production build. The AST check parses app
  and test sources without importing or executing them. It persists bounded
  results, audits each run, publishes activity events, limits concurrent runs
  and writes build files to the runtime temp folder. It does not accept arbitrary
  shell commands. Run records include bounded profile-specific findings copied
  from already-redacted check output; no inferred root cause or automated fix is
  presented.
- `GET /api/v1/quality/report` reports release readiness only when the latest
  recorded result for every fixed check profile is `PASSED`. Missing or failed
  checks keep readiness false; this report does not publish a release.
- M07 exposes an owner-authenticated fixed frontend build at `/api/v1/releases`.
  It requires current passing results for the three local quality profiles,
  writes a versioned ZIP and per-file manifest under the runtime releases
  directory, persists the package hash/history and provides authenticated local
  downloads. It stores a prior package reference for manual rollback planning;
  it does not publish or deploy artifacts.
- M08 stores only user-provided opportunity listings. Canonical source URLs are
  deduplicated; eligibility, deadline, relevance and application state are
  explicitly user-managed. An opportunity can link to an M02 plan only within
  the same selected project. A user can schedule an M10 reminder on or before
  its recorded deadline; the opportunity list shows the latest reminder state,
  and deleting an opportunity leaves its reminder intact but unlinked. There is
  no external discovery/feed connector, so this module never presents invented
  listings as discovered results.
- M09 stores platform labels, public profile references, content drafts and
  planned times without credential fields. A future planned time links to a
  durable M10 reminder; the local reminder worker posts a review notification,
  and rescheduling or clearing the time cancels/replaces that reminder in the
  same database transaction. Migration 28 backfills future schedules that were
  already saved before the upgrade, while past plans remain unchanged. A
  publish review creates a shared, parameter-bound `content.publish` approval.
  Approving that record authorizes
  only the exact review; there is no platform connector or automatic post action.
- M04 reads the real workspace agent catalogue from OpenCode. Selectable
  primary/all agents are bound into the prompt approval and assigned to the
  session after approval. A workflow may contain up to ten prompts with an
  acyclic `depends_on` graph; omitted dependencies preserve the legacy ordered
  chain, and independent ready steps are selected by ordinal. Each step
  requires its own approval and runs sequentially in the same OpenCode session,
  so later agents receive that session's conversation context. Failed or
  rejected steps pause and require explicit retry. OpenCode remains the tool
  permission authority; independent agent assignment scheduling remains open.
  SQLite dispatch
  claims prevent duplicate workflow-step submissions; startup reconciliation
  pauses a claim that was stranded before an execution could be reserved.
  The shared execution engine enforces `agent.max_concurrency` inside its
  SQLite reservation transaction for both direct prompts and workflow steps;
  routes preflight the same capacity before creating or consuming approvals.
  Saturated workflows remain ready for retry, and direct requests return
  `409 AGENT_AT_CAPACITY` without adding an approval or execution. The laptop
  owner can read/update the bounded 1–8 setting through `/api/v1/agent/settings`;
  paired-device sessions can read but cannot change it.
- While executions are active, a reconnecting OpenCode SSE monitor uses
  `session.status`, `message.updated` and `message.part.updated` as wake-ups for
  the matching execution only. It stores authoritative assistant-text/status
  snapshots and publishes the existing durable execution events; raw upstream
  payloads are not forwarded. The bounded five-second monitor still reconciles
  up to 16 sessions as a recovery path when SSE disconnects or events are
  missed. Neither monitor replays an upstream cursor or resubmits a prompt.
  Concurrent completion reconciliation uses a conditional state update so only
  one completion event is recorded.
- Authenticated `GET /api/v1/system/resources` returns current physical memory,
  volume usage and Developer OS database/WAL/backup sizes without persistence.
  Settings explicitly saves a resource sample through `POST
  /api/v1/system/resources/samples`; the latest 1,000 measurements are retained
  and paged through `GET` on the same collection. Each saved sample has an audit
  record and replayable event, and responses omit filesystem paths and actor IDs.
  A low-frequency background sampler records every 15 minutes while the
  backend is running. Migration 38 adds optional laptop-configured memory and
  disk thresholds; crossing into breach or recovering through a two-point
  hysteresis band emits one audited event-backed inbox notice. A missing metric
  reading leaves its prior state intact. No external service is involved.
- Laptop-only `GET /api/v1/system/audit` provides bounded, filtered review of
  audit metadata while omitting stored details. Paired-device sessions cannot
  query it; Settings shows the recent entries only on a laptop session.
- Project memory create, search/list, update, read and soft archive endpoints
  live under `/api/v1/projects/{project_id}/memory` and `/api/v1/memory/{id}`.
  Memory is scoped by project and archived records are hidden by default.
- M06 exposes authenticated document indexing/list/search/detail routes under
  `/api/v1/projects/{project_id}/documents`. Scans run only when explicitly
  requested, remain within configured workspace roots and accept bounded UTF-8
  documentation files only; generated, hidden, credential and link paths are
  skipped. Indexing stores relative paths in API responses, persists local
  snapshots in SQLite, and does not delete snapshots when source files vanish.
  Migration 24 adds a local SQLite FTS5 phrase index with transactional
  insert/update/delete synchronization and a backfill of existing snapshots.
  The direct-execution and workflow APIs can include explicitly selected
  same-project document IDs or opt-in, bounded lexical matches in an
  approval-bound, untrusted context
  alongside project memory. Code source
  symbol indexing is available through migration 29 and the authenticated
  `/api/v1/projects/{id}/code-index` API. It stores bounded Python and
  JavaScript/TypeScript symbol metadata only; no source text or absolute paths
  are returned. Semantic retrieval, additional source languages and
  workflow-agent context remains lexical and opt-in, but is now available per
  M04 step. Every step approval binds its resolved record IDs and composed
  prompt hash; context text is marked as untrusted reference data.
- `GET /api/v1/projects/{project_id}/memory/export` produces a portable JSON
  version-2 export for only the selected project. It retains archive markers,
  includes archived entries, and adds the append-only revision history.
  `POST /api/v1/projects/{project_id}/memory/import` validates the complete
  entry/history graph, remaps memory IDs to the destination project and imports
  atomically. Repeating the same import into the same project returns the saved
  ID map without duplicating records. Import is capped at 1,000 entries, 2,000
  revisions and 32 MiB; source actor labels and timestamps are preserved as
  history data, while audit/event records include counts only. Migration 36
  stores import digests and stable ID maps.
- Learning skill and plan endpoints live under `/api/v1/learning/skills` and
  `/api/v1/learning/plans`; plans support ordered steps and completion tracking.
  Project-scoped skills cannot be linked into a different project scope.
- Learning plan detail now includes an evidence-based progress roll-up, with a
  separate `GET /api/v1/learning/plans/{id}/progress` contract for step
  completion counts, assessment evidence/latest score, and revision counts/next
  due date. It is a read-only projection and does not set mastery or plan status.
- `GET /api/v1/learning/skills/{id}/progress` reports assessment and completed-
  task evidence, review counts, and a level suggestion from the latest 0–100
  score using the existing 0–5 assessment bands. It is read-only; the saved
  user-selected level is not overwritten.
- M12 exposes authenticated `GET /api/v1/learning/resources` over a compact,
  checked-in index of free learning resources. Search and topic filters run
  locally; there are no provider API calls, credentials, or paid dependencies.
  Every result records the basis for its free-access label and check date. This
  static catalogue is not a live feed, so provider access may change after the
  recorded date. Practice steps still accept user-supplied resource URLs,
  create dated revision reminders, and store score/reflection assessments.
  Assessments may reference only completed central tasks and obey skill/plan
  project scope. The saved skill level remains user-managed; its evidence-based
  suggestion is separate.
- `POST /api/v1/learning/assessments/{id}/schedule-review` maps the latest
  assessment score to an explicit recall quality (0–5) and applies the SM-2
  ease/interval update. The revision snapshot, per-skill schedule state,
  reminder and replayable event commit together. Retrying the same assessment
  returns the original revision; stale assessments and overlapping open
  reviews are rejected. Users close a review before advancing the same skill's
  schedule. See the API reference for score bands and interval rules.
- Project-scoped learning steps can be explicitly handed to the central task
  engine. The task and back-link are committed atomically, appear in task
  history, and retries return the same task. Personal plans remain task-free
  until they are assigned a project scope.
- The web dashboard includes a Planning & Memory route and an operational
  Learning page. Both use the real authenticated API and show request failures.
- M10 cross-module search is available at authenticated `GET /api/v1/search`.
  It searches active projects, non-terminal tasks/plans/learning, unarchived
  memory, execution task titles, and indexed document titles/relative paths;
  document body search remains project-scoped to avoid a full database scan on
  every command-palette keystroke. Results expose bounded display fields only.
  The command palette uses this endpoint after a short typing debounce and
  routes selected results to the matching module. Search failures are shown as
  unavailable rather than as empty successful results.
- M10 reminders are authenticated local schedules at `/api/v1/reminders`.
  While the backend runs, a 15-second worker atomically changes each due
  reminder to `DELIVERED`, appends a replayable `reminder.due` event, and creates
  an unread inbox notification. Cancellation is idempotent, and restart does not
  lose schedules. Delivery is not possible while the machine/backend is stopped.
  Authenticated `/api/v1/calendar/events` endpoints store, list, edit, complete,
  and cancel local events; times are normalized to UTC, optionally scoped to
  active projects, and included in the local-day priority projection. There is
  no cloud provider sync, recurrence, or OS push.
- M10 task failures and startup-interrupted tasks append a safe event and
  persistent inbox notice atomically with the task state change. The notice
  contains no task error text; details remain on the authenticated task record.
- The Overview calls authenticated `GET /api/v1/system/priorities/today` for a
  bounded read-only local-day view. It separates failed/interrupted tasks for
  review, orders remaining work by saved task priority, and includes active
  tasks with explicit user deadlines, scheduled reminders due by local midnight,
  and scheduled events overlapping the local day. Task deadlines require an
  offset, are normalized to UTC, can be
  changed or cleared in Tasks, and are never inferred by the app.
- M12 future review dates create a linked M10 reminder for 09:00 in the laptop's
  local time zone in the same SQLite transaction as the revision and event.
  Completing or skipping that revision atomically cancels its scheduled reminder;
  a reminder already delivered keeps its inbox record. Past dates remain revision
  records without a newly scheduled reminder.

## M03 provider/model integration

The authenticated dashboard reads the current local OpenCode provider/model
catalogue and switches a session to a validated enabled model. Laptop-owner
sessions can save task-type policies with preferred and optional fallback
models. Direct executions resolve those against OpenCode's live connectivity
and enabled-model metadata, bind the selected model in the approval, and apply
it before sending the prompt. A fallback covers a disconnected provider or
disabled/missing catalogue entry; inference failures are not automatically
retried on another model. Policies only return whitelisted model references,
never provider settings, headers or credential values. M04 workflow steps can
also name a task type; each step resolves and binds its selected model to its
own approval before using the shared session.
`POST /api/v1/opencode/usage/sync?limit=50` imports the latest bounded page of
OpenCode cumulative session usage into one upserted local snapshot per session;
`GET /api/v1/opencode/usage` provides paginated records and local aggregate
totals. Synchronization emits an activity event and audit record. Catalogue
presence is not presented as an inference health check. Provider setup and live
inference probes remain open; the totals are not a per-message or independently
verified billing ledger.

## Deliberate limits

- Planner output and idea evidence are user-authored, not AI-generated; no false AI completion is presented. Task priorities and a cycle-checked dependency graph are stored and carried into handoff metadata; the task engine gates dispatch on prerequisite completion. `GET /plans/{id}/progress` reports a roll-up from actual linked task records and dependency states. Idea reviews provide explicit user-scored criteria; external discovery and automated feasibility analysis remain unimplemented.
- Context retrieval is opt-in lexical matching against same-project memory and
  indexed documents, not semantic retrieval; workflow agents do not yet receive
  the selected context automatically.
- General reminders persist and deliver while the local backend runs. Calendar
  records are local-only; external provider sync, recurring schedules, and OS
  push notifications are not implemented.
- Learning steps can be completed and explicitly handed to the central task
  engine; the task ID is linked atomically and a retry returns the same task.
  Skill level remains user-managed and is not calculated from assessment
  evidence.
- Sequential repeated plan handoff is idempotent. Simultaneous requests from
  separate processes have not been integration-tested in this environment.
- M03 reads the live OpenCode provider/model catalogue, switches an existing
  idle session after validating the selected model, and can manually sync bounded
  per-session usage snapshots. Task-type policies select an enabled connected
  preferred model or configured fallback before dispatch, including optional
  per-step policies in M04. Provider config, live inference probes, and
  inference-failure retries remain open.
- Every module remains partial against the full supplied acceptance criteria.
  The requirement-level matrix is in `module-status.md`. Tauri and Android
  source/toolchain status is listed there.

## Verification in this environment

- Frontend lint: passed.
- TypeScript check and Vite production build: passed, with output directed to a
  temporary workspace folder to avoid clearing the repository's pre-existing
  `frontend/dist` files.
- Migration 5 SQL: all 11 statements executed against an isolated in-memory
  SQLite schema; Python AST parsing passed for the implementation and test
  files.
- M12 service/API/migration and protected-route tests: 54 passed, 0 failed,
  1 Starlette/httpx deprecation warning in 42.84s.
- M01 reconciliation and duplicate-completion focused checks after app-scoped
  event-broker wiring: 3 passed, 29 deselected, 1 Starlette/httpx deprecation
  warning in 5.60s.
- Task API, daily priorities and migration checks after adding user-supplied
  UTC task deadlines: 46 passed, 0 failed, 1 Starlette/httpx deprecation
  warning in 49.55s.
- M12 plan-progress, M10 daily-priority and frontend-contract checks after the
  progress roll-up: 16 passed, 0 failed, 1 Starlette/httpx deprecation warning
  in 25.95s.
- Full backend regression suite through migration 36, including M06 project-memory
  import/export, M03 task-model policies, M04 workflow execution, M05 run
  comparisons, M06 memory history/document search/source-symbol index, M24
  document search, M26 calendar APIs, M27 resource history, M28 creator
  reminders, M29 code-index persistence, M30 idea review/promotion, laptop-only
  audit review, M03 usage snapshots, the M01 SSE monitor and M06 opt-in context
  retrieval, plus M01 authenticated session rename and reversible archive/restore
  and the M05 full-suite timeout/stale-run handling:
  **435 passed, 0 failed, 1 Starlette/httpx deprecation warning in 733.51s**.
- Previous full backend suite, including migration 37 guided requirements and
  the M12 offline free-resource catalogue: **439 passed, 0 failed, 1
  Starlette/httpx deprecation warning in 679.52s**.
- Latest complete backend suite through migration 40, including bounded local
  OpenCode history and configured Vite release targets: **449 passed, 0 failed,
  1 Starlette/httpx deprecation warning in 900.68s**. Focused M01/M07,
  migration, and frontend-contract checks passed **53 tests in 75.19s**, with
  the same warning.
- Focused release, retention, migration and frontend-contract checks after
  adding confirmed artifact pruning: **56 passed, 0 failed, 1 Starlette/httpx
  deprecation warning in 113.42s**. Retention tests verify stale-preview
  rejection, an explicit confirmation requirement, and confinement to the
  runtime releases folder.
- After adding saved-skill-based M12 resource recommendations, focused
  ecosystem, release, migration and frontend-contract checks passed **83 tests,
  0 failed, 1 Starlette/httpx deprecation warning in 166.28s**. Project scope,
  latest saved score, empty evidence, retention preview confirmation and local
  build-target behavior are covered.
- AST-only backend syntax check parsed **144 Python files**. Frontend lint,
  TypeScript checking, and isolated Vite production build passed with **50
  modules transformed** after the M07 retention and M12 recommendation API
  contracts. The latest dashboard HTTP smoke remains **94/94** from before
  these new endpoints; the backend routes are covered by pytest.
- Previous complete backend suite through migration 38, including resource
  alert persistence and the system notification category: **443 passed, 0
  failed, 1 Starlette/httpx deprecation warning in 776.34s**.
- Migration 38 resource-threshold schema, notification constraint rebuild,
  notification preservation and resource-alert regression checks: **55 passed,
  0 failed, 1 Starlette/httpx deprecation warning in 83.10s**. The focused
  resource-monitor API checks after strengthening re-breach and authentication
  assertions passed **17/17**, with the same warning.
- Focused M12 learning-resource API and frontend-contract checks:
  **37 passed, 0 failed, 1 Starlette/httpx deprecation warning in 102.16s**.
- The AST-only backend syntax checker parsed **141 Python files**. Frontend lint
  passed; the latest TypeScript/Vite build passed with **50 modules transformed**.
- M05 AST syntax check, fixed-runner timeout and stale-run tests:
  **9 passed, 0 failed, 1 Starlette/httpx deprecation warning in 21.90s**.
  The checker parsed 139 Python files without importing or executing them.
- Focused M06 ecosystem API, migration and frontend contract checks through
  migration 36: **65 passed, 0 failed, 1 Starlette/httpx deprecation warning
  in 167.66s**. The final legacy-v2 import compatibility cases passed **2/2**.
- Focused M01 session controls, OpenCode adapter, and model API checks:
  **42 passed, 0 failed, 1 Starlette/httpx deprecation warning in 43.20s**.
  Fake OpenCode PATCH requests respond with the documented `204`, verifying the
  adapter's follow-up read for session rename and archive-state filtering.
- Focused M03/M04 policy CRUD, model resolution, approval binding, workflow
  dispatch, and migration checks before workflow context: **45 passed, 0 failed,
  1 Starlette/httpx deprecation warning in 102.05s**.
- Focused M07 release packaging and migration checks through migration 34:
  **35 passed, 0 failed, 1 Starlette/httpx deprecation warning in 25.12s**.
  This includes existing release-row migration, release-note persistence in the
  response and ZIP manifest, bounded input validation, and audit/event redaction.
- Focused execution, model-policy, workflow and migration checks through
  migration 35: **78 passed, 0 failed, 1 Starlette/httpx deprecation warning
  in 195.52s**. This includes explicit/automatic M04 workflow context, project
  isolation, and prompt-hash approval binding.
- Focused M11 health/resource checks after adding the background sampler:
  **14 passed, 0 failed, 1 Starlette/httpx deprecation warning in 23.02s**.
- After request-scoped adapter cleanup and SSE synchronization, focused
  OpenCode adapter/model/execution tests: **70 passed, 0 failed, 1
  Starlette/httpx deprecation warning in 140.59s**. Coverage includes async
  SSE parsing, event-to-session matching, output/status reconciliation and
  client cleanup on successful and failing route responses.
- Focused health/resource-history, migration, and frontend-contract checks:
  **49 passed, 0 failed**. Focused owner-only audit and frontend-contract checks:
  **14 passed, 0 failed**. Both runs reported the same deprecation warning.
  Coverage includes authenticated sampling, audited/event-backed persistence,
  the 1,000-row cap, and audit redaction/device denial.
- Frontend lint passed for `src` and `vite.config.ts`. The latest TypeScript
  check and Vite production build passed with **50 modules transformed**; output
  went to a unique temporary folder, leaving the existing `frontend/dist`
  untouched.
- Earlier dashboard HTTP smoke against the production bundle and isolated
  runtime: **90 checks passed**, including resource sample/history reads, audit
  metadata review, local calendar create/list/edit/complete/cancel, documentation
  indexing/search/detail, the Overview event feed, and idea capture, evidence
  review, selection, transactional plan promotion and idempotent retry, plus an
  approval-gated execution. The smoke starts a local fake OpenCode service so it
  never discovers or calls the user's installed OpenCode instance. This verifies
  HTTP contracts, not rendered React behavior.
- After adding the M11 resource-alert settings contract, the dashboard HTTP
  smoke passed **94 checks**, including authenticated threshold reads, partial
  updates and disabling both metrics.
- The existing browser verifier was made repo-local and attempted with Chrome
  and Edge. Chrome did not expose its DevTools endpoint; Edge connected but its
  `Page.navigate` command timed out. No browser route, console, responsive or
  reduced-motion assertions completed. Visual review remains manual; screenshots
  were not inspected.
