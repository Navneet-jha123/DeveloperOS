# API reference

Base URL: `http://127.0.0.1:8000/api/v1`

Interactive documentation: <http://127.0.0.1:8000/docs>

## Conventions

**Timestamps** are ISO-8601 UTC with milliseconds, e.g.
`2026-12-06T14:30:00.000+00:00`.

**Pagination** uses `limit` (1–200, default 50) and `offset` (≥ 0). List
responses are wrapped:

```json
{"items": [...], "total": 42, "limit": 50, "offset": 0}
```

**Errors** always use one envelope:

```json
{
  "error": {
    "code": "INVALID_TRANSITION",
    "message": "Cannot move task from CREATED to COMPLETED",
    "details": {"from": "CREATED", "to": "COMPLETED", "allowed": ["QUEUED", "PLANNING"]}
  }
}
```

| HTTP | `code` | Meaning |
|---|---|---|
| 400 | `IDEMPOTENCY_KEY_REQUIRED` | `Idempotency-Key` header missing |
| 400 | `PATH_NOT_ALLOWED` | Workspace path outside an approved root |
| 400 | `CONFIRMATION_REQUIRED` | Restore called without `{"confirm": "RESTORE"}` |
| 401 | `INVALID_CREDENTIALS` | Wrong username or password (same code for both) |
| 401 | `UNAUTHENTICATED` | Missing, malformed or revoked token |
| 403 | `FORBIDDEN` | Authenticated but not allowed |
| 403 | `DEVICE_SESSION_FORBIDDEN` | Laptop-only action attempted from a paired device |
| 404 | `PROJECT_NOT_FOUND`, `TASK_NOT_FOUND`, `APPROVAL_NOT_FOUND`, `BACKUP_NOT_FOUND` | Entity missing |
| 404 | `CALENDAR_EVENT_NOT_FOUND` | Calendar event missing |
| 404 | `IDEA_NOT_FOUND` | Project idea missing |
| 404 | `ROUTE_NOT_FOUND` | No such endpoint |
| 405 | `METHOD_NOT_ALLOWED` | Wrong verb |
| 409 | `INVALID_TRANSITION` | Illegal status change |
| 409 | `APPROVAL_EXPIRED` / `APPROVAL_NOT_USABLE` | Approval cannot authorise this run |
| 409 | `PROJECT_ARCHIVED`, `PROJECT_ALREADY_ARCHIVED`, `PROJECT_HAS_ACTIVE_TASKS` | Project is read-only or busy |
| 409 | `TASK_ALREADY_CANCELLED`, `TASK_READ_ONLY` | Task is finished |
| 409 | `CALENDAR_EVENT_TERMINAL` | Calendar event is already closed |
| 409 | `IDEA_CLOSED`, `IDEA_REVIEW_REQUIRED`, `IDEA_NOT_SELECTED`, `IDEA_PROJECT_MISMATCH`, `IDEA_PLAN_EXISTS` | Idea lifecycle or promotion conflict |
| 409 | `CONFLICT` | Generic state conflict (e.g. double cancel) |
| 422 | `VALIDATION_ERROR` | Bad input; `details` lists offending fields |
| 422 | `CALENDAR_RANGE_INVALID` | Calendar range or event times are invalid |
| 422 | `IDEA_FIELD_INVALID`, `IDEA_PLAN_INVALID` | Invalid idea content or plan promotion fields |
| 423 | `ACCOUNT_LOCKED` | Too many failed logins |
| 428 | `APPROVAL_REQUIRED` | Operation needs an approval first; `details` carries `approval_id` |
| 500 | `INTERNAL_ERROR` | Unexpected failure (no internals leaked) |
| 503 | `OPENCODE_UNAVAILABLE` | The local OpenCode service is not reachable |

---

## Project ideas

Idea capture is user-sourced and local. The API does not fetch source URLs or
claim automatic discovery. URL query strings and fragments are removed before
storage to avoid retaining common tracking or token parameters.

- `POST /ideas` captures a problem, intended users, proposed solution, evidence
  notes and optional active project/source URL.
- `GET /ideas?project_id=<id>&status=CAPTURED&limit=50&offset=0` lists ideas;
  `GET /ideas/{idea_id}` includes append-only review history.
- `PATCH /ideas/{idea_id}` edits an open idea. Content edits increment its
  revision, return it to `CAPTURED`, and make earlier reviews non-current.
- `POST /ideas/{idea_id}/reviews` stores five user ratings from 0–5:
  problem clarity, user evidence, technical feasibility, resource fit and
  differentiation. The reported percentage is the equal-weight sum multiplied
  by four; it is a summary of user input, not an AI or evidence-quality claim.
- `POST /ideas/{idea_id}/decision` records `SELECTED`, `REJECTED` or
  `ARCHIVED`. Selection/rejection requires a review of the current idea
  revision.

## Recovery drill

`POST /system/recovery/drill` is a laptop-owner action. Send
`{"confirm":"RUN DRILL"}` to create a local SQLite snapshot, check database
integrity, and verify that the snapshot can be restored into a scratch database.
The response includes the backup ID, actual verification results, and counts of
interrupted tasks, executions, and paused workflows. The drill never replaces
the live database or retries work. Any reported interrupted item must be
reviewed and retried manually.
- `POST /ideas/{idea_id}/promote` requires a selected idea and active project.
  In one transaction it creates a draft plan linked by `source_idea_id` and
  marks the idea promoted. Repeating promotion returns the existing plan ID.
  Title, objective, requirements, architecture and milestones may be supplied
  by the user; defaults copy the captured title and proposed solution/problem.

Review snapshots, decisions, mutations and promotions are audited and emit
events. Rejected, archived and promoted ideas are closed to edits. All routes
require authentication; project-scoped ideas can only promote into their own
project.

---

## System

### `GET /health`

Liveness only; does not touch the database.

```json
{"status": "ok", "app": "Developer OS", "version": "0.1.0", "environment": "local"}
```

### `GET /health/ready`

Checks the database file, schema version and integrity.

```json
{
  "status": "ok",
  "database": {
    "path": "C:\\Users\\YourName\\AppData\\Local\\DeveloperOS\\data\\developer_os.db",
    "exists": true,
    "schema_version": 4,
    "integrity": "ok"
  },
  "version": "0.1.0"
}
```

`status` becomes `degraded` if `integrity` is not `ok`.

### `GET /system/services`

Authenticated point-in-time status for the local database and the four
background tasks started by this backend process (reminder scheduler,
execution monitor, OpenCode event monitor, and resource monitor). Each worker
reports `RUNNING`, `STOPPED`, or `FAILED`; the response omits exception text,
filesystem paths, and credentials. This confirms task liveness only, not that
an external provider is healthy. OpenCode connection health is reported
separately by `GET /opencode/status`. The overall status is `DEGRADED` if the
database check fails or any worker is absent or no longer running.

### Resource snapshots and history

`GET /system/resources` returns the current authenticated memory and storage
snapshot without persisting it. While the backend is running, a background
monitor records a sample every 15 minutes after its initial delay. Settings can
also explicitly record a sample with
`POST /system/resources/samples`; this writes an audit record and replayable
event and retains at most the newest 1,000 samples.
`GET /system/resources/samples?limit=50` returns the newest samples first, with a
maximum page size of 200 and `total_count`/`truncated` metadata. Stored fields
contain byte counts and percentages only; filesystem paths and actor IDs are
not returned. Retention is capped at 1,000 samples. Threshold checks run with
each saved sample and do not increase the sampling cadence.

`GET /system/resources/thresholds` returns configured memory and volume-use
percentages plus the last sampled state. No thresholds are enabled by default.
Laptop sessions can partially update them with `PATCH`:

```json
{"memory_used_percent": 85, "disk_used_percent": 92}
```

Supply either field or both. An omitted field is unchanged; `null` disables that
metric. Values must be finite percentages from 5 through 100. A reading at or
above its threshold creates one persistent system notification. It remains
latched until a known reading is at least two percentage points below the
threshold; that transition creates a recovery notification. Repeated samples
inside either state do not create duplicate alerts, and an unavailable reading
does not clear the last known state. Alert state and event/notification rows are
written with the corresponding sample. Paired-device sessions can read but not
change thresholds. These checks use local OS readings and require no external
service.

