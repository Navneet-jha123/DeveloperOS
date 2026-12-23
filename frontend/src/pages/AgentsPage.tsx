/** AI Agents: agent capacity and live OpenCode sessions. Read-only by design. */

import { useEffect, useMemo, useState } from "react";
import { api, type AgentWorkflow, type OpenCodeAgent } from "../api";
import { useAppData } from "../data/store";
import { ago, agoEpoch, plural, shortId } from "../lib/format";
import { isLive } from "../lib/status";
import { Icon } from "../components/Icons";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Field, Metric } from "../components/ui";

type WorkflowDraftStep = { title: string; prompt: string; agent: string; depends_on: number[] };

function currentWorkflowStep(workflow: AgentWorkflow) {
  const active = workflow.steps.find((step) => ["WAITING_FOR_APPROVAL", "RUNNING", "FAILED"].includes(step.status));
  if (active) return active;
  const completed = new Set(workflow.steps.filter((step) => step.status === "COMPLETED").map((step) => step.ordinal));
  return workflow.steps.find((step) => step.status === "PENDING" && step.depends_on.every((ordinal) => completed.has(ordinal)));
}

function removeDraftStep(steps: WorkflowDraftStep[], removedOrdinal: number): WorkflowDraftStep[] {
  const removedDependencies = steps[removedOrdinal]?.depends_on ?? [];
  return steps.filter((_, index) => index !== removedOrdinal).map((step) => {
    const dependencies = step.depends_on.flatMap((ordinal) => ordinal === removedOrdinal
      ? removedDependencies.map((dependency) => dependency > removedOrdinal ? dependency - 1 : dependency)
      : [ordinal > removedOrdinal ? ordinal - 1 : ordinal]);
    return { ...step, depends_on: [...new Set(dependencies)] };
  });
}

