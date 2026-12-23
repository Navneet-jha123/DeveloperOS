/** Backups: create, verify, restore. Restore is laptop-only by design. */

import { useState } from "react";
import { ApiError, api, type Backup } from "../api";
import { useAppData } from "../data/store";
import { ago, bytes } from "../lib/format";
import { Icon } from "../components/Icons";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  CopyButton,
  Dialog,
  EmptyState,
  Field,
} from "../components/ui";

export function BackupsPage({
  notify,
  isDeviceSession,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
  isDeviceSession: boolean;
}) {
  const { backups, applyBackup, refresh, loaded } = useAppData();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [restoreTarget, setRestoreTarget] = useState<Backup | null>(null);
  const [confirmText, setConfirmText] = useState("");
  const [restoring, setRestoring] = useState(false);
  const [restartNote, setRestartNote] = useState<string | null>(null);

  const create = async () => {
    setCreating(true);
    setError(null);
    try {
      const backup = await api.createBackup("dashboard");
      applyBackup(backup);
      notify({ tone: "ok", title: "Backup created", body: `${backup.filename.split(/[\\/]/).pop()} · ${bytes(backup.bytes)}` });
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setCreating(false);
    }
  };

  const verify = async (backup: Backup) => {
    setBusyId(backup.id);
    setError(null);
    try {
      const result = await api.verifyBackup(backup.id);
      notify({
        tone: result.verified ? "ok" : "danger",
        title: result.verified ? "Backup verified" : "Backup failed verification",
        body: `integrity ${result.integrity_check} · hash ${result.hash_match ? "matches" : "differs"}`,
      });
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusyId(null);
    }
  };

  const restore = async () => {
    if (!restoreTarget) return;
    setRestoring(true);
    setError(null);
    try {
      const result = await api.restoreBackup(restoreTarget.id);
      setRestartNote(
        result.restart_required
          ? `Restored. Restart the backend so it reopens the database. A safety copy was written to ${result.safety_copy}`
          : `Restored. Safety copy: ${result.safety_copy}`,
      );
      notify({ tone: "warn", title: "Database restored", body: "Restart the backend to continue." });
      setRestoreTarget(null);
      setConfirmText("");
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setRestoring(false);
    }
  };

  return (
    <div className="page">
      {restartNote ? (
        <Banner tone="warn" title="Restart required">
          {restartNote}
        </Banner>
      ) : null}

      {error ? (
        <Banner tone="danger" title="Action failed">
          {error}
        </Banner>
      ) : null}

      {isDeviceSession ? (
        <Banner tone="info" title="Restore is laptop-only">
          Creating and verifying backups works from a phone. Replacing the live database does not, because a
          restore with no keyboard in front of you is the mistake the confirmation word exists to prevent.
        </Banner>
      ) : null}

      <Card>
        <CardHead
          title="Database snapshots"
          subtitle="SQLite online backup API · hashed and integrity-checked"
          icon={<Icon.database size={15} />}
          actions={
            <Button
              variant="primary"
              size="sm"
              icon={<Icon.download size={13} />}
              onClick={() => void create()}
              loading={creating}
            >
              Create verified backup
            </Button>
          }
        />

        {backups.length === 0 ? (
          <EmptyState
            icon={<Icon.database size={18} />}
            title={!loaded ? "Loading backups" : "No backups yet"}
            body="A snapshot is a consistent copy of the live database, verified by restoring it into a scratch file and running an integrity check."
            action={
              <Button variant="primary" size="sm" onClick={() => void create()} loading={creating}>
                Create the first backup
              </Button>
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Snapshot</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">Size</th>
                  <th scope="col">Created</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {backups.map((backup) => (
                  <tr key={backup.id}>
                    <td data-label="Snapshot">
                      <div className="row" style={{ gap: 6 }}>
                        <span className="mono text-xs" title={backup.id}>
                          {backup.filename.split(/[\\/]/).pop()}
                        </span>
                        {backup.sha256 ? <CopyButton text={backup.sha256} label="Copy SHA-256" /> : null}
                      </div>
                      {backup.sha256 ? <div className="backup-hash">{backup.sha256}</div> : null}
                    </td>
                    <td data-label="Status">
                      <Badge value={backup.status} />
                      {backup.integrity_check ? (
                        <div className="text-xs text-muted">integrity {backup.integrity_check}</div>
                      ) : null}
                    </td>
                    <td data-label="Size" className="num">
                      {bytes(backup.bytes)}
                    </td>
                    <td data-label="Created">
                      <span className="text-xs text-muted">{ago(backup.created_at)}</span>
                      {backup.verified_at ? (
                        <div className="text-xs text-muted">verified {ago(backup.verified_at)}</div>
                      ) : null}
                    </td>
                    <td>
                      <div className="row" style={{ justifyContent: "flex-end" }}>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => void verify(backup)}
                          loading={busyId === backup.id}
                        >
                          Verify
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={isDeviceSession}
                          title={isDeviceSession ? "Restore requires a laptop session" : "Replace the live database"}
                          onClick={() => {
                            setRestoreTarget(backup);
                            setConfirmText("");
                          }}
                        >
                          Restore
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Dialog
        open={restoreTarget !== null}
        onClose={() => {
          setRestoreTarget(null);
          setConfirmText("");
        }}
        title="Replace the live database?"
        footer={
          <>
            <Button
              variant="danger"
              icon={<Icon.alert size={14} />}
              onClick={() => void restore()}
              loading={restoring}
              disabled={confirmText.trim().toUpperCase() !== "RESTORE"}
            >
              Restore now
            </Button>
            <span className="spacer" />
            <Button
              variant="ghost"
              onClick={() => {
                setRestoreTarget(null);
                setConfirmText("");
              }}
            >
              Cancel
            </Button>
          </>
        }
      >
        {restoreTarget ? (
          <div className="confirm-body">
            <p>
              This replaces the live database with{" "}
              <span className="mono">{restoreTarget.filename.split(/[\\/]/).pop()}</span> from{" "}
              {ago(restoreTarget.created_at)} ({bytes(restoreTarget.bytes)}).
            </p>
            <div className="danger-note">
              <Icon.alert size={14} />
              <span>
                Everything recorded since that snapshot is lost. A pre-restore safety copy is always written
                first, so this is itself recoverable. The backend must be restarted afterwards.
              </span>
            </div>
            <Field
              label='Type "RESTORE" to confirm'
              htmlFor="restore-confirm"
              hint="The backend checks this literal before touching any file."
            >
              <input
                id="restore-confirm"
                value={confirmText}
                onChange={(event) => setConfirmText(event.target.value)}
                placeholder="RESTORE"
                autoComplete="off"
                spellCheck={false}
              />
            </Field>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