### `GET /system/audit`

Laptop-session-only audit review. Optional exact `action` and `entity_type`
filters combine with `limit` (1–100) and `offset`. The response contains actor,
action, entity reference, outcome, source, and timestamp; the stored `detail`
field is omitted because callers may have written arbitrary context there.
Paired-device sessions receive `403`.

### `GET /system/priorities/today`

Authenticated, read-only local-day projection of persisted work. It groups
failed/interrupted tasks for review, remaining tasks by the priority the user
saved, active tasks with user-supplied deadlines, scheduled reminders due by
the next local midnight, and scheduled calendar events overlapping the local
day. Task deadlines, reminders, and calendar events are separate sections.
Calendar entries include `UPCOMING`, `IN_PROGRESS`, or `OVERDUE` state. It
returns the local date/timezone, exact counts, and per-section truncation flags;
each section is bounded to 100 items. No priorities, tasks, or dates are
inferred or created.

```json
{
  "local_date": "2026-12-08",
  "timezone": "Asia/Calcutta",
  "generated_at": "…",
  "attention_tasks": [{"id": "tsk_…", "status": "INTERRUPTED", "priority": "HIGH"}],
  "tasks_by_priority": [{"id": "tsk_…", "status": "QUEUED", "priority": "CRITICAL"}],
  "tasks_due": [{"id": "tsk_…", "due_at": "…", "state": "DUE_TODAY"}],
  "reminders_due": [{"id": "rem_…", "due_at": "…", "state": "OVERDUE"}],
  "calendar_events": [{"id": "cal_…", "starts_at": "…", "ends_at": "…", "timezone_name": "Asia/Kolkata", "state": "UPCOMING"}],
  "counts": {"attention_tasks": 1, "tasks_by_priority": 1, "tasks_due": 1, "reminders_due": 1, "calendar_events": 1},
  "truncated": {"attention_tasks": false, "tasks_by_priority": false, "tasks_due": false, "reminders_due": false, "calendar_events": false}
}
```

### Calendar events

Calendar events are authenticated local records stored in migration 26. The API
does not connect to a cloud calendar. Timestamps must include an offset; storage
normalizes them to UTC while `timezone_name` retains the creator's display
timezone. Events may reference an active project.

- `POST /calendar/events` accepts `title`, `description`, `starts_at`,
  `ends_at`, optional `project_id`, and `timezone_name`.
- `GET /calendar/events?start={iso}&end={iso}&status=SCHEDULED&project_id={id}&limit=50&offset=0`
  lists events overlapping the requested time window. Both range endpoints are
  required together and the range is at most 366 days. With no range, the API
  returns the next 31 days. Omit `status` to list all lifecycle states;
  otherwise it accepts `SCHEDULED`, `COMPLETED`, or `CANCELLED`.
- `PATCH /calendar/events/{id}` edits a scheduled event. Set `project_id` to
  `null` to make it personal.
- `POST /calendar/events/{id}/complete` and `/cancel` close a scheduled event;
  repeating the same transition is idempotent. Closed events cannot be edited
  or switched to the other terminal state.

The Overview's `calendar_events` section contains scheduled events overlapping
the laptop's local day and is bounded independently to 100 entries.

### `GET /system/errors?limit=50&unacknowledged_only=false`

Authenticated, bounded feed of failed/interrupted tasks and executions, failed
quality/release runs, and rejected/expired/failed workflow attempts. It exposes
only IDs, status, category, timestamp and (when reviewed) acknowledgement
metadata; prompts, outputs, log text, error messages and caller-supplied error
codes are deliberately omitted. `unacknowledged_only=true` filters out records
with a persisted review acknowledgement. The response includes `total_count`
and `truncated` to show when the bounded result omitted records.
Acknowledgements are tied to the failure occurrence timestamp, so an explicit
retry that later fails or is interrupted appears as a new review item.

```json
{"items": [{"id": "tsk_…", "kind": "task", "status": "FAILED", "occurred_at": "…",
  "acknowledged_by": null, "acknowledged_at": null}],
 "limit": 50, "total_count": 1, "truncated": false, "generated_at": "…"}
```

### `POST /system/errors/{source_kind}/{source_id}/acknowledge`

Persistently mark a current failed/interrupted operation as reviewed. Supported
`source_kind` values are `task`, `execution`, `quality`, `release` and
`agent_workflow_attempt`. The action is idempotent and emits the persisted
`system.error.acknowledged` event on its first successful acknowledgement. It
does not retry, resolve or mutate the underlying operation. A stale or unknown
failure returns `404 SYSTEM_ERROR_NOT_FOUND`.

```json
{"source_kind": "task", "source_id": "tsk_…", "failure_at": "…",
 "acknowledged_by": "usr_…",
 "acknowledged_at": "…", "created": true}
```

---

## Authentication

Most routes require `Authorization: Bearer <token>`. Only these are public:
`GET /health`, `GET /health/ready`, `GET /agent/health` and
`GET /agent/status`'s sibling probe used by the login screen.

### `POST /auth/login`

```json
{"username": "owner", "password": "…"}
```

Returns **200**:

```json
{
  "token": "devos_…",
  "token_type": "bearer",
  "expires_at": "2026-12-13T14:30:00.000+00:00",
  "user": {"id": "usr_…", "username": "owner", "role": "owner"}
}
```

Wrong password and unknown user both return 401 `INVALID_CREDENTIALS` so the
endpoint cannot be used to enumerate accounts. Five failures lock the account
for a cooling-off period (423 `ACCOUNT_LOCKED`).

The first password is generated once at startup and written to
`%LOCALAPPDATA%\DeveloperOS\secrets\bootstrap.txt`. Delete that file after the
first successful login; only a scrypt hash is stored.

### `POST /auth/logout`

Revokes the calling token. **204**, no body.

### `GET /auth/me`

Returns the caller and whether the token belongs to a paired device.

```json
{
  "user": {"id": "usr_…", "username": "owner", "role": "owner"},
  "session_id": "ses_…",
  "device_id": null,
  "expires_at": "…",
  "is_device": false
}
```

---

## Devices and pairing

A phone pairs once with a short code shown on the laptop, then holds its own
bearer token. Revoking a device kills every session it holds.

### `POST /pairing/code`

Laptop only. A paired device's token is refused with 403
`DEVICE_SESSION_FORBIDDEN`: if a phone could mint codes, it could pair a
second device the owner never saw. Returns a single-use code:

```json
{"code": "7QK4-2M9X", "expires_at": "…", "instructions": "…"}
```

Codes expire quickly and are consumed on first use.

### `POST /pairing/redeem`

Called by the device, unauthenticated (the code *is* the credential):

```json
{"code": "7QK4-2M9X", "device_name": "Pixel 8", "platform": "android"}
```

Returns **201** with `{"token", "token_type", "expires_at", "device"}`. The raw
token is returned exactly once; only its SHA-256 hash is stored.

### `GET /devices`

Laptop only (403 from a device token). Returns `DeviceRead[]` for the owner.
Never includes tokens — only
`token_preview` (a short prefix) so a person can tell devices apart.

### `DELETE /devices/{id}`

Laptop only. Revokes the device; its token stops working immediately. Returns
the updated `DeviceRead` with `status: "REVOKED"`. A device cannot revoke
siblings or the laptop itself, so one stolen phone cannot lock the owner out.

---

## Approvals

Operations that can change files or spend model tokens require an approval
bound to the *exact* parameters. The approval stores a fingerprint of those
parameters; changing any parameter invalidates it.

### `GET /approvals`

Query: `status` (`PENDING`|`APPROVED`|`REJECTED`|`EXPIRED`|`CANCELLED`),
`limit`, `offset`. Newest first.

### `GET /approvals/{id}`

Returns `ApprovalRead`:

```json
{
  "id": "apr_…",
  "operation": "opencode.prompt.submit",
  "action": "prompt.submit",
  "risk_level": "MEDIUM",
  "status": "PENDING",
  "parameters": {"project_id": "prj_…", "workspace_path": "…", "prompt_sha256": "…"},
  "fingerprint": "…64 hex…",
  "reason": "Prompt submitted from the laptop",
  "task_id": null,
  "project_id": "prj_…",
  "device_id": null,
  "created_at": "…",
  "expires_at": "…",
  "decided_at": null,
  "consumed_at": null,
  "cancelled_at": null,
  "decision_note": null
}
```

