/**
 * OpenCode Controller.
 *
 * The only screen that can start work on the laptop, so it shows the whole
 * submission path rather than hiding it:
 *
 *   compose → 428 approval required → approve → resubmit with the same
 *   Idempotency-Key → execution runs → cancel or read the output.
 *
 * The idempotency key is generated once per draft and survives the approval
 * round trip. Regenerating it would create a second execution.
 */

import { useCallback, useMemo, useEffect, useRef, useState } from "react";
import { ApiError, api, type Approval, type Execution, type OpenCodeAgent, type OpenCodeSession, type ProjectMemory } from "../api";
import { useAppData } from "../data/store";
import { ago, bytes, humanise, shortId, truncate, until } from "../lib/format";
import { isLive, isTerminal, toneFor } from "../lib/status";
import { useCopy, usePersistentState } from "../lib/hooks";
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
  IconButton,
} from "../components/ui";

const DEFAULT_PROMPT_PLACEHOLDER =
  "Describe the change you want OpenCode to make. Be specific: the file, the behaviour, and how to tell it worked.";

function newKey(): string {
  return crypto.randomUUID();
}

export function ControllerPage({
  notify,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
}) {
  const {
    projects,
    executions,
    sessions,
    status,
    applyExecution,
    applyApproval,
    refresh,
    noteLocalEvent,
  } = useAppData();

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [projectId, setProjectId] = useState<string>("");
  const [sessionId, setSessionId] = useState<string>("");
  const [selectedAgent, setSelectedAgent] = useState<string>("");
  const [projectMemory, setProjectMemory] = useState<ProjectMemory[]>([]);
  const [selectedMemoryIds, setSelectedMemoryIds] = useState<string[]>([]);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [memoryLoadError, setMemoryLoadError] = useState<string | null>(null);
  const [agents, setAgents] = useState<OpenCodeAgent[]>([]);
  const [agentCatalogError, setAgentCatalogError] = useState<string | null>(null);
  const [workspacePath, setWorkspacePath] = usePersistentState(
    "developer-os.workspacePath",
    "",
  );
  const [prompt, setPrompt] = useState("");
  const [key, setKey] = useState(newKey);
  const [submitting, setSubmitting] = useState(false);
  const [pendingApproval, setPendingApproval] = useState<Approval | null>(null);
  const [lastOutcome, setLastOutcome] = useState<string | null>(null);
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [filter, setFilter] = useState<"all" | "active" | "failed">("all");
  const [liveSyncError, setLiveSyncError] = useState<string | null>(null);
  const [syncingExecutionId, setSyncingExecutionId] = useState<string | null>(null);
  const syncInFlight = useRef(false);

  useEffect(() => {
    let current = true;
    setAgents([]);
    setAgentCatalogError(null);
    void api.opencodeAgents(workspacePath).then((catalog) => {
      if (!current) return;
      setAgents(catalog.items);
      setSelectedAgent((selected) => catalog.items.some((agent) => agent.id === selected) ? selected : "");
    }).catch((cause: unknown) => {
      if (current) setAgentCatalogError(cause instanceof Error ? cause.message : String(cause));
    });
    return () => { current = false; };
  }, [workspacePath]);

  const selected = useMemo(
    () => executions.find((execution) => execution.id === selectedId) ?? executions[0] ?? null,
    [executions, selectedId],
  );
  const selectedExecutionId = selected?.id ?? null;
  const selectedExecutionStatus = selected?.status;
  const selectedSessionId = selected?.opencode_session_id;

  const syncLiveExecution = useCallback(async (id: string) => {
    if (syncInFlight.current) return;
    syncInFlight.current = true;
    setSyncingExecutionId(id);
    try {
      applyExecution(await api.syncExecution(id));
      setLiveSyncError(null);
    } catch (cause) {
      setLiveSyncError(cause instanceof ApiError ? cause.message : "OpenCode output could not be refreshed.");
    } finally {
      syncInFlight.current = false;
      setSyncingExecutionId(null);
    }
  }, [applyExecution]);

  useEffect(() => {
    if (!selectedExecutionId || !isLive(selectedExecutionStatus ?? "") || !selectedSessionId) return;
    setLiveSyncError(null);
    void syncLiveExecution(selectedExecutionId);
    const timer = window.setInterval(() => void syncLiveExecution(selectedExecutionId), 2500);
    return () => window.clearInterval(timer);
  }, [selectedExecutionId, selectedExecutionStatus, selectedSessionId, syncLiveExecution]);

  const visibleExecutions = useMemo(() => {
    if (filter === "active") return executions.filter((execution) => isLive(execution.status));
    if (filter === "failed") return executions.filter((execution) => execution.status === "FAILED");
    return executions;
  }, [executions, filter]);

  const effectiveProjectId = projectId || projects[0]?.id || "";

  useEffect(() => {
    let current = true;
    setProjectMemory([]);
    setSelectedMemoryIds([]);
    setMemoryLoadError(null);
    if (!effectiveProjectId) {
      setMemoryLoading(false);
      return () => { current = false; };
    }
    setMemoryLoading(true);
    void api.projectMemory(effectiveProjectId).then((entries) => {
      if (current) setProjectMemory(entries);
    }).catch((cause: unknown) => {
      if (current) setMemoryLoadError(cause instanceof Error ? cause.message : "Project memory could not be loaded.");
    }).finally(() => {
      if (current) setMemoryLoading(false);
    });
    return () => { current = false; };
  }, [effectiveProjectId]);

  const canSubmit = Boolean(prompt.trim()) && Boolean(effectiveProjectId) && !submitting;
  const promptNearLimit = prompt.length > 30_000;

  const submit = async () => {
    setSubmitting(true);
    setLastOutcome(null);
    try {
      const execution = await api.submitExecution(
        {
          project_id: effectiveProjectId,
          workspace_path: workspacePath,
          prompt,
          session_id: sessionId || undefined,
          agent: selectedAgent || undefined,
          approval_id: pendingApproval?.id,
        },
        key,
      );
      applyExecution(execution);
      setSelectedId(execution.id);
      setLastOutcome(`Accepted as ${shortId(execution.id)} — status ${humanise(execution.status)}.`);
      noteLocalEvent({
        channel: "execution",
        type: "execution.submitted",
        execution_id: execution.id,
        task_id: null,
        payload: { project_id: effectiveProjectId },
        created_at: new Date().toISOString(),
      });
      notify({ tone: "ok", title: "Prompt accepted", body: `Execution ${shortId(execution.id)} is ${humanise(execution.status).toLowerCase()}.` });
      setPrompt("");
      setSelectedMemoryIds([]);
      setPendingApproval(null);
      setKey(newKey());
      void refresh();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "APPROVAL_REQUIRED") {
        const details = cause.details as {
          approval_id: string;
          fingerprint: string;
          risk: string;
          expires_at: string;
        };
        // The approval is created server-side; read it back so the panel shows
        // the real record rather than a reconstruction of the error body.
        try {
          const approvalsPage = await api.approvals("PENDING");
          const match = approvalsPage.items.find((item) => item.id === details.approval_id);
          if (match) {
            setPendingApproval(match);
            applyApproval(match);
          } else {
            setLastOutcome(`Approval ${details.approval_id} was created but is not listed yet. Refresh.`);
          }
        } catch {
          setLastOutcome(`Approval required: ${details.approval_id}. Open Approvals to decide.`);
        }
        setLastOutcome(
          `This prompt needs approval (${details.risk.toLowerCase()} risk). Approve it, then send again — the same idempotency key is kept, so nothing is duplicated.`,
        );
        notify({ tone: "warn", title: "Approval required", body: "Review the request, then send again." });
      } else if (cause instanceof ApiError) {
        setLastOutcome(`${cause.code}: ${cause.message}`);
        notify({ tone: "danger", title: "Prompt rejected", body: cause.message });
      } else {
        setLastOutcome(String(cause));
        notify({ tone: "danger", title: "Prompt rejected", body: String(cause) });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const cancel = async (id: string) => {
    setCancelling(true);
    try {
      const execution = await api.cancelExecution(id);
      applyExecution(execution);
      notify({ tone: "warn", title: "Cancellation sent", body: `Execution ${shortId(id)} is ${humanise(execution.status).toLowerCase()}.` });
    } catch (cause) {
      notify({
        tone: "danger",
        title: "Could not cancel",
        body: cause instanceof ApiError ? cause.message : String(cause),
      });
    } finally {
      setCancelling(false);
    }
  };

  const approvePending = async () => {
    if (!pendingApproval) return;
    try {
      const approved = await api.approve(pendingApproval.id, "Approved from the controller");
      applyApproval(approved);
      notify({ tone: "ok", title: "Approved", body: "Send the prompt again to dispatch it." });
      setApprovalOpen(false);
      void refresh();
    } catch (cause) {
      notify({
        tone: "danger",
        title: "Approval failed",
        body: cause instanceof ApiError ? cause.message : String(cause),
      });
    }
  };

  const rejectPending = async () => {
    if (!pendingApproval) return;
    try {
      const rejected = await api.reject(pendingApproval.id, "Rejected from the controller");
      applyApproval(rejected);
      setPendingApproval(null);
      setApprovalOpen(false);
      setKey(newKey());
      notify({ tone: "info", title: "Rejected", body: "A new draft key was generated." });
      void refresh();
    } catch (cause) {
      notify({
        tone: "danger",
        title: "Rejection failed",
        body: cause instanceof ApiError ? cause.message : String(cause),
      });
    }
  };

  const resetDraft = () => {
    setKey(newKey());
    setPendingApproval(null);
    setLastOutcome("New draft key. A new submission will be treated as a separate execution.");
  };

  return (
    <div className="page">
      {status && !status.opencode.available ? (
        <Banner
          tone="danger"
          title="OpenCode is not reachable"
          action={
            <Button size="sm" variant="quiet" onClick={() => void refresh()}>
              Re-check
            </Button>
          }
        >
          Prompts will be refused with <code className="code-inline">OPENCODE_UNAVAILABLE</code> until the
          service is started. {status.opencode.reason}
        </Banner>
      ) : null}

      <div className="split-wide">
        {/* ------------------------------------------------ execution list */}
        <Card className="stack" style={{ gap: 0 }}>
          <CardHead
            title="Executions"
            subtitle={`${executions.length} total`}
            icon={<Icon.layers size={15} />}
            actions={
              <IconButton
                size="sm"
                label="Refresh executions"
                icon={<Icon.refresh size={14} />}
                onClick={() => void refresh()}
              />
            }
          />
          <div className="filters" style={{ paddingTop: 10, paddingBottom: 10 }}>
            <div className="segmented" role="group" aria-label="Filter executions">
              {(
                [
                  ["all", "All", executions.length],
                  ["active", "Active", executions.filter((item) => isLive(item.status)).length],
                  ["failed", "Failed", executions.filter((item) => item.status === "FAILED").length],
                ] as const
              ).map(([value, label, count]) => (
                <button
                  key={value}
                  type="button"
                  aria-pressed={filter === value}
                  onClick={() => setFilter(value)}
                >
                  {label} {count}
                </button>
              ))}
            </div>
          </div>

          <div style={{ maxHeight: "62vh", overflowY: "auto" }}>
            {visibleExecutions.length === 0 ? (
              <EmptyState
                icon={<Icon.terminal size={18} />}
                title={executions.length === 0 ? "No executions yet" : "Nothing in this filter"}
                body={
                  executions.length === 0
                    ? "Compose a prompt on the right. It will ask for approval before it runs."
                    : "Switch the filter to see other executions."
                }
              />
            ) : (
              <ul className="list">
                {visibleExecutions.map((execution) => (
                  <li key={execution.id}>
                    <div
                      className="exec"
                      role="button"
                      tabIndex={0}
                      aria-selected={selected?.id === execution.id}
                      data-tone={toneFor(execution.status)}
                      onClick={() => setSelectedId(execution.id)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          setSelectedId(execution.id);
                        }
                      }}
                    >
                      <div className="exec-main">
                        <div className="exec-top">
                          <span className="exec-prompt">
                            {execution.output_text
                              ? truncate(execution.output_text, 60)
                              : `Execution ${shortId(execution.id)}`}
                          </span>
                          <Badge value={execution.status} live={isLive(execution.status)} />
                        </div>
                        <div className="exec-meta">
                          <span className="mono">{shortId(execution.id, 10)}</span>
                          <span>·</span>
                          <span>{ago(execution.created_at)}</span>
                          {execution.output_chars > 0 ? (
                            <>
                              <span>·</span>
                              <span>{bytes(execution.output_chars)} output</span>
                            </>
                          ) : null}
                        </div>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        {/* --------------------------------------------------- main column */}
        <div className="controller">
          <Card>
            <CardHead
              title="Compose a prompt"
              subtitle="Requires an approved workspace root and an approval bound to this exact prompt"
              icon={<Icon.send size={15} />}
              actions={<Badge value={`KEY ${key.slice(0, 8)}`} tone="idle" />}
            />
            <CardBody>
              <div className="composer">
                <div className="composer-row">
                  <Field label="Project" htmlFor="ctrl-project">
                    <select
                      id="ctrl-project"
                      value={effectiveProjectId}
                      onChange={(event) => setProjectId(event.target.value)}
                    >
                      {projects.length === 0 ? <option value="">No projects yet</option> : null}
                      {projects.map((project) => (
                        <option key={project.id} value={project.id}>
                          {project.name}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field
                    label="Workspace path"
                    htmlFor="ctrl-workspace"
                    hint="Must resolve inside an approved root, or the request is refused before anything is written."
                  >
                    <input
                      id="ctrl-workspace"
                      className="mono"
                      value={workspacePath}
                      onChange={(event) => setWorkspacePath(event.target.value)}
                      spellCheck={false}
                      style={{ fontSize: "var(--fs-xs)" }}
                    />
                  </Field>
                </div>

                <Field label="OpenCode session" htmlFor="ctrl-session" hint="Continue a session only when its workspace matches the selected path. A new session uses OpenCode's default model.">
                  <select id="ctrl-session" value={sessionId} onChange={(event) => setSessionId(event.target.value)}>
                    <option value="">New session · OpenCode default model</option>
                    {sessions.filter((session) => session.directory === workspacePath).map((session) => (
                      <option key={session.id} value={session.id}>
                        Continue · {session.title} · {session.model_provider ?? "default"}/{session.model_id ?? "model"}
                      </option>
                    ))}
                  </select>
                </Field>

                <Field
                  label="Execution agent"
                  htmlFor="ctrl-agent"
                  hint={agentCatalogError ? `Live catalogue unavailable: ${agentCatalogError}` : "Loaded from this workspace's OpenCode configuration. OpenCode retains ownership of agent permissions."}
                >
                  <select id="ctrl-agent" value={selectedAgent} onChange={(event) => setSelectedAgent(event.target.value)} disabled={agents.length === 0 || Boolean(pendingApproval)}>
                    <option value="">OpenCode default agent</option>
                    {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name} · {agent.mode}</option>)}
                  </select>
                </Field>

                <Field
                  label="Project memory context"
                  hint="Select active notes to include in the exact prompt covered by approval. Memory stays scoped to this project."
                >
                  {memoryLoading ? <div className="text-xs text-muted">Loading project memory…</div> : null}
                  {memoryLoadError ? <div className="text-xs text-danger">{memoryLoadError}</div> : null}
                  {!memoryLoading && !memoryLoadError && projectMemory.length === 0 ? (
                    <div className="text-xs text-muted">No active project memory. Add notes in Planning & Memory.</div>
                  ) : null}
                  {projectMemory.length > 0 ? (
                    <div className="stack" style={{ gap: "var(--sp-2)", maxHeight: 160, overflowY: "auto" }}>
                      {projectMemory.map((entry) => {
                        const checked = selectedMemoryIds.includes(entry.id);
                        return (
                          <label className="row text-sm" key={entry.id} style={{ alignItems: "flex-start", gap: "var(--sp-2)" }}>
                            <input
                              type="checkbox"
                              checked={checked}
                              disabled={submitting || Boolean(pendingApproval) || (!checked && selectedMemoryIds.length >= 20)}
                              onChange={(event) => setSelectedMemoryIds((current) => event.target.checked
                                ? [...current, entry.id]
                                : current.filter((id) => id !== entry.id))}
                            />
                            <span><strong>{entry.title}</strong><span className="text-xs text-muted"> · {humanise(entry.kind)}</span></span>
                          </label>
                        );
                      })}
                    </div>
                  ) : null}
                  {selectedMemoryIds.length > 0 ? (
                    <div className="text-xs text-muted">{selectedMemoryIds.length} note{selectedMemoryIds.length === 1 ? "" : "s"} will be included in the approved prompt.</div>
                  ) : null}
                </Field>

                <Field label="Prompt" htmlFor="ctrl-prompt">
                  <div className="composer-prompt">
                    <textarea
                      id="ctrl-prompt"
                      rows={5}
                      value={prompt}
                      onChange={(event) => setPrompt(event.target.value)}
                      placeholder={DEFAULT_PROMPT_PLACEHOLDER}
                      aria-describedby="prompt-count"
                    />
                    <span
                      className="composer-count"
                      id="prompt-count"
                      data-near={promptNearLimit ? "true" : undefined}
                    >
                      {prompt.length.toLocaleString()} / 32,000
                    </span>
                  </div>
                </Field>

                {pendingApproval ? (
                  <div className="banner" data-tone="warn">
                    <Icon.shield size={15} />
                    <div className="banner-text">
                      <div className="banner-title">Waiting for your approval</div>
                      {pendingApproval.risk_level} risk · expires {until(pendingApproval.expires_at)}. Approving
                      then sending again reuses key <code className="code-inline">{key.slice(0, 8)}</code>, so it
                      dispatches once.
                    </div>
                    <Button size="sm" variant="primary" onClick={() => setApprovalOpen(true)}>
                      Review
                    </Button>
                  </div>
                ) : null}

                {lastOutcome ? (
                  <div
                    className="banner"
                    data-tone={lastOutcome.includes(":") || lastOutcome.includes("needs") ? "warn" : "info"}
                  >
                    <Icon.info size={14} />
                    <div className="banner-text wrap-anywhere">{lastOutcome}</div>
                  </div>
                ) : null}

                <div className="row-wrap" style={{ justifyContent: "space-between" }}>
                  <div className="row" style={{ gap: "var(--sp-2)" }}>
                    <Button
                      variant="primary"
                      icon={<Icon.send size={14} />}
                      onClick={() => void submit()}
                      loading={submitting}
                      disabled={!canSubmit}
                    >
                      {pendingApproval ? "Send approved prompt" : "Send prompt"}
                    </Button>
                    <Button variant="ghost" onClick={resetDraft} disabled={submitting}>
                      New key
                    </Button>
                  </div>
                  <span className="text-xs text-muted">
                    {projects.length === 0
                      ? "Create a project first"
                      : `Idempotency key ${key.slice(0, 8)}…`}
                  </span>
                </div>
              </div>
            </CardBody>
          </Card>

          {selected ? (
            <>
              {liveSyncError ? <Banner tone="warn" title="Live output sync unavailable">{liveSyncError}</Banner> : null}
              <ExecutionDetail
                execution={selected}
                onCancel={() => void cancel(selected.id)}
                onSync={() => void syncLiveExecution(selected.id)}
                syncing={syncingExecutionId === selected.id}
                cancelling={cancelling}
              />
            </>
          ) : (
            <Card>
              <CardHead title="Live output" icon={<Icon.terminal size={15} />} />
              <EmptyState
                icon={<Icon.terminal size={18} />}
                title="Nothing selected"
                body="Pick an execution on the left to read its output and event timeline."
              />
            </Card>
          )}

          <SessionsCard sessions={sessions} />
        </div>
      </div>

      <Dialog
        open={approvalOpen}
        onClose={() => setApprovalOpen(false)}
        title="Approve this prompt?"
        footer={
          <>
            <Button variant="ok" icon={<Icon.check size={14} />} onClick={() => void approvePending()}>
              Approve
            </Button>
            <Button variant="danger" icon={<Icon.close size={14} />} onClick={() => void rejectPending()}>
              Reject
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={() => setApprovalOpen(false)}>
              Cancel
            </Button>
          </>
        }
      >
        {pendingApproval ? (
          <div className="confirm-body">
            <div className="row-wrap">
              <Badge value={pendingApproval.risk_level} />
              <span className="mono text-sm">{pendingApproval.operation ?? pendingApproval.action}</span>
            </div>
            <p>{pendingApproval.reason}</p>
            <dl className="kv">
              <dt>Workspace</dt>
              <dd className="mono">{String(pendingApproval.parameters.workspace_path ?? "—")}</dd>
              <dt>Prompt hash</dt>
              <dd className="mono">
                {String(pendingApproval.parameters.prompt_sha256 ?? "—").slice(0, 24)}…
              </dd>
              <dt>Expires</dt>
              <dd>{until(pendingApproval.expires_at)}</dd>
            </dl>
            <div className="danger-note">
              <Icon.alert size={14} />
              <span>
                The approval is bound to a hash of the prompt. Editing the prompt after approving makes the
                approval unusable, and the request will be refused.
              </span>
            </div>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}

/* ------------------------------------------------------ execution detail */

function ExecutionDetail({
  execution,
  onCancel,
  onSync,
  syncing,
  cancelling,
}: {
  execution: Execution;
  onCancel: () => void;
  onSync: () => void;
  syncing: boolean;
  cancelling: boolean;
}) {
  const [timeline, setTimeline] = useState<{ seq: number; type: string; created_at?: string }[]>([]);
  const [copied, copy] = useCopy();
  const live = isLive(execution.status);
  const terminal = isTerminal(execution.status);

  // Pull the event timeline for the selected execution. This is a per-selection
  // request, so it lives here rather than in the global poll.
  useEffect(() => {
    let cancelled = false;
    void api
      .executionEvents(execution.id)
      .then((page) => {
        if (!cancelled) setTimeline(page.items);
      })
      .catch(() => {
        if (!cancelled) setTimeline([]);
      });
    return () => {
      cancelled = true;
    };
  }, [execution.id, execution.status]);

  const outputRef = useRef<HTMLPreElement | null>(null);
  useEffect(() => {
    // Follow the output only while it is still being written.
    if (live && outputRef.current) {
      outputRef.current.scrollTop = outputRef.current.scrollHeight;
    }
  }, [execution.output_text, live]);

  return (
    <Card active={live} style={{ overflow: "hidden" }}>
      <div className="console" data-live={live ? "true" : "false"}>
        <div className="console-head">
          <Badge value={execution.status} live={live} />
          <span className="mono text-sm" style={{ color: "var(--text-soft)" }}>
            {execution.id}
          </span>
          <CopyButton text={execution.id} label="Copy execution id" />
          <span className="spacer" />
          {live ? (
            <>
              <Button size="sm" variant="ghost" onClick={onSync} loading={syncing}>Sync output</Button>
              <Button
                size="sm"
                variant="danger"
                icon={<Icon.stop size={13} />}
                onClick={onCancel}
                loading={cancelling}
              >
                Cancel run
              </Button>
            </>
          ) : terminal ? (
            <span className="text-xs text-muted">finished {ago(execution.finished_at ?? execution.created_at)}</span>
          ) : null}
        </div>

        <pre className="console-output" ref={outputRef} tabIndex={0} aria-label="Execution output">
          {execution.output_text || ""}
        </pre>

        <div className="console-foot">
          <span>{execution.output_chars.toLocaleString()} chars</span>
          <span>·</span>
          <span className="mono truncate" style={{ maxWidth: 260 }} title={execution.workspace_path}>
            {execution.workspace_path}
          </span>
          <span>·</span>
          <span>created {ago(execution.created_at)}</span>
          {execution.exit_reason ? (
            <>
              <span>·</span>
              <span>exit: {humanise(execution.exit_reason)}</span>
            </>
          ) : null}
          {execution.output_text ? (
            <>
              <span className="spacer" />
              <Button size="sm" variant="ghost" icon={<Icon.copy size={12} />} onClick={() => copy(execution.output_text)}>
                {copied ? "Copied" : "Copy output"}
              </Button>
            </>
          ) : null}
        </div>
      </div>

      {timeline.length > 0 ? (
        <div style={{ borderTop: "1px solid var(--border)", padding: "var(--sp-3) var(--sp-4)" }}>
          <div className="text-xs text-muted" style={{ marginBottom: 8, fontWeight: 600 }}>
            Event timeline
          </div>
          <ol className="timeline">
            {timeline.map((event) => (
              <li className="timeline-item" key={event.seq} style={{ paddingBottom: 10 }}>
                <span className="timeline-node" data-tone="accent">
                  <Icon.dot size={9} />
                </span>
                <div className="timeline-body">
                  <div className="timeline-head">
                    <span className="timeline-title">{humanise(event.type)}</span>
                    <span className="timeline-time">{event.created_at ? ago(event.created_at) : `#${event.seq}`}</span>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </div>
      ) : null}
    </Card>
  );
}

/* ---------------------------------------------------------- session rail */

function SessionsCard({ sessions }: { sessions: OpenCodeSession[] }) {
  const [open, setOpen] = useState(false);
  const list = open ? sessions : sessions.slice(0, 5);

  return (
    <Card>
      <CardHead
        title="OpenCode sessions"
        subtitle={`${sessions.length} reported by the live service`}
        icon={<Icon.branch size={15} />}
        actions={
          sessions.length > 5 ? (
            <Button size="sm" variant="ghost" onClick={() => setOpen(!open)}>
              {open ? "Show less" : `Show all ${sessions.length}`}
            </Button>
          ) : null
        }
      />
      {sessions.length === 0 ? (
        <EmptyState
          icon={<Icon.branch size={18} />}
          title="No sessions reported"
          body="OpenCode lists a session here once it exists. If the service is down, this stays empty."
        />
      ) : (
        <ul className="list">
          {list.map((session) => (
            <li className="list-item" key={session.id}>
              <div className="list-item-main">
                <div className="list-item-title truncate">{session.title}</div>
                <div className="list-item-meta">
                  <span className="mono">{shortId(session.id, 12)}</span>
                  {session.model_provider ? (
                    <span>
                      {session.model_provider}/{session.model_id ?? "?"}
                    </span>
                  ) : null}
                  {session.directory ? (
                    <span className="truncate" style={{ maxWidth: 220 }} title={session.directory}>
                      {session.directory}
                    </span>
                  ) : null}
                </div>
              </div>
              <div className="list-item-trail">
                {session.outcome ? <Badge value={session.outcome} /> : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