export function AgentsPage({ onOpenController, onOpenApprovals }: { onOpenController: () => void; onOpenApprovals: () => void }) {
  const { status, sessions, executions, projects, refresh, busy, loaded } = useAppData();
  const [agents, setAgents] = useState<OpenCodeAgent[]>([]);
  const [agentCatalogError, setAgentCatalogError] = useState<string | null>(null);
  const [workflows, setWorkflows] = useState<AgentWorkflow[]>([]);
  const [workflowError, setWorkflowError] = useState<string | null>(null);
  const [workflowBusy, setWorkflowBusy] = useState(false);
  const [workflowTitle, setWorkflowTitle] = useState("");
  const [projectId, setProjectId] = useState("");
  const [workspacePath, setWorkspacePath] = useState("");
  const [draftSteps, setDraftSteps] = useState<WorkflowDraftStep[]>([{ title: "Review", prompt: "", agent: "", depends_on: [] }]);

  const loadWorkflows = async () => {
    try {
      const result = await api.agentWorkflows();
      setWorkflows(result.items);
      setWorkflowError(null);
    } catch (cause) {
      setWorkflowError(cause instanceof Error ? cause.message : String(cause));
    }
  };

  useEffect(() => {
    let current = true;
    const timer = window.setTimeout(() => void api.opencodeAgents(workspacePath.trim() || undefined).then((catalog) => {
      if (current) {
        setAgents(catalog.items);
        setAgentCatalogError(null);
        setDraftSteps((steps) => steps.map((step) => ({ ...step, agent: step.agent || catalog.items[0]?.id || "" })));
      }
    }).catch((cause: unknown) => {
      if (current) {
        setAgents([]);
        setAgentCatalogError(cause instanceof Error ? cause.message : String(cause));
      }
    }), 300);
    return () => { current = false; window.clearTimeout(timer); };
  }, [workspacePath]);

  useEffect(() => { void loadWorkflows(); }, []);

  const createWorkflow = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setWorkflowBusy(true);
    setWorkflowError(null);
    try {
      await api.createAgentWorkflow({ project_id: projectId, workspace_path: workspacePath, title: workflowTitle, steps: draftSteps });
      setWorkflowTitle("");
      setDraftSteps([{ title: "Review", prompt: "", agent: agents[0]?.id ?? "", depends_on: [] }]);
      await loadWorkflows();
    } catch (cause) {
      setWorkflowError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setWorkflowBusy(false);
    }
  };

  const runWorkflowAction = async (workflow: AgentWorkflow, action: "dispatch" | "retry", approvalId?: string) => {
    setWorkflowBusy(true);
    setWorkflowError(null);
    try {
      if (action === "retry") await api.retryAgentWorkflow(workflow.id);
      else await api.dispatchAgentWorkflow(workflow.id, approvalId);
      await loadWorkflows();
    } catch (cause) {
      setWorkflowError(cause instanceof Error ? cause.message : String(cause));
      await loadWorkflows();
    } finally {
      setWorkflowBusy(false);
    }
  };

  const running = executions.filter((execution) => isLive(execution.status));
  const capacity = status?.agent.max_concurrency ?? 1;
  const utilisation = capacity > 0 ? Math.round((running.length / capacity) * 100) : 0;

  const byOutcome = useMemo(() => {
    const map = new Map<string, number>();
    for (const session of sessions) {
      const key = session.outcome ?? "in progress";
      map.set(key, (map.get(key) ?? 0) + 1);
    }
    return Array.from(map.entries()).sort((a, b) => b[1] - a[1]);
  }, [sessions]);

  return (
    <div className="page">
      {!status ? (
        <Banner tone="warn" title="Waiting for agent status">
          /agent/status has not answered yet.
        </Banner>
      ) : !status.opencode.available ? (
        <Banner tone="danger" title="OpenCode is not reachable">
          Session data below is whatever was last read successfully. {status.opencode.reason}
        </Banner>
      ) : null}

      <div className="grid grid-3 stagger">
        <Metric
          label="Executions in flight"
          value={running.length}
          suffix={`/ ${capacity}`}
          icon={<Icon.play size={13} />}
          loading={!loaded}
          tone={running.length > 0 ? "info" : "idle"}
          hint={status?.agent.accepting_work ? "agent accepting work" : "agent at capacity"}
        />
        <Metric
          label="OpenCode sessions"
          value={sessions.length}
          icon={<Icon.branch size={13} />}
          loading={!loaded}
          hint="reported by the live service"
        />
        <Metric
          label="Total executions"
          value={status?.counts.executions_total ?? executions.length}
          icon={<Icon.cpu size={13} />}
          loading={!loaded}
          hint="all time"
        />
      </div>

      <div className="split">
        <Card>
          <CardHead
            title="Agent"
            subtitle="One process, one execution surface"
            icon={<Icon.cpu size={15} />}
            actions={
              <Button size="sm" variant="ghost" icon={<Icon.refresh size={13} />} onClick={() => void refresh()} loading={busy}>
                Refresh
              </Button>
            }
          />
          <CardBody>
            {status ? (
              <>
                <div className="setting-row">
                  <div>
                    <div className="setting-label">Capacity used</div>
                    <div className="setting-hint">
                      {running.length} of {capacity} slot{capacity === 1 ? "" : "s"} busy. A second prompt
                      waits rather than running in parallel.
                    </div>
                  </div>
                  <span className="tabular" style={{ fontSize: "var(--fs-lg)", fontWeight: 600 }}>
                    {utilisation}%
                  </span>
                </div>
                <div className="meter" style={{ margin: "var(--sp-2) 0 var(--sp-4)" }}>
                  <div
                    className="meter-fill"
                    data-tone={utilisation >= 100 ? "warn" : "info"}
                    style={{ width: `${Math.min(100, utilisation)}%` }}
                  />
                </div>
                <dl className="kv">
                  <dt>Enabled</dt>
                  <dd>{status.agent.enabled ? "yes" : "no"}</dd>
                  <dt>Accepting work</dt>
                  <dd>{status.agent.accepting_work ? "yes" : "no"}</dd>
                  <dt>Max concurrency</dt>
                  <dd>{status.agent.max_concurrency}</dd>
                  <dt>OpenCode</dt>
                  <dd>
                    {status.opencode.available
                      ? `v${status.opencode.version ?? "?"} at ${status.opencode.url ?? "—"}`
                      : "not running"}
                  </dd>
                  <dt>Schema</dt>
                  <dd>v{status.schema_version}</dd>
                  <dt>Events logged</dt>
                  <dd>{status.counts.events_latest_seq}</dd>
                </dl>
              </>
            ) : (
              <span className="text-xs text-muted">Loading…</span>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHead title="Session outcomes" subtitle="From the live OpenCode session list" icon={<Icon.layers size={15} />} />
          <CardBody>
            {byOutcome.length === 0 ? (
              <span className="text-xs text-muted">No sessions reported.</span>
            ) : (
              <div className="stack" style={{ gap: 10 }}>
                {byOutcome.map(([outcome, count]) => (
                  <div key={outcome}>
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <Badge value={outcome} />
                      <span className="text-xs text-muted tabular">{count}</span>
                    </div>
                    <div className="meter" style={{ marginTop: 4 }}>
                      <div
                        className="meter-fill"
                        data-tone="ok"
                        style={{ width: `${Math.round((count / sessions.length) * 100)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHead title="Registered execution agents" subtitle="Live profiles reported by OpenCode; tool permissions stay in OpenCode configuration" icon={<Icon.cpu size={15} />} />
        <CardBody>
          {agentCatalogError ? <Banner tone="warn" title="Agent catalogue unavailable">{agentCatalogError}</Banner> : null}
          {!agentCatalogError && agents.length === 0 ? <EmptyState icon={<Icon.cpu size={18} />} title="No selectable agents reported" body="OpenCode may be offline or only subagents may be configured." /> : null}
          {agents.length > 0 ? <ul className="list">{agents.map((agent) => <li className="list-item" key={agent.id}><div className="list-item-main"><div className="list-item-title">{agent.name} <span className="text-xs text-muted mono">{agent.id}</span></div><div className="list-item-meta">{agent.description || "No description supplied"}</div></div><div className="list-item-trail"><Badge value={agent.mode} /></div></li>)}</ul> : null}
        </CardBody>
      </Card>

      <Card>
        <CardHead title="Sequential agent workflows" subtitle="Each step requires its own parameter-bound approval before OpenCode receives the prompt." icon={<Icon.layers size={15} />} actions={<Button size="sm" variant="ghost" icon={<Icon.refresh size={13} />} onClick={() => void loadWorkflows()}>Refresh</Button>} />
        <CardBody>
          {workflowError ? <Banner tone="danger" title="Workflow operation failed">{workflowError}</Banner> : null}
          {workflows.length === 0 ? <EmptyState icon={<Icon.layers size={18} />} title="No workflows yet" body="Define a bounded sequence below. Workflow prompts and selected agent IDs are stored locally and use the shared approval and execution services." /> : null}
          <div className="stack">
            {workflows.map((workflow) => {
              const current = currentWorkflowStep(workflow);
              const approved = current?.status === "WAITING_FOR_APPROVAL" && current.approval_status === "APPROVED";
              return <article className="card" key={workflow.id}>
                <div className="card-head"><div><div className="card-title">{workflow.title}</div><div className="card-subtitle">{workflow.steps.length} steps · {workflow.workspace_path}</div></div><div className="row"><Badge value={workflow.status} live={workflow.status === "RUNNING"} />{workflow.status === "PAUSED" ? <Button size="sm" variant="primary" loading={workflowBusy} onClick={() => void runWorkflowAction(workflow, "retry")}>Retry step</Button> : null}{workflow.status === "READY" ? <Button size="sm" variant="primary" loading={workflowBusy} onClick={() => void runWorkflowAction(workflow, "dispatch")}>Request approval</Button> : null}{approved ? <Button size="sm" variant="primary" loading={workflowBusy} onClick={() => void runWorkflowAction(workflow, "dispatch", current?.approval_id ?? undefined)}>Dispatch approved step</Button> : null}{current?.status === "WAITING_FOR_APPROVAL" && current.approval_status === "PENDING" ? <Button size="sm" variant="ghost" onClick={onOpenApprovals}>Review approval</Button> : null}{workflow.status === "RUNNING" ? <Button size="sm" variant="ghost" loading={workflowBusy} onClick={() => void loadWorkflows()}>Check status</Button> : null}</div></div>
                <ol className="list">{workflow.steps.map((step) => <li className="list-item" key={step.id}><div className="list-item-main"><div className="list-item-title">{step.ordinal + 1}. {step.title} <span className="text-xs text-muted">· {step.agent}</span></div><div className="list-item-meta">{step.depends_on.length ? `depends on step${step.depends_on.length === 1 ? "" : "s"} ${step.depends_on.map((ordinal) => ordinal + 1).join(", ")}` : "independent step"} · {step.attempts.length} attempt{step.attempts.length === 1 ? "" : "s"}{step.execution_status ? ` · execution ${step.execution_status.toLowerCase()}` : ""}{step.approval_id ? ` · approval ${step.approval_status?.toLowerCase() ?? "unknown"}` : ""}</div></div><div className="list-item-trail"><Badge value={step.status} /></div></li>)}</ol>
              </article>;
            })}
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHead title="Compose workflow" subtitle="One to ten prompts with explicit prerequisites. Ready steps still run one at a time through the shared approved session." icon={<Icon.branch size={15} />} />
        <CardBody>
          {!status?.opencode.available ? <Banner tone="warn" title="OpenCode is unavailable">Workflows can be drafted, but dispatch remains unavailable until the local OpenCode service is reachable.</Banner> : null}
          {projects.filter((project) => project.status === "ACTIVE").length === 0 ? <EmptyState title="An active project is required" body="Create or activate a project before composing an agent workflow." /> : <form className="stack" onSubmit={(event) => void createWorkflow(event)}>
            <div className="grid grid-2">
              <Field label="Workflow title"><input required maxLength={200} value={workflowTitle} onChange={(event) => setWorkflowTitle(event.target.value)} /></Field>
              <Field label="Project"><select required value={projectId} onChange={(event) => setProjectId(event.target.value)}><option value="">Choose an active project</option>{projects.filter((project) => project.status === "ACTIVE").map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></Field>
            </div>
            <Field label="Workspace path" hint="Must resolve inside a configured workspace root. Use the project's local working directory."><input required maxLength={500} value={workspacePath} onChange={(event) => setWorkspacePath(event.target.value)} placeholder="C:\\work\\project" /></Field>
            {draftSteps.map((step, index) => <section className="workflow-draft-step" key={index}><div className="row" style={{ justifyContent: "space-between" }}><strong>Step {index + 1}</strong>{draftSteps.length > 1 ? <Button type="button" size="sm" variant="quiet" onClick={() => setDraftSteps((items) => removeDraftStep(items, index))}>Remove</Button> : null}</div><div className="grid grid-2"><Field label="Step title"><input required maxLength={200} value={step.title} onChange={(event) => setDraftSteps((items) => items.map((item, itemIndex) => itemIndex === index ? { ...item, title: event.target.value } : item))} /></Field><Field label="OpenCode agent"><select required value={step.agent} onChange={(event) => setDraftSteps((items) => items.map((item, itemIndex) => itemIndex === index ? { ...item, agent: event.target.value } : item))}><option value="">Choose a live agent</option>{agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name} · {agent.id}</option>)}</select></Field></div><Field label="Prerequisites" hint="Select steps that must complete first. Leave empty for an independent step."><select className="input" multiple size={Math.max(2, Math.min(5, draftSteps.length))} value={step.depends_on.map(String)} onChange={(event) => setDraftSteps((items) => items.map((item, itemIndex) => itemIndex === index ? { ...item, depends_on: Array.from(event.target.selectedOptions, (option) => Number(option.value)) } : item))}>{draftSteps.map((candidate, candidateIndex) => candidateIndex !== index ? <option key={candidateIndex} value={candidateIndex}>Step {candidateIndex + 1}: {candidate.title || "Untitled"}</option> : null)}</select></Field><Field label="Prompt"><textarea required maxLength={32000} rows={3} value={step.prompt} onChange={(event) => setDraftSteps((items) => items.map((item, itemIndex) => itemIndex === index ? { ...item, prompt: event.target.value } : item))} /></Field></section>)}
            <div className="row"><Button type="button" variant="ghost" disabled={draftSteps.length >= 10 || agents.length === 0} onClick={() => setDraftSteps((items) => [...items, { title: `Step ${items.length + 1}`, prompt: "", agent: agents[0]?.id ?? "", depends_on: items.length ? [items.length - 1] : [] }])}>Add step ({draftSteps.length}/10)</Button><Button variant="primary" type="submit" loading={workflowBusy} disabled={agents.length === 0 || projects.every((project) => project.status !== "ACTIVE")}>Create workflow</Button></div>
          </form>}
        </CardBody>
      </Card>

      <Card>
        <CardHead
          title="Active executions"
          subtitle={running.length === 0 ? "Nothing running" : `${running.length} in flight`}
          icon={<Icon.activity size={15} />}
          actions={
            <Button size="sm" variant="ghost" onClick={onOpenController}>
              Open controller
            </Button>
          }
        />
        {running.length === 0 ? (
          <EmptyState
            icon={<Icon.play size={18} />}
            title="No active executions"
            body="When a prompt is dispatched, the execution appears here with its live status."
            action={
              <Button size="sm" variant="primary" onClick={onOpenController}>
                Send a prompt
              </Button>
            }
          />
        ) : (
          <ul className="list">
            {running.map((execution) => (
              <li className="list-item" key={execution.id}>
                <div className="list-item-main">
                  <div className="list-item-title mono">{shortId(execution.id, 14)}</div>
                  <div className="list-item-meta">
                    <span>{execution.workspace_path}</span>
                    <span>·</span>
                    <span>started {ago(execution.started_at ?? execution.created_at)}</span>
                  </div>
                </div>
                <div className="list-item-trail">
                  <Badge value={execution.status} live />
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <CardHead
          title="OpenCode sessions"
          subtitle={`${sessions.length} ${plural(sessions.length, "session")}`}
          icon={<Icon.branch size={15} />}
        />
        {sessions.length === 0 ? (
          <EmptyState
            icon={<Icon.branch size={18} />}
            title="No sessions"
            body="OpenCode reports sessions here. An empty list can also mean the service is down."
          />
        ) : (
          <ul className="list">
            {sessions.map((session) => (
              <li className="list-item" key={session.id}>
                <div className="list-item-main">
                  <div className="list-item-title truncate">{session.title}</div>
                  <div className="list-item-meta">
                    <span className="mono">{shortId(session.id, 14)}</span>
                    {session.model_provider ? (
                      <span>
                        {session.model_provider}/{session.model_id ?? "?"}
                      </span>
                    ) : null}
                    {session.agent ? <span>agent {session.agent}</span> : null}
                    {session.updated_at ? <span>updated {agoEpoch(session.updated_at)}</span> : null}
                  </div>
                </div>
                <div className="list-item-trail">
                  {session.outcome ? <Badge value={session.outcome} /> : <Badge value="OPEN" tone="info" />}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
