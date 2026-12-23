/** Settings: devices, connection, appearance. Every control writes something real. */

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError, api, getBaseUrl, setBaseUrl, type AuditRecord, type Device, type ResourceSample, type ResourceSnapshot, type ResourceThresholds, type SystemErrorItem } from "../api";
import { useAppData } from "../data/store";
import { endSession } from "../lib/session";
import { ago, shortId, until } from "../lib/format";
import { Icon } from "../components/Icons";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardBody,
  CardHead,
  CopyButton,
  Dialog,
  EmptyState,
  Field,
  Switch,
} from "../components/ui";

export function SettingsPage({
  notify,
  theme,
  onTheme,
  motion,
  onMotion,
  density,
  onDensity,
  isDeviceSession,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
  theme: "dark" | "light";
  onTheme: (next: "dark" | "light") => void;
  motion: boolean;
  onMotion: (next: boolean) => void;
  density: "comfortable" | "compact";
  onDensity: (next: "comfortable" | "compact") => void;
  isDeviceSession: boolean;
}) {
  const { devices, status, readiness, refresh, connection } = useAppData();
  const [baseUrl, setBase] = useState(getBaseUrl());
  const [urlBusy, setUrlBusy] = useState(false);
  const [pairOpen, setPairOpen] = useState(false);
  const [pairCode, setPairCode] = useState<{ code: string; expires_at: string } | null>(null);
  const [pairBusy, setPairBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<Device | null>(null);
  const [resources, setResources] = useState<ResourceSnapshot | null>(null);
  const [resourceError, setResourceError] = useState<string | null>(null);
  const [resourceHistory, setResourceHistory] = useState<ResourceSample[]>([]);
  const [resourceHistoryError, setResourceHistoryError] = useState<string | null>(null);
  const [resourceThresholds, setResourceThresholds] = useState<ResourceThresholds | null>(null);
  const [resourceThresholdDraft, setResourceThresholdDraft] = useState({ memory: "", disk: "" });
  const [resourceThresholdError, setResourceThresholdError] = useState<string | null>(null);
  const [resourceThresholdsLoading, setResourceThresholdsLoading] = useState(false);
  const [resourceThresholdsSaving, setResourceThresholdsSaving] = useState(false);
  const [resourcesLoading, setResourcesLoading] = useState(false);
  const [systemErrors, setSystemErrors] = useState<SystemErrorItem[]>([]);
  const [systemErrorsLoading, setSystemErrorsLoading] = useState(false);
  const [systemErrorsError, setSystemErrorsError] = useState<string | null>(null);
  const [systemErrorAction, setSystemErrorAction] = useState<string | null>(null);
  const [auditRecords, setAuditRecords] = useState<AuditRecord[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState<string | null>(null);
  const loadResourceThresholds = useCallback(async () => {
    setResourceThresholdsLoading(true);
    try {
      const thresholds = await api.resourceThresholds();
      setResourceThresholds(thresholds);
      setResourceThresholdDraft({
        memory: thresholds.metrics.memory_used_percent?.threshold_percent.toString() ?? "",
        disk: thresholds.metrics.disk_used_percent?.threshold_percent.toString() ?? "",
      });
      setResourceThresholdError(null);
    } catch (cause) {
      setResourceThresholdError(cause instanceof ApiError ? cause.message : "Resource alert settings unavailable.");
    } finally {
      setResourceThresholdsLoading(false);
    }
  }, []);

  const loadResources = useCallback(async (saveSample = false) => {
    setResourcesLoading(true);
    try {
      setResources(saveSample ? await api.sampleResources() : await api.resources());
      setResourceError(null);
      if (saveSample) void loadResourceThresholds();
    } catch (cause) {
      setResourceError(cause instanceof ApiError ? cause.message : "Resource snapshot unavailable.");
    }
    try {
      const history = await api.resourceSamples(10);
      setResourceHistory(history.items);
      setResourceHistoryError(null);
    } catch (cause) {
      setResourceHistoryError(cause instanceof ApiError ? cause.message : "Resource history unavailable.");
    } finally {
      setResourcesLoading(false);
    }
  }, [loadResourceThresholds]);

  useEffect(() => { void loadResources(); }, [loadResources]);
  useEffect(() => { void loadResourceThresholds(); }, [loadResourceThresholds]);

  const saveResourceThresholds = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setResourceThresholdsSaving(true);
    try {
      const saved = await api.updateResourceThresholds({
        memory_used_percent: resourceThresholdDraft.memory.trim() ? Number(resourceThresholdDraft.memory) : null,
        disk_used_percent: resourceThresholdDraft.disk.trim() ? Number(resourceThresholdDraft.disk) : null,
      });
      setResourceThresholds(saved);
      setResourceThresholdDraft({
        memory: saved.metrics.memory_used_percent?.threshold_percent.toString() ?? "",
        disk: saved.metrics.disk_used_percent?.threshold_percent.toString() ?? "",
      });
      setResourceThresholdError(null);
      notify({
        tone: "ok",
        title: saved.changed
          ? saved.configured_count ? "Resource alerts saved" : "Resource alerts disabled"
          : "Resource alert thresholds unchanged",
        body: "Alerts are generated from local memory and disk samples.",
      });
    } catch (cause) {
      setResourceThresholdError(cause instanceof ApiError ? cause.message : "Resource alert settings could not be saved.");
    } finally {
      setResourceThresholdsSaving(false);
    }
  };

  const loadSystemErrors = useCallback(async () => {
    setSystemErrorsLoading(true);
    try {
      const page = await api.systemErrors(true, 50);
      setSystemErrors(page.items);
      setSystemErrorsError(null);
    } catch (cause) {
      setSystemErrorsError(cause instanceof ApiError ? cause.message : "Recovery items could not be loaded.");
    } finally {
      setSystemErrorsLoading(false);
    }
  }, []);

  useEffect(() => { void loadSystemErrors(); }, [loadSystemErrors]);

  const loadAudit = useCallback(async () => {
    setAuditLoading(true);
    try {
      setAuditRecords((await api.systemAudit(20)).items);
      setAuditError(null);
    } catch (cause) {
      setAuditError(cause instanceof ApiError ? cause.message : "Audit history could not be loaded.");
    } finally {
      setAuditLoading(false);
    }
  }, []);

  useEffect(() => { if (!isDeviceSession) void loadAudit(); }, [isDeviceSession, loadAudit]);

  const acknowledgeSystemError = async (item: SystemErrorItem) => {
    const key = `${item.kind}:${item.id}`;
    setSystemErrorAction(key);
    try {
      const acknowledgement = await api.acknowledgeSystemError(item.kind, item.id);
      setSystemErrors((items) => items.filter((entry) => entry.kind !== item.kind || entry.id !== item.id));
      setSystemErrorsError(null);
      notify({
        tone: "ok",
        title: acknowledgement.created ? "Failure marked reviewed" : "Failure was already reviewed",
        body: `${item.kind} · ${shortId(item.id)}`,
      });
    } catch (cause) {
      setSystemErrorsError(cause instanceof ApiError ? cause.message : "This failure could not be acknowledged.");
    } finally {
      setSystemErrorAction(null);
    }
  };

  const saveUrl = async () => {
    setUrlBusy(true);
    try {
      setBaseUrl(baseUrl);
      await refresh();
      notify({ tone: "ok", title: "Backend URL saved", body: baseUrl });
    } catch {
      notify({ tone: "warn", title: "URL saved but the backend did not answer" });
    } finally {
      setUrlBusy(false);
    }
  };

  const mintCode = async () => {
    setPairBusy(true);
    setError(null);
    try {
      const result = await api.pairingCode();
      setPairCode({ code: result.code, expires_at: result.expires_at });
      setPairOpen(true);
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setPairBusy(false);
    }
  };

  const revoke = async () => {
    if (!revokeTarget) return;
    try {
      await api.revokeDevice(revokeTarget.id);
      notify({ tone: "warn", title: "Device revoked", body: revokeTarget.name });
      setRevokeTarget(null);
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    }
  };

  return (
    <div className="page">
      {error ? (
        <Banner tone="danger" title="Action failed">
          {error}
        </Banner>
      ) : null}

      <div className="settings-grid">
        {/* -------------------------------------------------------- appearance */}
        <Card>
          <CardHead title="Appearance" icon={<Icon.moon size={15} />} />
          <CardBody>
            <div className="setting-row">
              <div>
                <div className="setting-label">Colour theme</div>
                <div className="setting-hint">Applies immediately and is remembered on this device.</div>
              </div>
            </div>
            <div className="theme-options" style={{ paddingBottom: "var(--sp-3)" }}>
              {(
                [
                  ["dark", "Dark", ["#0a0b0f", "#111318", "#7c5cff"]],
                  ["light", "Light", ["#f5f5f8", "#ffffff", "#6742f0"]],
                ] as const
              ).map(([value, label, swatches]) => (
                <button
                  key={value}
                  type="button"
                  className="theme-option"
                  aria-pressed={theme === value}
                  onClick={() => onTheme(value)}
                >
                  <span className="theme-swatch" aria-hidden="true">
                    {swatches.map((colour) => (
                      <span key={colour} style={{ background: colour }} />
                    ))}
                  </span>
                  {label}
                </button>
              ))}
            </div>
            <div className="setting-row">
              <div>
                <div className="setting-label">Motion</div>
                <div className="setting-hint">
                  Turn off all transitions and tickers. Your OS setting is also respected.
                </div>
              </div>
              <Switch checked={motion} onChange={onMotion} label="Enable motion" />
            </div>
            <div className="setting-row">
              <div>
                <div className="setting-label">Compact density</div>
                <div className="setting-hint">Trims vertical spacing so more fits on a small screen.</div>
              </div>
              <Switch
                checked={density === "compact"}
                onChange={(next) => onDensity(next ? "compact" : "comfortable")}
                label="Compact density"
              />
            </div>
          </CardBody>
        </Card>

        {/* -------------------------------------------------------- connection */}
        <Card>
          <CardHead title="Connection" icon={<Icon.laptop size={15} />} />
          <CardBody>
            <Field
              label="Backend URL"
              htmlFor="settings-url"
              hint="Where the dashboard sends requests. Loopback on the laptop, or the laptop's private-network address from a phone."
            >
              <div className="row">
                <input
                  id="settings-url"
                  value={baseUrl}
                  onChange={(event) => setBase(event.target.value)}
                  spellCheck={false}
                  className="mono"
                  style={{ fontSize: "var(--fs-xs)" }}
                />
                <Button size="sm" onClick={() => void saveUrl()} loading={urlBusy}>
                  Save
                </Button>
              </div>
            </Field>

            <dl className="kv" style={{ marginTop: "var(--sp-4)" }}>
              <dt>Stream</dt>
              <dd>
                <span className="row" style={{ gap: 6 }}>
                  <span
                    className="pulse-dot"
                    style={{
                      color: connection === "live" ? "var(--ok)" : connection === "down" ? "var(--danger)" : "var(--warn)",
                    }}
                  />
                  {connection === "live" ? "connected" : connection === "down" ? "offline" : "reconnecting"}
                </span>
              </dd>
              <dt>Version</dt>
              <dd>{status ? `schema v${status.schema_version}` : "—"}</dd>
              <dt>Database</dt>
              <dd className="mono text-xs" style={{ wordBreak: "break-all" }}>
                {readiness?.database.path ?? "—"}
              </dd>
              <dt>Integrity</dt>
              <dd>{readiness?.database.integrity ?? "unknown"}</dd>
              <dt>Session</dt>
              <dd>{isDeviceSession ? "paired device" : "laptop"}</dd>
            </dl>
          </CardBody>
        </Card>

        {/* ------------------------------------------------------------ devices */}
        <Card>
          <CardHead
            title="Paired devices"
            subtitle={`${devices.filter((device) => device.status === "ACTIVE").length} active`}
            icon={<Icon.phone size={15} />}
            actions={
              <Button
                size="sm"
                variant="primary"
                icon={<Icon.key size={13} />}
                onClick={() => void mintCode()}
                loading={pairBusy}
                disabled={isDeviceSession}
                title={isDeviceSession ? "Only the laptop can create a pairing code" : "Create a one-time code"}
              >
                Pair a phone
              </Button>
            }
          />
          {devices.length === 0 ? (
            <EmptyState
              icon={<Icon.phone size={18} />}
              title="No devices paired"
              body={
                isDeviceSession
                  ? "Device management is laptop-only."
                  : "Create a one-time code on the laptop, then enter it on the phone."
              }
            />
          ) : (
            <ul className="list">
              {devices.map((device) => (
                <li className="list-item" key={device.id}>
                  <div className="list-item-main">
                    <div className="list-item-title">
                      {device.name} <span className="text-xs text-muted">· {device.platform}</span>
                    </div>
                    <div className="list-item-meta">
                      <span>paired {ago(device.paired_at)}</span>
                      <span>·</span>
                      <span>seen {ago(device.last_seen_at)}</span>
                      <span>·</span>
                      <span className="mono">{device.token_preview}</span>
                    </div>
                  </div>
                  <div className="list-item-trail">
                    <Badge value={device.status} />
                    {device.status === "ACTIVE" && !isDeviceSession ? (
                      <Button size="sm" variant="ghost" onClick={() => setRevokeTarget(device)}>
                        Revoke
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {/* ------------------------------------------------------------ session */}
        <Card>
          <CardHead title="Session" icon={<Icon.shield size={15} />} />
          <CardBody>
            <p className="text-sm text-muted" style={{ marginBottom: "var(--sp-3)" }}>
              Signing out revokes this token on the server. A paired device keeps its own token until it is
              revoked above.
            </p>
            <Button
              variant="danger"
              icon={<Icon.logout size={14} />}
              onClick={() => void endSession().then(() => window.location.reload())}
            >
              Sign out of this session
            </Button>
          </CardBody>
        </Card>

        <Card>
          <CardHead title="System resources" subtitle={resources ? `Snapshot ${resources.sampled_at}` : "On-demand local snapshot"} icon={<Icon.activity size={15} />} actions={<Button size="sm" variant="ghost" loading={resourcesLoading} onClick={() => void loadResources(true)}>Save sample</Button>} />
          <CardBody>
            {resourceError ? <p className="text-sm text-muted" role="status">{resourceError}</p> : resources ? <dl className="kv">
              <dt>Memory in use</dt><dd>{resources.memory.used_percent === null ? "Unavailable" : `${resources.memory.used_percent}%`}</dd>
              <dt>Available memory</dt><dd>{resources.memory.available_bytes === null ? "Unavailable" : `${(resources.memory.available_bytes / 1024 ** 3).toFixed(1)} GB`}</dd>
              <dt>Disk in use</dt><dd>{resources.storage.used_percent === null ? "Unavailable" : `${resources.storage.used_percent}%`}</dd>
              <dt>Developer OS data</dt><dd>{(resources.storage.developer_os_bytes / 1024 ** 2).toFixed(1)} MB</dd>
              <dt>Database</dt><dd>{(resources.storage.database_bytes / 1024 ** 2).toFixed(1)} MB</dd>
              <dt>Backups</dt><dd>{(resources.storage.backup_bytes / 1024 ** 2).toFixed(1)} MB</dd>
            </dl> : <p className="text-sm text-muted">Reading local resource counters…</p>}
            <p className="text-xs text-muted" style={{ marginTop: "var(--sp-3)" }}>The backend stores at most 1,000 samples. It samples every 15 minutes while running; saving a sample here records one immediately.</p>
            <form className="stack" onSubmit={(event) => void saveResourceThresholds(event)} style={{ marginTop: "var(--sp-4)" }}>
              <strong className="text-sm">Resource alert thresholds</strong>
              <p className="text-xs text-muted">Set a percentage from 5 to 100. Alerts trigger at or above the threshold and recover two percentage points below it. Leave a field blank to disable that metric.</p>
              {resourceThresholdError ? <p className="text-sm text-muted" role="alert" data-tone="danger">{resourceThresholdError}</p> : null}
              <div className="grid grid-2">
                <Field label="Memory used (%)" htmlFor="resource-memory-threshold" hint={resourceThresholds?.metrics.memory_used_percent ? `Last sampled state: ${resourceThresholds.metrics.memory_used_percent.breached ? "exceeded" : "normal"}${resourceThresholds.metrics.memory_used_percent.observed_percent === null ? " · no reading yet" : ` · ${resourceThresholds.metrics.memory_used_percent.observed_percent}%`}` : "Blank disables memory alerts."}>
                  <input id="resource-memory-threshold" className="input" type="number" min={5} max={100} step={0.1} value={resourceThresholdDraft.memory} onChange={(event) => setResourceThresholdDraft((draft) => ({ ...draft, memory: event.target.value }))} disabled={isDeviceSession || resourceThresholdsLoading || resourceThresholdsSaving} />
                </Field>
                <Field label="Disk used (%)" htmlFor="resource-disk-threshold" hint={resourceThresholds?.metrics.disk_used_percent ? `Last sampled state: ${resourceThresholds.metrics.disk_used_percent.breached ? "exceeded" : "normal"}${resourceThresholds.metrics.disk_used_percent.observed_percent === null ? " · no reading yet" : ` · ${resourceThresholds.metrics.disk_used_percent.observed_percent}%`}` : "Blank disables disk alerts."}>
                  <input id="resource-disk-threshold" className="input" type="number" min={5} max={100} step={0.1} value={resourceThresholdDraft.disk} onChange={(event) => setResourceThresholdDraft((draft) => ({ ...draft, disk: event.target.value }))} disabled={isDeviceSession || resourceThresholdsLoading || resourceThresholdsSaving} />
                </Field>
              </div>
              {isDeviceSession ? <p className="text-xs text-muted">Alert thresholds can be changed from a laptop session.</p> : null}
              <div><Button type="submit" size="sm" loading={resourceThresholdsSaving} disabled={isDeviceSession || resourceThresholdsLoading || resourceThresholds === null}>Save alert thresholds</Button></div>
            </form>
            <div className="stack" style={{ marginTop: "var(--sp-4)" }}>
              <strong className="text-sm">Recent resource history</strong>
              {resourceHistoryError ? <p className="text-sm text-muted" role="status">{resourceHistoryError}</p> : resourceHistory.length ? <div className="list">
                {resourceHistory.map((sample) => <div className="list-item" key={sample.id}>
                  <span className="list-item-main">
                    <span className="list-item-title">{new Date(sample.sampled_at).toLocaleString()}</span>
                    <span className="list-item-meta">Memory {sample.memory_used_percent === null ? "unavailable" : `${sample.memory_used_percent}%`} · Disk {sample.disk_used_percent === null ? "unavailable" : `${sample.disk_used_percent}%`} · Database {(sample.database_bytes / 1024 ** 2).toFixed(1)} MB</span>
                  </span>
                </div>)}
              </div> : <p className="text-sm text-muted">{resourcesLoading ? "Loading saved samples…" : "No resource samples have been saved yet."}</p>}
            </div>
          </CardBody>
        </Card>

        {!isDeviceSession ? <Card>
          <CardHead
            title="Security audit"
            subtitle="Recent action metadata · sensitive detail fields are omitted"
            icon={<Icon.shield size={15} />}
            actions={<Button size="sm" variant="ghost" loading={auditLoading} onClick={() => void loadAudit()}>Refresh</Button>}
          />
          {auditError ? <div className="card-body text-sm" role="alert" data-tone="danger">{auditError}</div> : auditRecords.length ? <ul className="list">
            {auditRecords.map((record) => <li className="list-item" key={record.id}>
              <Badge value={record.outcome} tone={record.outcome === "SUCCESS" ? "ok" : "danger"} />
              <div className="list-item-main">
                <div className="list-item-title">{record.action}</div>
                <div className="list-item-meta">{record.entity_type}{record.entity_id ? ` · ${shortId(record.entity_id)}` : ""} · {record.source} · {ago(record.created_at)}</div>
              </div>
            </li>)}
          </ul> : <EmptyState title={auditLoading ? "Loading audit history" : "No audit records"} body="Audited actions appear here with metadata only; prompts, tokens, and stored detail fields are not returned." />}
        </Card> : null}

        <Card>
          <CardHead
            title="Recovery review"
            subtitle={`${systemErrors.length} unacknowledged · acknowledgement records review, not resolution or retry`}
            icon={<Icon.shield size={15} />}
            actions={<Button size="sm" variant="ghost" onClick={() => void loadSystemErrors()} loading={systemErrorsLoading}>Refresh</Button>}
          />
          {systemErrorsError ? <div className="card-body text-sm" role="alert" data-tone="danger">{systemErrorsError}</div> : null}
          {systemErrors.length === 0 ? (
            <EmptyState title={systemErrorsLoading ? "Loading recovery items" : "No unacknowledged failures"} body="Failed and interrupted local operations remain available for review without exposing their prompts or logs." />
          ) : (
            <ul className="list">
              {systemErrors.map((item) => {
                const key = `${item.kind}:${item.id}`;
                return (
                  <li className="list-item" key={key}>
                    <Badge value={item.status} />
                    <div className="list-item-main">
                      <div className="list-item-title">{item.kind.replace(/_/g, " ")}</div>
                      <div className="list-item-meta">{shortId(item.id)} · {ago(item.occurred_at)}</div>
                    </div>
                    <div className="list-item-trail">
                      <Button size="sm" variant="quiet" disabled={systemErrorAction !== null} loading={systemErrorAction === key} onClick={() => void acknowledgeSystemError(item)}>Acknowledge</Button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
      </div>

      <Dialog
        open={pairOpen}
        onClose={() => {
          setPairOpen(false);
          setPairCode(null);
        }}
        title="Pair a phone"
        footer={
          <Button variant="ghost" onClick={() => setPairOpen(false)}>
            Done
          </Button>
        }
      >
        {pairCode ? (
          <div className="stack" style={{ gap: "var(--sp-4)" }}>
            <p className="text-sm text-muted">
              On the phone, open the dashboard, set the backend URL to this laptop's address, then enter this
              code. It works once.
            </p>
            <div className="pair-code">
              {pairCode.code}
              <CopyButton text={pairCode.code} label="Copy pairing code" />
            </div>
            <div className="text-xs text-muted" style={{ textAlign: "center" }}>
              Expires {until(pairCode.expires_at)}
            </div>
          </div>
        ) : null}
      </Dialog>

      <Dialog
        open={revokeTarget !== null}
        onClose={() => setRevokeTarget(null)}
        title="Revoke this device?"
        footer={
          <>
            <Button variant="danger" onClick={() => void revoke()}>
              Revoke
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={() => setRevokeTarget(null)}>
              Cancel
            </Button>
          </>
        }
      >
        {revokeTarget ? (
          <div className="confirm-body">
            <p>
              <strong>{revokeTarget.name}</strong> loses access immediately. Any session it holds stops working.
            </p>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