The prompt **text** is never stored; only `prompt_sha256`.

### `POST /approvals/{id}/approve`

```json
{"note": "looks fine"}
```

Pending only. Approving twice → 409. An expired approval → 409
`APPROVAL_EXPIRED`.

### `POST /approvals/{id}/reject`

Same body. A rejected approval can never authorise work.

### `POST /approvals/{id}/cancel`

Withdraws a request the user no longer wants. Cannot be approved afterwards.

An approval is **single use**: it is consumed by the operation it authorised.
Replaying the same `Idempotency-Key` returns the original execution without
consuming anything again.

---

## Executions

Submitting a prompt to OpenCode. This is the only route that runs code on the
laptop, so it is gated by authentication, a workspace path check, an approval,
and an idempotency key.

### `POST /executions`

Headers: `Idempotency-Key: <client-generated string>` (required; 400 if absent).

```json
{
  "project_id": "prj_…",
  "workspace_path": "C:\\Users\\YourName\\Dropbox\\DeveloperOS",
  "prompt": "Make the failing test pass",
  "title": "Fix tests",
  "approval_id": "apr_…",
  "session_id": "ses_…",
  "agent": "build",
  "memory_ids": ["mem_…"],
  "document_ids": ["doc_…"],
  "auto_context": false,
  "model_task_type": "coding"
}
```

`memory_ids` is optional (empty by default), bounded to 20 active memory records
belonging to the same project. Selected entries are serialized into the prompt
as explicitly labelled untrusted reference data. The composed prompt must remain
within 32,000 characters. The approval fingerprint binds the composed prompt
hash and selected IDs; archived, missing or cross-project IDs are rejected.
`document_ids` is also optional and bounded to 20 indexed documents from the
same project. Their path labels and contents are appended as untrusted reference
data and included in the prompt hash and approval parameters. Duplicate,
missing or cross-project document IDs are rejected; oversized combined context
returns `422 PROMPT_CONTEXT_TOO_LARGE`. Approval records contain document IDs
and a prompt digest, never the document text.

`auto_context` is an opt-in lexical retrieval switch and is `false` by default.
When set to `true`, the backend searches only active memory and indexed document
content in the selected project, using up to eight prompt terms and at most
three matches from each source. It does not use semantic embeddings or send
unselected project records. The approval records the `auto_relevant` mode, the
resolved record IDs and a digest of the fully composed prompt; if the matching
content changes before approved submission, the approval no longer matches.
All retrieved text is labeled untrusted reference data, just like explicitly
selected context.

`model_task_type` is optional. When supplied, it must name a configured policy
from `GET /opencode/model-policies`. The execution response includes the
resolved `model_task_type`, `model_provider`, and `model_id`. The resolved model
is included in the approval fingerprint and is selected on the OpenCode session
before prompt submission. If the preferred provider is disconnected or its
model is disabled, the configured fallback is selected only when that fallback
is connected and enabled. A provider inference failure does not automatically
retry on the fallback.

### Project memory history

`GET /memory/{memory_id}/history?limit=50&offset=0` returns a bounded,
chronological page of immutable project-scoped snapshots. New records start at
revision 1; content changes append `UPDATED` and archive operations append
`ARCHIVED`. Identical updates and repeated archives do not add duplicate
revisions. Existing records receive a `BASELINE` snapshot of their state when
migration 25 is applied; changes from before the migration cannot be recovered.

`GET /projects/{project_id}/memory/export` returns export format version 2,
preserving the original `entries` property and adding the project's complete
revision `history`. The history table is append-only at the SQLite level.

`POST /projects/{project_id}/memory/import` restores a version-2 export into a
selected destination project. The complete payload is validated before writes;
each imported memory receives a new ID, its project scope is rebound to the
destination, and its existing revision numbers and snapshots are retained.
Older version-2 exports that omit the redundant entry-level `project_id` remain
valid; their source project is taken from the export envelope.
Repeated imports of the same content into the same project are idempotent and
return the original ID map. The request is limited to 1,000 entries, 2,000
history rows and 32 MiB; malformed or incomplete history returns 422 without
writing records. Source actor labels and timestamps remain part of the imported
history, while audit/event metadata records counts only.

Behaviour, in order:

1. `workspace_path` is resolved and must be inside an approved root, otherwise
   400 `PATH_NOT_ALLOWED`. Nothing is written before this check.
2. An existing execution with the same `Idempotency-Key` is returned **201**
   unchanged — this also works when OpenCode is currently down, so a retry
   after a crash never double-dispatches.
3. Selected project memory and indexed documents are resolved, scoped and
   composed into the prompt. Invalid context IDs or an oversized composed
   prompt are rejected before an approval is created.
4. If OpenCode is unreachable → 503 `OPENCODE_UNAVAILABLE`. The approval gate
   deliberately comes after this so a down service does not leave behind
   approvals that can never be used.
5. Without `approval_id` → 428 `APPROVAL_REQUIRED` with
   `details: {approval_id, fingerprint, risk, expires_at}`. A pending approval
   is created; the request is **not** dispatched. Resubmit the same body and the
   same `Idempotency-Key` with `approval_id` set.
6. With `approval_id`: the fingerprint is recomputed from the submitted
   parameters and compared. Mismatch, expiry, rejection or prior consumption →
   409 and nothing is dispatched.
7. On success a task and execution are created, the prompt is submitted to
   OpenCode (idempotently, using a generated message id), and the response is
   **201** with `ExecutionRead` and `status: "RUNNING"`.

The configured `agent.max_concurrency` applies to direct prompts and workflow
+steps. Known saturation is checked before an approval is created or consumed;
the execution engine repeats the check inside its SQLite reservation transaction
+to prevent concurrent callers from overbooking. A full limit returns `409
AGENT_AT_CAPACITY` with `running` and `max_concurrency` details. Idempotent
+replays still return the original execution.

### `GET /executions`

Query: `project_id`, `status`, `limit`, `offset`. Newest first. Returns the
paginated envelope with `ExecutionRead` items.

### `GET /executions/{id}`

`ExecutionRead`:

```json
{
  "id": "exc_…",
  "task_id": "tsk_…",
  "project_id": "prj_…",
  "opencode_session_id": "ses_…",
  "agent": "build",
  "model_task_type": "coding",
  "model_provider": "local",
  "model_id": "qwen",
  "workspace_path": "C:\\…",
  "status": "RUNNING",
  "exit_reason": null,
  "output_text": "…",
  "output_chars": 1234,
  "changes_summary": {},
  "created_at": "…",
  "dispatched_at": "…",
  "started_at": "…",
  "finished_at": null
}
```

`output_chars` lets a client decide whether to truncate before rendering;
`output_text` is always the full output.

### `POST /executions/{id}/sync`

Reads the current OpenCode session, extracts assistant text parts (never the
user prompt or tool input), and updates the persisted execution snapshot. The
controller calls this while a selected execution is running; changed output
publishes `execution.output_updated` so other authenticated clients refresh.
The route marks a run terminal only when OpenCode reports a recognized outcome
and the session is no longer active. Unknown or stale outcomes remain running.
The backend consumes filtered OpenCode SSE events as wake-ups and synchronizes
only the matching active session's authoritative snapshot; raw upstream events
are neither stored nor sent to clients. Changed output publishes
`execution.output_updated`, and a disconnected client recovers from the
persisted execution output. The backend also reconciles up to 16 active sessions
every five seconds, so missed events and closed dashboards do not stop updates.
A missing upstream session is marked `INTERRUPTED`; transient service errors
are retried. The monitor never resubmits prompts and does not replay an upstream
event cursor after reconnecting.

### `POST /executions/{id}/cancel`

Asks OpenCode to interrupt the session and marks the execution `CANCELLED`.
Cancelling twice → 409.

### `GET /executions/{id}/events`

```json
{"items": [{"seq": 12, "type": "execution.dispatched", "payload": {…}}]}
```

Event types include `execution.created`, `execution.dispatched`,
`execution.completed`, `execution.failed`, `execution.cancelled`.

---

## OpenCode (live status)

Authenticated views of the local OpenCode service and task-model policy
configuration. No prompt is submitted by these routes.

### `GET /opencode/status`

