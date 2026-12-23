# Dropbox integration

**Status: design only. Nothing is uploaded automatically. The first backup
requires explicit user approval.**

## 2. Why the repository is in Dropbox but the data is not

The project directory is `C:\Users\YourName\Dropbox\DeveloperOS`, chosen by the
user so code and docs sync automatically across devices. That is a good fit for
text files. It is a bad fit for:

| Item | Why it stays out of Dropbox |
|---|---|
| `developer_os.db` | SQLite writes in place; syncing a file mid-write produces a torn copy. WAL sidecars (`-wal`, `-shm`) must be copied with the DB or not at all. Dropbox would sync them independently. |
| `venv\` | Tens of thousands of small files, machine-specific paths, zero reuse value. |
| `node_modules\`, build caches | Same, and huge. |
| Logs, temp files | High churn, no archival value, wastes bandwidth on a poor connection. |
| `.git` during operations | Dropbox can observe a half-written index and upload it. |

So: **code and documentation sync; runtime state does not.** Runtime state lives
in `%LOCALAPPDATA%\DeveloperOS` (see [architecture.md](architecture.md)).

## 3. What goes in Dropbox

```
C:\Users\YourName\Dropbox\DeveloperOS\
├── README.md          what may and may not be stored here
├── docs\              mirror of the project's documentation
├── backups\           database snapshots + manifests (Phase 2)
├── snapshots\         full-project recovery snapshots (Phase 2)
└── exports\           release artefacts, zipped builds (Phase 2)
```

Never in Dropbox: credentials, API keys, tokens, `.env` files, private keys,
unencrypted secrets, the live database, venvs, or anything containing personal
data that is not already public.

## 4. Backup design (Phase 2)

### 4.1 Provider-agnostic core

Dropbox must be replaceable. The core application never imports a Dropbox SDK.
It talks to an interface:

```python
class BackupTarget(Protocol):
    name: str
    def put(self, relative_path: str, data: bytes, *, sha256: str) -> None: ...
    def exists(self, relative_path: str, *, sha256: str) -> bool: ...
    def list(self, prefix: str) -> list[RemoteEntry]: ...
    def delete(self, relative_path: str) -> None: ...
```

Implementations:

| Target | Mechanism | Cost |
|---|---|---|
| `DropboxTarget` | The Dropbox **desktop client folder** — write a file into `Dropbox\DeveloperOS\backups\` and let the client sync it. No API key, no OAuth, no quota API. | ₹0 |
| `LocalFolderTarget` | Any path, including an external drive | ₹0 |
| `WebDavTarget` | Optional, later | ₹0 on self-hosted |

**Deliberate choice: use the synced folder, not the HTTP API.** The Dropbox API
would require an app registration, OAuth token storage and an internet
round-trip — all of which fail exactly when the connection is bad, which is the
stated condition. Writing to the synced folder works offline: the file lands
locally, and Dropbox uploads it whenever connectivity returns. That also gives
free resumability, since the client handles retries.

Consequence: the app cannot see upload progress or verify the remote copy. It
verifies the *local* file and trusts the client. That trade-off is acceptable
for a personal backup and is documented rather than hidden.

### 4.2 What a backup contains

A database backup is produced with SQLite's online backup API
(`sqlite3.Connection.backup`), never by copying the file while it is open. That
yields a consistent single-file snapshot including WAL contents.

```
backups/
└── 2026-12-06T14-30-00Z/
    ├── manifest.json
    ├── developer_os.db          (consistent snapshot)
    └── docs.zip                 (optional, documentation bundle)
