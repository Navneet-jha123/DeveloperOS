# Security

## Current posture (Phase 1 + M01)

The backend is still a **personal, single-user service**, but it is no longer
unauthenticated. Everything except three probes requires a bearer token, and
remote access is designed to travel over a private overlay network rather than
the open internet.

What is true today:

* Every route requires an `Authorization: Bearer` token except `GET /health`,
  `GET /health/ready` and `GET /agent/health`.
* Tokens are stored as SHA-256 hashes. Passwords are stored as scrypt hashes.
  The database never holds a usable secret.
* The first owner password is generated once at startup and written to
  `%LOCALAPPDATA%\DeveloperOS\secrets\bootstrap.txt`, which you delete after
  the first login.
* Remote devices pair with a short-lived, single-use code and receive their own
  token, which is revocable.
* Operations that run code require an approval bound to the exact parameters.
* Backups are hashed and verified by restore before being trusted.

**Binding rule:** the server binds to `127.0.0.1`. To reach it from a phone,
put both devices on a private overlay network (Tailscale/WireGuard free tier) and
connect to the laptop's overlay address. **Never** port-forward, never put it on
`0.0.0.0`, never expose it through a public tunnel. This is the single most
important rule in this document.

If you do expose it beyond loopback, do it only over HTTPS. The event socket
carries its token in the query string (a browser cannot set headers on a
WebSocket handshake), so plaintext HTTP on an untrusted network would leak it.

## Autonomy model

The platform uses **controlled automation**. The default is: propose, then wait
for approval. The following actions must always require explicit human approval
before they can proceed:

| Action | Risk |
|---|---|
| Deleting important files | CRITICAL |
| Executing commands outside the allowlist | HIGH |
| Changing security permissions | CRITICAL |
| Installing software or AI models | HIGH |
| Publishing social content | HIGH |
| Submitting applications | HIGH |
| Changing connected account settings | HIGH |
| Financial actions | CRITICAL |
| Any irreversible change | CRITICAL |

The gate is real, not decorative. Submitting a prompt without an approval
returns `428 APPROVAL_REQUIRED` and **dispatches nothing**. The approval is
bound to a fingerprint of the exact operation parameters, so approving one
prompt cannot authorise a different one, a different workspace, or a different
number of tokens. Approvals expire, are single-use, and are consumed atomically.

## Approval guarantees

| Guarantee | How it is enforced |
|---|---|
| Bound to exact parameters | `operation_fingerprint(operation, parameters)` stored on the row; recomputed and compared on consumption |
| Single use | `consumed_at` set inside the same transaction that dispatches; a second attempt raises |
| Cannot be replayed | Consuming a consumed approval is a conflict, not a silent no-op |
| Expires | `expires_at` checked at approval and again at consumption |
| Rejection is final | A rejected approval can never authorise work |
| Prompt text not stored | Only `prompt_sha256` is kept in the approval row |

## Non-negotiable rules

1. **No unrestricted terminal.** Execution goes through the OpenCode adapter
   with a fixed set of operations. There is no endpoint that accepts an
   arbitrary command string.
2. **No plaintext credentials.** Secrets live outside the repository. `.env`
   files are git-ignored. Nothing secret is written to Dropbox, logs or the
   audit trail.
3. **No automatic spending.** Nothing in the system may incur cost. There is no
   payment integration and there will not be one.
4. **Audit everything significant.** Every mutating operation writes to
   `audit_logs` with actor, action, entity and outcome.
5. **Fail closed.** Unknown state is treated as unsafe: interrupted tasks are
   frozen, not retried; unknown transitions are rejected, not coerced.
6. **No secrets in error responses.** Internal exception text is logged, never
   returned to the client.
7. **Prompts are untrusted data.** Text submitted from a phone is treated as
   input to a model, never as instructions to the platform. It cannot change
   permissions, approval state, or which workspace is written to.

## Threat model (personal, single-user)

| Threat | Exposure now | Mitigation |
|---|---|---|
| Malicious website in a local browser hitting the API | Token required; CORS restricted | Bearer token, no cookies, so no CSRF surface |
| Someone on the same Wi-Fi | Loopback bind; overlay network for remote | Private overlay, no port forwarding, no public tunnel |
| Phone stolen | Device token, revocable | Revocation kills every session the device held; a device cannot revoke other devices or restore backups |
| Compromised phone tries to escalate | Device tokens are restricted | Pairing-code creation, device listing/revocation and database restore are laptop-only (`403 DEVICE_SESSION_FORBIDDEN`) |
| Dropbox account compromise | Only code/docs sync; no DB, no secrets | Never store secrets or the live DB in Dropbox |
| Disk failure | Verified, manifest-backed backups | Hash + integrity check + restore verification before a backup is trusted |
| Laptop theft | Full-disk encryption is an OS concern | Enable BitLocker separately |
| Malicious task payload | Approval-gated, path-checked | Workspace path must resolve inside an approved root |
| Path traversal through a symlink or `..` | Rejected before anything is written | `resolve_within` compares resolved real paths, not string prefixes |
| Stolen database file | Contains hashes, not secrets | Tokens are SHA-256; passwords are scrypt; the DB alone does not grant access |

## Data handling

* **In the database:** project metadata, task records, execution records, event
  history, audit trail, approval records. No large media — file references and
  metadata only. Prompts are stored on the execution (needed to resume a
  conversation) but only as a hash on the approval.
* **In Dropbox:** code and documentation. The live database, venv, caches and
  backups stay under `%LOCALAPPDATA%\DeveloperOS`.
* **In logs:** identifiers and actions. No request bodies, no tokens.
* **In secrets:** the bootstrap password and the local OpenCode password
  (`service.json`), both under `%LOCALAPPDATA%` and never in the repository.

## Audit trail

`audit_logs` is append-only by convention: nothing in the codebase updates or
deletes rows. Entries are written for project create/update/archive, task
create/update/transition/cancel, login, logout, pairing, revocation, approval
decisions, execution dispatch/cancel, backup create/verify/restore, and startup
reconciliation. A failed audit write is logged but never rolls back the business
operation, so a full or locked disk cannot block the API.

## What is still missing (honest list)

* **No HTTPS termination.** TLS is the overlay network's job until a reverse
  proxy is added. Do not use the API over an untrusted network without it.
* **No rate limiting.** Login lockout exists per account; there is no global
  request throttle.
* **No encryption at rest** beyond whatever the OS provides.
* **No multi-user support.** One owner account; roles exist in the schema but
  only `owner` is used.
* **No Tauri or Android client**, so there is no code-signing story yet.
* **Backups are not encrypted** before landing in a target folder. The current
  default target is local, outside Dropbox.

## If something looks wrong

1. Stop the backend (`Ctrl+C` in its terminal).
2. Revoke the suspect device from the laptop dashboard, or delete the token row
   directly, so a stolen phone stops working.
3. Copy `%LOCALAPPDATA%\DeveloperOS\data\developer_os.db` aside before
   touching anything.
4. Run `PRAGMA integrity_check` (the `/api/v1/health/ready` endpoint reports it).
5. Check `%LOCALAPPDATA%\DeveloperOS\logs\developer_os.log`.
6. Review `audit_logs` for unexpected actors or actions.
7. If credentials may have leaked, delete `secrets/bootstrap.txt` and reset the
   owner password; then revoke every device.