```json
{"available": true, "version": "2.4.4", "url": "http://127.0.0.1:28894", "pid": 16192}
```

When down: `{"available": false, "reason": "…"}`.

### `GET /opencode/providers/models`

Returns the current OpenCode catalogue with provider connectivity, enabled
model metadata and the configured default. Provider settings, headers and
credentials are omitted. Provider setup is owned by OpenCode: use its documented
`/connect` flow, then refresh this read-only catalogue. Developer OS does not
accept provider credentials or send inference probes from this endpoint. See
the [OpenCode provider guide](https://opencode.ai/docs/providers).

### `GET /opencode/model-policies`

Returns locally persisted task-type policies without contacting OpenCode:

```json
{"items": [{"task_type": "coding", "preferred_provider_id": "local",
 "preferred_model_id": "qwen", "fallback_provider_id": null,
 "fallback_model_id": null, "updated_at": "…"}]}
```

### `PUT /opencode/model-policies/{task_type}`

Laptop-owner session only; paired-device sessions receive `403
DEVICE_SESSION_FORBIDDEN`. Both preferred and optional fallback selections must
refer to enabled models in the live OpenCode catalogue. The policy is persisted
locally; it contains no credentials. Example body:

```json
{"preferred_provider_id": "local", "preferred_model_id": "qwen",
 "fallback_provider_id": "backup", "fallback_model_id": "small-model"}
```

### `DELETE /opencode/model-policies/{task_type}`

Laptop-owner session only. Returns `404 MODEL_POLICY_NOT_FOUND` when no policy
exists for the requested task type.

### `GET /opencode/sessions?limit=20&archived=false`

Live sessions read from OpenCode, newest first:

```json
{"items": [{"id": "ses_…", "title": "…", "directory": "…", "model_provider": "hms",
            "model_id": "…", "outcome": "succeeded", "created_at": 0, "updated_at": 0,
            "archived": false}],
 "total": 5}
```

`archived` is optional: omit it to include both states, or pass `true`/`false`
to filter using OpenCode's session list API.

### `GET /opencode/agents?workspace_path=<approved-root>`

Reads current agent definitions from OpenCode for the optional workspace. The
response includes only `id`, `name`, `description` and `mode`; prompt text and
permission rules are never copied into the dashboard API. Only visible
`primary`/`all` agents can be selected for a direct execution. The chosen id is
included in the execution approval fingerprint and applied to the session only
after that approval is consumed. OpenCode remains the authority for tool
permissions.

### `GET /opencode/permissions`

Lists pending OpenCode tool-permission requests only when their session belongs
to an active Developer OS execution. The response includes the action and
bounded resource strings needed for an informed decision; it omits OpenCode
metadata and saved permission patterns. Requests from unrelated OpenCode
sessions are not exposed. This reads OpenCode's documented experimental
permission API, so an OpenCode version without that API returns
`503 OPENCODE_PERMISSION_API_UNAVAILABLE`.

### `POST /opencode/permissions/{request_id}/reply`

Accepts `{"decision":"once"}` or `{"decision":"reject"}`. Persistent
`always` grants are not accepted. The request must still be pending and belong
to an active Developer OS execution. A stale upstream request returns
`409 OPENCODE_PERMISSION_STALE`; a request from another session returns
`404 OPENCODE_PERMISSION_NOT_FOUND`. Audit records and replayable events
contain the execution ID and decision, not resource paths or upstream metadata.

### `GET /opencode/sessions/{id}`

One session, same shape as a list item. An unknown id passes OpenCode's own
404 through.

### `POST /opencode/sessions/{id}/history-archive`

Owner-authenticated, explicit capture of OpenCode's latest messages into the
local Developer OS SQLite database. Each capture is capped at 200 messages and
2 MiB; repeated captures merge by upstream message ID and the cumulative
snapshot is capped at 8 MiB per session. Total local storage is capped at 200
snapshots / 256 MiB. Returns the messages
and metadata with `complete: false`: the upstream messages API exposes no
verified cursor/total contract, so a snapshot is never described as a complete
transcript. Transcripts are returned only from this authenticated API and are
excluded from audit/event payloads. The snapshot remains available if OpenCode
later removes the upstream session. Owner-authenticated delete removes it.

`GET /opencode/history-archives?limit=50&offset=0` lists metadata only;
`GET /opencode/history-archives/{id}` returns the saved messages; and
`DELETE /opencode/history-archives/{id}` deletes one local snapshot. Limits are
bounded, and the API returns `404 SESSION_ARCHIVE_NOT_FOUND` for an absent id.

The archive stores transcript text in the local application database without
encryption, so only capture sessions whose content should be retained locally.

### `PATCH /opencode/sessions/{id}`

Accepts `{"title":"..."}` to rename an idle session through OpenCode. Titles
are trimmed, limited to 120 characters, and reject control characters. Running
sessions return `409 SESSION_BUSY`; an unknown upstream session returns `404
SESSION_NOT_FOUND`. The response contains the refreshed session fields and
`changed: true`. Audit and event records omit the title text.

### `PATCH /opencode/sessions/{id}/archive`

Accepts `{"archived":true}` to archive or `{"archived":false}` to restore an
idle session. The change is reversible and does not delete OpenCode session
history. Returns `409 SESSION_BUSY` for an active session and
`404 SESSION_NOT_FOUND` when OpenCode does not know the id. Audit/event records
contain the archive state and session id, not the session title. OpenCode
acknowledges the upstream update with `204 No Content`.

### `GET /opencode/sessions/{id}/usage`

Returns only the session's upstream-reported usage fields: USD cost, input and
output tokens, reasoning tokens, and cache read/write token counts. Every field
is validated as a finite, non-negative number and the response never includes
OpenCode's raw session object, credentials, provider settings, or message text.
`reported_cost_usd` is `null` when OpenCode supplies no numeric cost. Cost may
reflect provider-reported billing or an upstream estimate; Developer OS does
not recalculate it. `available` is false when OpenCode returned no usable cost
or token values. Requires authentication and returns `404 SESSION_NOT_FOUND`
for an unknown OpenCode session.

```json
{
  "session_id": "ses_…",
  "source": "OpenCode",
  "available": true,
  "reported_cost_usd": 0.0125,
  "tokens": {
    "input": 1200,
    "output": 300,
    "reasoning": 40,
    "cache_read": 800,
    "cache_write": 25
  }
}
```

### `POST /opencode/usage/sync?limit=50`

Authenticated, bounded ingestion of the newest OpenCode session usage totals.
`limit` accepts 1–200 and defaults to 50. Each session ID is upserted, so a
repeat refreshes its cumulative OpenCode counters instead of double-counting
them. Only model/provider IDs, finite non-negative token counts and OpenCode's
reported USD cost are retained. Titles, prompts, paths, provider configuration
and credentials are omitted. The transaction also appends
`opencode.usage_synced` and an audit record. A failure to reach OpenCode returns
503 `USAGE_SYNC_UNAVAILABLE`; no fabricated or estimated local values are
written.

The response includes `synced_sessions`, `sessions_with_usage`, the observation
time and `totals` across all session IDs previously synced on this local
installation. Because sync is explicitly bounded to the newest requested
session page, those totals can be incomplete until earlier sessions are also
synced with a larger page limit. They reflect OpenCode-reported cumulative
session totals, not an independently verified billing statement.

### `GET /opencode/usage?limit=50&offset=0`

Returns the newest locally retained snapshot for each session plus aggregate
totals and pagination metadata. A sync updates a session's current snapshot;
this table is not a per-message ledger and does not preserve every prior usage
value. Fields remain `null` when OpenCode reported no valid number.

### `GET /opencode/sessions/{id}/messages?limit=50`

`{"items": [...], "total": N}` — the raw OpenCode message objects, so the
dashboard can render a transcript without Developer OS reinterpreting them.

### `GET /opencode/sessions/{id}/diff`

`{"items": [...], "total": N}` — per-file changes OpenCode reports.

### `GET /opencode/active`

Sessions OpenCode currently considers active:
`{"items": [...], "total": N}`. Empty when nothing is running.

---

## Agent

### `GET /agent/health`

**Public.** Liveness plus schema state, used by the dashboard login screen
before any token exists:

```json
{"status": "ok", "schema_version": 4, "expected_schema_version": 4}
```

### `GET /agent/status`

```json
{
  "status": "ok",
  "time": "…",
  "agent": {"enabled": true, "max_concurrency": 1, "running": 0, "accepting_work": true},
  "opencode": {"available": true, "version": "2.4.4", "url": "…", "pid": 16192},
  "counts": {"executions_running": 0, "executions_total": 3, "approvals_pending": 1,
             "devices_active": 1, "events_latest_seq": 42},
  "schema_version": 13
}
```

`max_concurrency` defaults to 1: only one execution runs at a time unless raised
deliberately.

### `GET /agent/settings` and `PATCH /agent/settings`

The read returns `{ "max_concurrency": 1 }` by default. The laptop owner may
set a value from 1 to 8:

```json
{"max_concurrency":2}
```

Writes are audited and emit `agent.settings_updated`. Paired-device sessions
may read the value but cannot change local execution settings. The same value
controls direct prompt submissions and agent workflow dispatch.

### Agent workflows

All workflow routes require authentication. `POST /agent/workflows` accepts a
`project_id`, allowed `workspace_path`, title and one to ten steps; each step
supplies a title, prompt, selectable OpenCode agent id and optional
`depends_on` array of zero-based step ordinals. A step may also include an
optional `model_task_type` configured through `/opencode/model-policies`; this
field is omitted by default, so existing workflows continue using OpenCode's
default model. References must be unique, in-range and acyclic. If
`depends_on` is omitted, the step depends on the
previous ordinal (the first step has no prerequisites), preserving the original
ordered-workflow contract. Migration 22 also backfills existing workflow rows
to this chain. An explicit empty array makes a step independent.
Each step may also include up to 20 same-project `memory_ids` and 20 indexed
`document_ids`. Setting `auto_context: true` opts in to bounded lexical matches
from that project's memory and indexed documents. Context is validated before
workflow creation and included as untrusted reference data when dispatched.
The step's approval binds resolved IDs and the hash of the composed prompt, so
changed context fails approval consumption instead of silently reusing it.
`GET /agent/workflows` lists workflows (optionally `project_id`, `limit`,
`offset`) with ordered steps, prerequisite ordinals and attempt history. `GET
/agent/workflows/{id}` returns the same detail. Invalid references return
`422 AGENT_WORKFLOW_DEPENDENCY_INVALID`; cycles return
`422 AGENT_WORKFLOW_DEPENDENCY_CYCLE`.

`POST /agent/workflows/{id}/dispatch` begins the first eligible step: all its
prerequisites must be completed, and ties resolve by ordinal. Only one step is
active at a time. The first call creates its shared M01
`opencode.prompt.submit` approval and returns without dispatching. Approve it at
`/approvals/{approval_id}/approve`, then call `dispatch` again with
`{"approval_id":"apr_…"}`. The approval binds project, workspace, composed
prompt hash, selected context IDs and mode, session, and agent. On completion,
call `dispatch` to advance; each eligible step
requests its own separate approval. If a step has `model_task_type`, its
resolved provider/model is included in that approval and selected before
dispatch; changing catalogue availability between approval and dispatch makes
the old approval unusable. A fallback covers catalogue connectivity or enabled
state only, not inference failures. All steps use the same OpenCode session for
conversation context. A rejected approval or failed, cancelled or interrupted
execution pauses the workflow. If pending steps remain but none has completed
prerequisites, dispatch returns `409 AGENT_WORKFLOW_DEPENDENCIES_BLOCKED`.
`POST
/agent/workflows/{id}/retry` explicitly requeues only the failed step; it must
receive a new approval before another dispatch. No step retries automatically.
Workflow prompts are stored locally like central execution prompts; approval
records contain a prompt hash and bounded context references, never the context
or prompt text. Agent tool permission rules stay in
OpenCode.

---

## Events

Every state change is written to an append-only `events` table with a
monotonically increasing `seq`. This is what makes a dropped phone connection
survivable: reconnect, ask for everything after the last seen `seq`.

### `GET /events?since={seq}&channel={name}`

```json
{"items": [{"seq": 42, "channel": "execution", "type": "execution.dispatched",
            "execution_id": "exc_…", "task_id": "tsk_…", "payload": {…}}],
 "latest_seq": 42, "count": 1}
```

`since` is exclusive. Use `latest_seq` as the next `since`.

### `WS /ws/events?token={token}&since={seq}`

A browser cannot set headers on a WebSocket handshake, so the bearer token
travels as a query parameter — which is why HTTPS matters on a private network.

On connect the server:

1. Replays up to 500 events with `seq > since`, in order.
2. Sends `{"type": "stream.ready", "since": N, "latest_seq": M}`.
3. Streams new events live.

There is no explicit gap message. Because every event carries a monotonic
`seq`, a client detects a gap itself: if `stream.ready` reports a `latest_seq`
greater than the last event it received, it missed something and should call
`GET /events?since=<last seen>` to fill in. The replay is capped at 500 events,
so after a long disconnection the REST endpoint is the reliable path.

A `ping` frame is sent periodically to keep the connection alive through
proxies; clients should ignore it.

## Notifications

High-signal approval, execution, failed quality/release and task failure or
interruption events create metadata-only inbox rows atomically with the event.
Paused agent workflows and failed, timed-out or unavailable release builds also
create safe review notices. Routine workflow steps and successful releases do
not add inbox noise.
Reminder delivery adds a reminder inbox item in the same transaction as the
reminder state transition and due event. Prompts, logs, task error text and
arbitrary event payloads are not copied. The inbox is shared by the authenticated
owner and paired devices.

- `GET /notifications?unread_only=false&limit=50&offset=0` lists visible rows
  with `total` and `unread_count`.
- `GET /notifications/unread-count` returns the current unread count.
- `POST /notifications/{id}/read` and `POST /notifications/read-all` mark rows
  read; repeated requests are safe.
- `POST /notifications/{id}/dismiss` hides one row from the inbox.

Every generated item references its source type/ID and the originating event
sequence. Read and dismiss actions are audited.

## Reminders

Reminders are authenticated, local, one-shot schedules. The API process checks
for due reminders every 15 seconds; delivery changes the persisted reminder,
appends `reminder.due`, and creates one unread inbox notification atomically.
Cancelled reminders are skipped, repeated delivery passes are idempotent, and
no external notification service is required. The scheduler runs only while the
backend process is alive; reminders do not fire while the laptop or backend is
stopped.

### `POST /reminders`

```json
{
  "title": "Review the release",
  "body": "Check the quality report.",
  "due_at": "2026-12-09T10:30:00+05:30",
  "project_id": null,
  "task_id": null,
  "opportunity_id": null
}
```

`title` is required. `body`, `project_id`, `task_id` and `opportunity_id` are optional. `due_at`
must include a timezone offset, be in the future, and be no more than two years
away. A linked task must exist; its project scope is applied automatically,
and a supplied project must match it. A linked opportunity must exist; if it
has a recorded deadline, the selected reminder date must be on or before that
date. Returns **201** with status `SCHEDULED`; reminder responses include the
optional `opportunity_id`.

- `GET /reminders?status=SCHEDULED&project_id={id}&limit=50&offset=0` lists
  reminders, ordered by due time. `status` may be `SCHEDULED`, `DELIVERED` or
  `CANCELLED`.
- `GET /reminders/{id}` reads one reminder.
- `POST /reminders/{id}/cancel` cancels a scheduled reminder. Repeating a
  cancellation is safe; a delivered reminder returns 409.

All routes require a valid owner or paired-device session. The dashboard's
Activity page can create and cancel schedules; delivery appears in its existing
notification inbox and event stream. Future learning revisions also create a
linked schedule through this same service; the Learning page closes that linked
schedule when a revision is completed or skipped.

## Creator content schedules

Creator accounts are credential-free references. `POST /creator/content`
accepts `account_id`, `title`, `body`, and an optional timezone-aware
`scheduled_at` no more than two years in the future. A scheduled item receives
a `scheduled_reminder_id` linked to the local reminder service. When due, the
existing backend worker creates a local inbox notification asking the user to
review and publish manually. Editing the schedule replaces the linked reminder;
setting `scheduled_at` to `null` cancels it. These updates are transactional.
Migration 28 also creates review reminders for eligible future schedules already
stored before the upgrade; past plans are left unchanged.

`POST /creator/content/{id}/request-publish-approval` binds a shared approval to
the exact content and destination. Approval records review only: there is no
platform connector or automatic publication. `GET /creator/content` includes
`scheduled_reminder_id`, approval state and account metadata for client
integration.

`POST /creator/metrics` records a user-entered analytics snapshot for a saved
account and optionally one of its content items. At least one non-negative
metric is required; supported fields are followers, impressions, views, likes,
comments, shares and clicks. `observed_at` must include a timezone and is stored
in UTC; it defaults to the current time. Values are stored as supplied and are
not fetched, verified or adjusted by Developer OS. The returned snapshot and
history include account/content labels. `GET /creator/metrics` lists the newest
records first and accepts optional `account_id` or `content_id` filters with
`limit` (1–200) and `offset`. Audit and event entries include record/account
identifiers only, not metric values or notes. Migration 42 adds bounded local
history; there is still no OAuth connection or platform analytics sync.

---

## Cross-module search

`GET /search?q=<text>&limit=8` requires authentication. `q` must contain 2–120
characters and `limit` is 1–20. The result set is bounded across active
projects, tasks, plans, project memory, learning records, opportunities,
executions and indexed documentation. Document hits expose title and
project-relative path only; search document bodies with the project-scoped
`GET /projects/{id}/documents/search` endpoint. Prompts, execution outputs,
absolute paths and document body text are not returned by cross-module search.

```json
{"query":"architecture","items":[{"kind":"document","id":"doc_…",
 "title":"architecture-guide","detail":"docs/architecture-guide.md",
 "updated_at":"…"}]}
```

---

## Backups

Snapshots use SQLite's online backup API (a consistent copy of a live database),
are hashed, verified by restoring into a scratch file and running
`PRAGMA integrity_check`, and recorded with a manifest.

### `POST /backups`

```json
{"reason": "before upgrade"}
```

**201** with the same shape a listing returns:

```json
{
  "id": "2026-12-08T05-30-00Z-1a2b3c4d",
  "filename": "…\\backups\\…\\developer_os.db",
  "target": "local",
  "path": "…",
  "status": "VERIFIED",
  "bytes": 57344,
  "sha256": "…64 hex…",
  "schema_version": 4,
  "integrity_check": "ok",
  "operations": {"projects": 1, "tasks": 2, "events": 9},
  "created_at": "…",
  "verified_at": "…"
}
```

### `GET /backups?limit=50`

`{"items": [...], "total": N}` — same row shape as above, newest first.

### `POST /backups/{id}/verify`

Re-hashes the file and re-checks integrity:

```json
{"id": "…", "verified": true, "hash_match": true, "integrity_check": "ok",
 "restore_verified": true, "expected_sha256": "…", "actual_sha256": "…"}
```

A tampered file → `verified: false, hash_match: false`. A missing file → 404.

### `POST /backups/{id}/restore`

This replaces the live database. It requires a laptop session (a device token
gets 403 `DEVICE_SESSION_FORBIDDEN`) and an explicit literal:

```json
{"confirm": "RESTORE"}
```

Wrong value → 400 `CONFIRMATION_REQUIRED`. Before overwriting, a pre-restore
safety copy is always written, so a bad restore is itself recoverable.

```json
{"restored": true, "safety_copy": "…", "restart_required": true}
```

The process must be restarted to reopen the database cleanly.

---

## Projects

### `POST /projects`

```json
{
  "name": "Developer OS",
  "key": "developer-os",
  "description": "Platform project",
  "repository_url": null,
  "local_path": "C:\\Users\\YourName\\Dropbox\\DeveloperOS",
  "tags": ["core"],
  "metadata": {}
}
```

Only `name` is required. `key` is derived from `name` when omitted, and
collisions get a numeric suffix (`developer-os-2`). Returns **201** with a
`ProjectRead`.

### `GET /projects`

Query: `status` (`ACTIVE`|`ARCHIVED`), `search` (matches name/key/description),
`limit`, `offset`. Ordered by `updated_at` descending.

### `GET /projects/{id}`

Returns `ProjectDetail` — the project plus `task_counts` (per status) and
`open_task_count`.

### `PATCH /projects/{id}`

Any of `name`, `description`, `repository_url`, `local_path`, `tags`,
`metadata`. Unknown fields → 422. Archived projects → 409 `PROJECT_ARCHIVED`.

### `POST /projects/{id}/archive?force=false`

Soft archive; nothing is deleted. Refused with 409 `PROJECT_HAS_ACTIVE_TASKS`
while unfinished tasks exist. `force=true` overrides and is recorded in the
audit log.

### `GET /projects/{id}/tasks`

Paginated tasks belonging to the project.

### Project documentation index

`POST /projects/{id}/documents/index` accepts an explicit `workspace_path`
inside a configured workspace root and snapshots supported UTF-8 documentation
files (`.md`, `.mdx`, `.rst`, `.txt`, `.adoc`, `.asciidoc`) into the selected
project. If `local_path` is configured for the project, the selected root must
be that directory or one of its descendants. The indexer also skips
hidden/secret-named files, common generated or credential directories,
links/junctions, non-text files, and files over 256 KiB. A scan is limited to
500 documents, 2,000 directories, 20,000 entries and
8 MiB; the project index is capped at 5,000 records. The response reports
indexed, unchanged and skipped counts plus `truncated`. Re-indexing is
content-hash idempotent. Removed source files remain as local snapshots and are
not silently deleted. Absolute workspace paths are never returned.

- `GET /projects/{id}/documents?limit=50&offset=0` returns bounded metadata and
  relative paths, not document content.
- `GET /projects/{id}/documents/search?query=<phrase>&limit=20` performs a
  project-scoped FTS5 phrase search over indexed document bodies and returns
  short excerpts. Input is quoted as search text, FTS syntax is not evaluated,
  and punctuation-only queries retain literal substring behavior.
- `GET /projects/{id}/documents/{document_id}` returns one selected document's
  content. All endpoints require authentication and document IDs are scoped to
  the requested project.

When sending `document_ids` to `POST /executions`, selected text is added to the
prompt as untrusted reference data. The optional `auto_context` flag instead
retrieves a bounded, lexical set from the same project. In either case, the
normal execution approval binds the resolved IDs and the composed prompt hash.
No document is sent to OpenCode unless the user opts in or explicitly selects
it and approves that exact prompt.

### Local source symbol index

`POST /projects/{id}/code-index/index` accepts an explicit `workspace_path`
inside a configured root and, when configured, inside the project's own
`local_path`. It indexes bounded `.py`, `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`,
`.tsx`, `.go`, `.rs`, `.java`, and `.cs` source files. Python symbols come from
the standard-library AST; JavaScript/TypeScript, Go, Rust, Java, and C# symbols
come from bounded declaration matching. This is a local symbol map, not a
compiler-backed parser.
The scanner skips hidden, secret-named, generated, credential and link paths,
and caps one scan at 1,000 files, 2,000 directories, 20,000 entries, 512 KiB
per file, 16 MiB total source bytes and 10,000 symbols. Per-project storage is
capped at 10,000 files.

The index stores hashes, relative paths, language, line numbers and declaration
names/kinds; it does not retain or return source text or absolute workspace
paths. Re-indexing unchanged files is idempotent. A complete scan with no
skipped entries marks disappeared files as non-current while retaining their
metadata; truncated or partially skipped scans do not change currentness for
unseen files.

- `GET /projects/{id}/code-index?limit=50&offset=0` lists current indexed file
  metadata.
- `GET /projects/{id}/code-index/search?query=<name>&limit=20` searches symbol
  names and relative paths within one project.
- `GET /projects/{id}/code-index/{file_id}` returns one file's symbol metadata,
  scoped to the requested project.

All routes require authentication. It is not semantic retrieval,
call-graph analysis, or a substitute for full language parsers.

---

## Tasks

### `POST /tasks?project_id={id}`

```json
{
  "title": "Draft the foundation",
  "description": "Details",
  "priority": "HIGH",
  "due_at": "2026-12-10T18:00:00+05:30",
  "module_key": "agent_orchestrator",
  "assigned_agent": null,
  "metadata": {}
}
```

Requires an **active** project (archived → 409) and a known `module_key` if
supplied (unknown → 404). New tasks start in `CREATED`. Returns **201**.

### `GET /tasks`

Query: `project_id`, `status`, `priority`, `limit`, `offset`. Ordered by
priority (`CRITICAL` first) then creation time.

### `GET /tasks/{id}`

Returns the task plus `allowed_transitions` — the legal next statuses, so a
client can render only valid buttons.

```json
{
  "id": "tsk_…",
  "status": "CREATED",
  "priority": "HIGH",
  "allowed_transitions": ["QUEUED", "PLANNING", "WAITING_FOR_DEVICE", "CANCELLED", "WAITING_FOR_NETWORK"]
}
```

`WAITING_FOR_DEVICE` means no executor is attached to the control channel;
`DISPATCHED` means a prompt was accepted but no step event has arrived yet.

### `PATCH /tasks/{id}`

Only `title`, `description`, `priority`, `due_at`, `module_key`, `assigned_agent`,
`metadata`. `due_at` must include a timezone offset and is stored in UTC; send
`null` to clear it. Sending `status` → 422, by design. Completed or cancelled
tasks → 409 `TASK_READ_ONLY`.

### `POST /tasks/{id}/transition`

```json
{"status": "RUNNING", "message": "Starting", "actor": "user"}
```

Illegal moves → 409 `INVALID_TRANSITION` with the allowed set in `details`.
Entering `RUNNING` increments `attempts` and sets `started_at`. `FAILED` accepts
`error_code` and `error_message`. Every accepted transition appends a
`STATUS_CHANGED` event.

On startup, any task left in `RUNNING` or `DISPATCHED` is moved to
`INTERRUPTED` with `error_code: PROCESS_INTERRUPTED` and is **never
auto-retried**. Re-queue it deliberately to run it again.

### `POST /tasks/{id}/cancel`

```json
{"reason": "No longer needed", "actor": "user"}
```

Allowed from any non-terminal state except `INTERRUPTED` (which must be
re-queued or failed deliberately). Sets `cancelled_at` and `finished_at`, appends
a `CANCELLED` event.

### `GET /tasks/{id}/events`

Full history, oldest first. `limit` 1–1000, default 200.

```json
[
  {"id": 1, "event_type": "CREATED", "from_status": null, "to_status": "CREATED",
   "actor": "user", "message": "Task created", "payload": {"priority": "HIGH"}},
  {"id": 2, "event_type": "STATUS_CHANGED", "from_status": "CREATED",
   "to_status": "QUEUED", "actor": "user", "message": "Status changed to QUEUED"}
]
```

Event types: `CREATED`, `STATUS_CHANGED`, `UPDATED`, `CANCELLED`, `RECONCILED`.

---

## Plan progress

### Guided requirements

`GET /plans/{plan_id}/requirements` returns guide version 1, the ten fixed
questions, saved answers, and completion state. `PUT` to the same route replaces
the answer set for that plan:

```json
{
  "answers": {
    "problem": "Reduce manual release mistakes.",
    "users": "Release maintainers",
    "outcomes": "A verified local package is produced.",
    "acceptance": "All fixed quality checks pass."
  }
}
```

The required IDs are `problem`, `users`, `outcomes`, and `acceptance`; the other
six questions are optional. Answers are trimmed and limited to 4,000 characters
each. An omitted or blank answer clears that question. Repeating the same answer
set is idempotent and does not emit another event or audit record. The endpoint
does not change the plan's separate freeform `requirements` list. Audit and event
metadata contain only answer counts and completion state, never answer text.

### `GET /plans/{plan_id}/progress`

Returns a live roll-up computed from the plan's linked central tasks. The
response includes completed/total counts, percentage, task statuses and
dependency blockers. A plan that has not been handed off reports
`NOT_HANDED_OFF` for each planned step; completion is never inferred from the
plan's editable status field.

```json
{
  "plan_id": "plan_…",
  "phase": "IN_PROGRESS",
  "handed_off": true,
  "total": 2,
  "linked": 2,
  "completed": 1,
  "completion_percent": 50,
  "blocked": 0,
  "by_status": {"COMPLETED": 1, "CREATED": 1},
  "items": [
    {"ordinal": 0, "title": "Prerequisite", "status": "COMPLETED", "task_id": "tsk_…", "blocked": false, "blocked_by": []},
    {"ordinal": 1, "title": "Dependent", "status": "CREATED", "task_id": "tsk_…", "blocked": false, "blocked_by": []}
  ]
}
```

All routes require authentication. The roll-up is read-only and uses the same
task statuses and plan dependency links as dispatch gating.

### `GET /plans/{plan_id}/roadmap`

Returns deterministic stages derived from the saved task dependency graph and
the current central-task states. Tasks with no dependencies appear in stage 1;
each dependent task appears after its latest prerequisite stage. Each item
retains its real status and blocker details. The response also returns the
user-authored milestone text and sets `timeline_estimate` to `null`: dates and
effort are not generated or inferred. Invalid stored cycles return
`409 PLAN_DEPENDENCIES_UNORDERABLE`.

## Learning revisions and assessments

### `GET /learning/resources?query=react&skill=react&limit=25&offset=0`

Searches the small, versioned local catalogue of free learning material. Both
filters are optional; `query` uses case-insensitive substring matching across
titles, providers, summaries and topics, while `skill` matches a topic tag.
Results are ordered by the checked-in catalogue and paged with `limit` (1–50)
and `offset` (0–500). Each result includes its HTTPS URL, level, format, topic
tags, the basis for the free-access label and the date that claim was checked.
The response includes `catalog_version`, `catalog_checked_on`, `total`, and
the requested page. This endpoint uses no third-party network access and does
not guarantee that a provider's access policy has not changed since the check.

The initial entries were checked against the providers' official pages:
[Python Tutorial](https://docs.python.org/3/tutorial/),
[freeCodeCamp Catalog](https://www.freecodecamp.org/catalog), and
[The Odin Project Full Stack JavaScript path](https://www.theodinproject.com/paths/full-stack-javascript).

### `GET /learning/exercises?query=testing&skill=python&level=2&limit=25&offset=0`

Searches the offline, authored practice bank by substring, exact normalized
skill tag and optional level (0–5). Exercise records include an objective,
instructions, acceptance criteria and an estimated effort. The catalogue does
not call a model, contact a provider, create work or record completion.

### `GET /learning/exercises/recommended?project_id=<id>&limit=25&offset=0`

Ranks only exercises matching saved skill names in the selected project plus
global skills (or all tracked skills when no project is supplied). Saved skill
levels and latest scores determine the reported priority. Empty or unmatched
skill records return no recommendations.

### `POST /learning/plans/{plan_id}/exercises/{exercise_id}`

Adds a curated exercise as a TODO learning step and stores its stable
`exercise_id` provenance (migration 43). A skill-bound plan accepts only an
exercise tagged for that tracked skill. Repeated requests return the existing
step with `created: false`; the normal learning-step task endpoint can then
create the linked central task. Adding an exercise does not mark it complete.

### `GET /learning/resources/recommended?project_id=<id>&limit=25&offset=0`

Authenticated ranking of the same checked-in catalogue against real saved skill
names, levels and latest assessment scores. An optional project filters to that
project plus global skills; an unknown project returns `404 PROJECT_NOT_FOUND`.
Topic matching uses normalized complete tokens, so unrelated substring matches
are excluded. Results require at least one skill match, sort by matched skill
count and then an explicit priority derived from the saved level and score, and
include the matched skills and evidence values. No skills or matching topics
returns an empty list; the response reports whether any tracked skills were
available. It does not call a model or fetch an external source.

All routes require authentication.

`GET /learning/skills/{skill_id}/progress` returns the user's saved level,
assessment counts, currently completed-task evidence, revision counts and next
scheduled review. It also returns a level suggestion derived from the latest
assessment score using the published 0–5 score bands. The suggestion is
read-only and never changes the user's chosen level.

`GET /learning/plans/{plan_id}` includes a `progress` roll-up, and
`GET /learning/plans/{plan_id}/progress` returns the same read-only projection:
step counts and completion percentage, assessment count and latest score, and
scheduled/completed/skipped review counts with the next scheduled review date.
The roll-up reports saved records only; it does not change the plan status or
the user-managed skill level.

Learning steps created by `/learning/plans/{plan_id}/steps` return an optional
`task_id` link. `POST /learning/steps/{step_id}/task` creates a normal central
task from a project-scoped practice step, with its initial task event and a
back-link persisted atomically. It returns `{"task": <TaskRead>, "created":
true}` on first creation and the same task with `created: false` on a retry.
Personal plans have no project task scope and return `409
LEARNING_TASK_REQUIRES_PROJECT`. Task execution still uses the regular task and
approval-gated execution workflow.

All routes require authentication. Project filters include personal skills in
that project's view. A revision can link to an optional plan and one of its
steps; a task evidence link must reference a completed task in the same scope.

### `GET /learning/revisions?project_id=<id>&status=SCHEDULED`

Returns revisions in due-date order. Status filters are `SCHEDULED`,
`COMPLETED` and `SKIPPED`.

### `POST /learning/revisions`

```json
{"skill_id":"skill_…","plan_id":"learn_…","step_id":"step_…",
 "title":"Review async functions","due_at":"2027-01-15","notes":"Use retrieval practice"}
```

`plan_id` and `step_id` are optional. A step requires a plan and must belong to
it. For a future review date, the API atomically creates a linked reminder for
09:00 in the laptop's local time zone; the response includes its `reminder_id`.
A past date remains a revision record without a new reminder. `PATCH
/learning/revisions/{id}` closes a scheduled item with
`{"status":"COMPLETED"}` or `{"status":"SKIPPED"}`. Closed items cannot be
changed again. Closing a revision atomically cancels a reminder that is still
scheduled; a delivered reminder remains in the inbox.

### `GET /learning/assessments?skill_id=<id>`

Returns score and reflection history, newest first.

### `POST /learning/assessments`

```json
{"skill_id":"skill_…","plan_id":"learn_…","task_id":"tsk_…",
 "score":82,"summary":"Completed the practice task without help."}
```

Plan and task links are optional. When supplied, the plan and task must match
the skill's project scope, and task evidence must be `COMPLETED`. Scores and
notes are evidence records; they do not silently change the user-managed skill
level.

### `POST /learning/assessments/{assessment_id}/schedule-review`

Schedules a spaced review using the newest assessment for that skill. The
score-to-quality mapping is explicit: `0–34 → 0`, `35–49 → 1`, `50–64 → 2`,
`65–79 → 3`, `80–89 → 4`, and `90–100 → 5`. The service applies the SM-2 ease
factor update (minimum 1.3); quality below 3 resets repetitions and schedules
one day later, while successful repetitions use intervals of 1 day, 6 days,
then the prior interval multiplied by ease and rounded to the nearest day.

```json
{
  "revision": { "id": "rev_…", "assessment_id": "assess_…", "due_at": "2026-12-09", "interval_days": 1, "review_quality": 4, "repetitions": 1 },
  "review": { "quality": 4, "repetitions": 1, "interval_days": 1, "ease_factor": 2.5, "next_due_at": "2026-12-09" },
  "created": true
}
```

The state update, revision, linked 09:00 local reminder (when the project is
active), and event are written atomically. Retrying the same assessment returns
the existing schedule with `created: false`. A non-latest assessment returns
`409 LEARNING_ASSESSMENT_STALE`; an existing open revision returns
`409 LEARNING_REVIEW_ALREADY_SCHEDULED`. Complete or skip the open revision,
record fresh assessment evidence, and schedule from that new assessment to
advance. Assessment history includes `is_latest`, `revision_id`, `review_due_at`
and `review_status` for client integration.

## Quality Centre

The owner-authenticated fixed profiles are listed by `GET /quality/profiles`.
`POST /quality/runs` accepts only `backend_tests`, `frontend_lint`, or
`frontend_build`; history is available through `GET /quality/runs`, and one
record through `GET /quality/runs/{run_id}`. Arbitrary commands are rejected.
The backend pytest profile has a 20-minute process limit, matching the observed
full-suite runtime on the target laptop. A persisted `RUNNING` row is treated as
abandoned only after 25 minutes, so an ordinary long full-suite run is not
misreported as stale while it is still executing.
Before pytest starts, the backend profile parses Python sources under
`backend/app` and `backend/tests` with the standard-library AST parser. It does
not import or execute those files.

Each run record includes a `diagnostics` object with `classification`, `summary`,
`findings`, and `next_step`. Findings are bounded lines extracted from the
already-redacted runner output (up to 12 lines of 500 characters). The endpoint
does not infer a root cause or generate a fix. The original bounded output stays
available as `output_text` for review. A `comparison` object compares the actual
run status with the immediately prior persisted run of the same profile using
SQLite insertion order. It labels `REGRESSION`, `RECOVERED`,
`CONTINUING_FAILURE`, `NO_CHANGE`, `STATUS_CHANGED`, or `FIRST_RUN`; it compares
profile outcomes for all profiles. Backend pytest runs also return
`test_regression`: `current_failures` and `previous_failures` contain observed
pytest node IDs, while `introduced` and `resolved` are populated only when both
the current and prior outputs contain an observable pytest result. A syntax
failure or interrupted run is not treated as an empty passing baseline. The
other fixed profiles report `{"applicable":false}` because they have no test
node IDs to compare.

## Opportunity discovery

`GET /opportunities/discover?query=<text>&limit=50&offset=0` explicitly requests the
public upcoming-event JSON feed published by [Hack Club Hackathons](https://hackathons.hackclub.com/data/).
The source requires attribution, included with the response. Results are
filtered locally by title and location and paginated by `limit` (1–100) and
`offset` (0–10,000). A five-minute in-process cache limits
repeat requests; after a network error, stale cached results are labeled
`STALE`, and an empty/unavailable source is labeled `UNAVAILABLE`. The endpoint
does not fail the dashboard request or manufacture fallback listings.

Each item carries its source event ID, listing URL, supplied event start/end,
and any supplied location/format fields. A registration/application deadline
and eligibility are `null` because the source does not provide them. Non-HTTPS
or malformed listing URLs and incomplete records are skipped. `saved_opportunity_id`
links an exact canonical URL already stored in the local M08 tracker. Data is
not persisted until the user saves it through `POST /opportunities`; there is
no background crawler or required cloud service.

## Not implemented yet

Desktop shell (Tauri) and the Android controller app. See
[m01-implementation-plan.md](m01-implementation-plan.md) for why, and
[roadmap.md](roadmap.md) for what comes next.

## Local releases

`POST /releases` accepts an optional `version`, `release_notes` (up to 4,000
characters), and `build_target_id`. Omit the target id to build the Developer OS
frontend; select a saved target to package another approved local Vite project.
The release still requires the latest backend tests, frontend lint and frontend
build profiles to have passed. Builds go to a temporary staging directory.
Notes are trimmed, saved with the release record, included with the build target
name in the downloaded ZIP's `release-manifest.json`, and returned by release
detail/list APIs. Existing releases migrate with empty notes and the default
target label. Notes are omitted from audit and event metadata.

Laptop-owner build-target APIs:

- `GET /releases/targets` lists saved targets.
- `POST /releases/targets` creates one from `{"name":"My app",
  "workspace_path":"C:\\work\\my-app"}`.
- `PATCH /releases/targets/{id}` replaces its name and path.
- `DELETE /releases/targets/{id}` removes the target; release history retains
  the recorded target name.

Targets must resolve inside a configured workspace and contain a `package.json`
with a build script plus a locally installed Vite CLI. The runner launches that
Vite CLI with an isolated output path; it does not execute raw command strings
from the API. Audit/event metadata contains target identifiers but no workspace
path. Duplicate names return `409 BUILD_TARGET_NAME_EXISTS`, missing targets
return `404 BUILD_TARGET_NOT_FOUND`, and disallowed paths return
`400 BUILD_TARGET_PATH_NOT_ALLOWED`.

`GET /releases/retention` previews older artifacts that could be removed under
the current keep-last policy (default 20). `PUT /releases/retention` sets
`{"keep_last":10}` (1–100). `POST /releases/retention/prune` requires both
`{"confirm":true,"preview_token":"<token from the latest preview>"}`.
Confirmation is rejected if the candidate set or policy changed after preview;
pruning removes at most 200 older ZIPs per call, only when their real path is
inside the app's runtime releases folder. Release rows, hashes, versions and
build history remain. Refresh the preview before each subsequent batch.