```

### 4.3 Manifest

```json
{
  "manifest_version": 1,
  "backup_id": "2026-12-06T14-30-00Z",
  "created_at": "2026-12-06T14:30:00.000+00:00",
  "app_version": "0.1.0",
  "schema_version": 2,
  "reason": "manual",
  "source": {"host": "laptop", "db_path": "…developer_os.db"},
  "files": [
    {"path": "developer_os.db", "bytes": 98304,
     "sha256": "…", "integrity_check": "ok"}
  ],
  "counts": {"projects": 3, "tasks": 27, "task_events": 118},
  "encrypted": false,
  "notes": ""
}
```

`integrity_check` records the result of `PRAGMA integrity_check` taken on the
snapshot before it was published. A manifest without `"ok"` is a failed backup,
not a backup.

### 4.4 Integrity and verification

1. Snapshot via the SQLite backup API into a temp file.
2. Run `PRAGMA integrity_check` on the snapshot.
3. Compute SHA-256 of the snapshot.
4. Write `manifest.json` **last**, after the payload — so a manifest present
   implies a complete backup.
5. On restore, recompute the hash and compare before opening the database.
6. Never overwrite an existing backup directory; collisions get a `-2` suffix.

### 4.5 Incremental and resumable behaviour

* **Deduplicate by content hash.** Before writing, check whether a file with the
  same `sha256` already exists under the target prefix. Unchanged large files
  are skipped entirely, so Dropbox does not re-upload them.
* **Small text is cheap, so it is written whole.** Manifests are a few KB.
* **Large artefacts (releases, media) are chunked** into fixed-size parts with
  per-part hashes, written under `exports/<release>/parts/`. A partial upload
  resumes by skipping parts whose hash is already present.
* **Atomic publish.** Write to `<name>.partial`, then rename. A half-written
  file is never mistaken for a good one.
* **Retention.** Keep the last N (default 10) database snapshots, delete older
  ones only after a newer verified backup exists. Deletion requires the same
  explicit approval as any other destructive action.

### 4.6 Scheduling (Phase 2, opt-in)

* Manual only at first. The user triggers each backup explicitly.
* Later: a daily backup on application start, skipped if the last successful
  backup is under 24 hours old.
* Never backup while the database is mid-migration.

### 4.7 Offline behaviour

The whole point of writing to the synced folder is that it works offline:

* No internet → file lands locally, client syncs later.
* Dropbox not running → same.
* Dropbox uninstalled → `LocalFolderTarget` still works.
* **The backend never imports Dropbox code and never fails because Dropbox is
  unavailable.** A failed backup is reported and retried later; it never blocks
  task processing.

## 5. Restore procedure (Phase 2, documented now)

1. Stop the backend.
2. Verify the chosen snapshot's SHA-256 against its manifest.
3. Move the current database aside (never delete it).
4. Copy the snapshot to `%LOCALAPPDATA%\DeveloperOS\data\developer_os.db`.
5. Delete stale `-wal` and `-shm` sidecars.
6. Start the backend; `/api/v1/health/ready` must report the expected schema
   version and `integrity: ok`.

A restore is always performed on a copy. The previous database is retained until
the restored one has been verified.

## 6. Limits and risks

| Risk | Mitigation |
|---|---|
| Basic plan quota | Documents and a handful of DB snapshots only; no media in Dropbox |
| Bandwidth on a poor connection | Hash-based dedupe; snapshots are small (tens of KB to a few MB) |
| Dropbox changes terms or disappears | Provider interface; `LocalFolderTarget` as fallback; nothing critical exists only in Dropbox |
| Concurrent edits by two devices | Code is Git-managed; conflicts are resolved in Git, not by Dropbox |
| Silent sync failure | Manifest records local state; a Phase 2 integrity check compares local and remote listings |
| Account compromise | No secrets, no database, no personal data in Dropbox |

## 7. Phase 1 deliverables

* [x] Inspected the client, process state, folder and account
* [x] Created `Dropbox\DeveloperOS\` with `docs\`, `backups\`, `snapshots\`, `exports\`
* [x] Documented this design
* [x] Confirmed no pre-existing file was modified
* [ ] **Automatic uploads — deliberately not implemented**
* [ ] **First backup — requires explicit user approval**
