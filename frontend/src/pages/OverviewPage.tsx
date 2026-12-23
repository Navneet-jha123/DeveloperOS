/** Overview: what the laptop is doing right now, from real endpoints only. */

import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api, type DailyPriorities } from "../api";
import { useAppData } from "../data/store";
import { ago, humanise, plural, shortId, truncate } from "../lib/format";
import { channelTone, isLive, toneFor } from "../lib/status";
import type { ViewId } from "../lib/nav";
import { Icon } from "../components/Icons";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Metric } from "../components/ui";
import { AICore } from "../components/AICore";

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Late shift";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export function OverviewPage({
  onNavigate,
  onOpenPalette,
}: {
  onNavigate: (view: ViewId) => void;
  onOpenPalette: () => void;
}) {
  const {
    status,
    executions,
    approvals,
    tasks,
    projects,
    events,
    backups,
    connection,
    loaded,
    error,
    refresh,
    busy,
    readiness,
  } = useAppData();

  const running = executions.filter((item) => isLive(item.status)).length;
  const openTasks = tasks.filter(
    (task) => !["COMPLETED", "CANCELLED", "FAILED"].includes(task.status),
  ).length;
  const lastBackup = backups[0];
  const lastBackupAge = lastBackup ? ago(lastBackup.created_at) : null;

  const recentEvents = useMemo(() => events.slice(0, 7), [events]);

  const failing = executions.filter((item) => item.status === "FAILED").slice(0, 1)[0];

  const [dailyPriorities, setDailyPriorities] = useState<DailyPriorities | null>(null);
  const [prioritiesLoading, setPrioritiesLoading] = useState(true);
  const [prioritiesError, setPrioritiesError] = useState<string | null>(null);
  const loadDailyPriorities = useCallback(async () => {
    setPrioritiesLoading(true);
    try {
      setDailyPriorities(await api.dailyPriorities());
      setPrioritiesError(null);
    } catch (cause) {
      setPrioritiesError(
        cause instanceof ApiError ? cause.message : "Today's priorities could not be loaded.",
      );
    } finally {
      setPrioritiesLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDailyPriorities();
  }, [loadDailyPriorities]);

  const capacity = status ? status.agent.max_concurrency : 1;
  const capacityLabel = status
    ? `${status.agent.running} of ${capacity} slot${capacity === 1 ? "" : "s"} in use`
    : "loading";

  return (
    <div className="page">
      {error ? (
        <Banner
          tone={error.status === 0 ? "danger" : "warn"}
          title={error.status === 0 ? "Cannot reach the laptop" : "Last refresh failed"}
          action={
            <Button size="sm" onClick={() => void refresh()} loading={busy}>
              Retry
            </Button>
          }
        >
          {error.message}
        </Banner>
      ) : null}

      <div className="hero enter">
        <div className="hero-inner">
          <div>
            <div className="hero-eyebrow">
              <span className="hero-eyebrow-line" aria-hidden="true" />
              Developer OS · local control plane
            </div>
            <h1>
              {greeting()}. {executions.length > 0 ? "Here is where things stand." : "Nothing is running yet."}
            </h1>
            <p>
              {running > 0
                ? `${running} execution${running === 1 ? " is" : "s are"} in flight on the laptop.`
                : "The agent is idle. Submit a prompt from the controller when you are ready."}
            </p>
            <div className="row-wrap" style={{ marginTop: "var(--sp-4)" }}>
              <Button variant="primary" icon={<Icon.send size={14} />} onClick={() => onNavigate("controller")}>
                Open controller
              </Button>
              <Button variant="quiet" icon={<Icon.shield size={14} />} onClick={() => onNavigate("approvals")}>
                {approvals.length > 0 ? `Review ${approvals.length} approval${approvals.length === 1 ? "" : "s"}` : "Approvals"}
              </Button>
              <Button variant="ghost" icon={<Icon.search size={14} />} onClick={onOpenPalette}>
                Search
              </Button>
            </div>
          </div>

          <AICore />
        </div>

        <div className="hero-stats">
          <div>
            <div className="hero-stat-label">Agent</div>
            <div className="hero-stat-value">{capacityLabel}</div>
          </div>
          <div>
            <div className="hero-stat-label">OpenCode</div>
            <div className="hero-stat-value">
              {status?.opencode.available
                ? `v${status.opencode.version ?? "?"}`
                : status
                  ? "not running"
                  : "—"}
            </div>
          </div>
          <div>
            <div className="hero-stat-label">Schema</div>
            <div className="hero-stat-value">v{status?.schema_version ?? readiness?.database.schema_version ?? "—"}</div>
          </div>
          <div>
            <div className="hero-stat-label">Stream</div>
            <div className="hero-stat-value">
              {connection === "live" ? "connected" : connection === "down" ? "offline" : "reconnecting"}
            </div>
          </div>
        </div>
      </div>

      <div className="hero-status-row">
        <Badge
          value={status?.opencode.available ? "OPENCODE AVAILABLE" : "OPENCODE UNAVAILABLE"}
          tone={status?.opencode.available ? "ok" : "danger"}
        />
        <Badge
          value={status?.agent.accepting_work ? "ACCEPTING WORK" : "AT CAPACITY"}
          tone={status?.agent.accepting_work ? "info" : "warn"}
        />
        <span className="text-xs text-muted">
          every figure above is read from /agent/status and /health/ready
        </span>
      </div>

      <div className="grid grid-4 stagger">
        <Metric
          label="Running now"
          value={running}
          icon={<Icon.play size={13} />}
          loading={!loaded}
          tone={running > 0 ? "info" : "idle"}
          hint={
            running > 0 ? (
              <span className="row" style={{ gap: 5 }}>
                <span className="pulse-dot" data-live="true" style={{ color: "var(--cyan)" }} />
                live execution
              </span>
            ) : (
              "no execution in flight"
            )
          }
        />
        <Metric
          label="Awaiting approval"
          value={approvals.length}
          icon={<Icon.shield size={13} />}
          loading={!loaded}
          tone={approvals.length > 0 ? "warn" : "idle"}
          hint={approvals.length > 0 ? "needs your decision" : "nothing to decide"}
        />
        <Metric
          label="Open tasks"
          value={openTasks}
          suffix={`/ ${tasks.length}`}
          icon={<Icon.tasks size={13} />}
          loading={!loaded}
          hint={`${projects.length} project${plural(projects.length, "")}`}
        />
        <Metric
          label="Executions total"
          value={status?.counts.executions_total ?? executions.length}
          icon={<Icon.terminal size={13} />}
          loading={!loaded}
          hint={status ? `${status.counts.events_latest_seq} events logged` : "loading"}
        />
      </div>

      <Card>
        <CardHead
          title="Today’s priorities"
          subtitle={dailyPriorities ? `${dailyPriorities.local_date} · ${dailyPriorities.timezone}` : "From saved tasks, reminders and calendar events"}
          icon={<Icon.tasks size={15} />}
          actions={<Button size="sm" variant="ghost" onClick={() => void loadDailyPriorities()} loading={prioritiesLoading}>Refresh</Button>}
        />
        {prioritiesError ? <div className="card-body text-sm" role="alert" data-tone="danger">{prioritiesError}</div> : null}
        {!dailyPriorities ? (
          <EmptyState
            title={prioritiesLoading ? "Loading today’s priorities" : "Priorities unavailable"}
            body={prioritiesLoading ? "Reading open work and scheduled reminders." : undefined}
          />
        ) : dailyPriorities.counts.attention_tasks + dailyPriorities.counts.tasks_by_priority + dailyPriorities.counts.reminders_due + dailyPriorities.counts.calendar_events === 0 ? (
          <EmptyState title="No open work for today" body="This view uses your saved task priorities, scheduled reminders and calendar events. It does not generate work." />
        ) : (
          <CardBody>
            <div className="stack" style={{ gap: "var(--sp-4)" }}>
              {dailyPriorities.attention_tasks.length > 0 ? (
                <section className="stack" style={{ gap: "var(--sp-2)" }} aria-labelledby="priority-review-title">
                  <div className="row"><strong id="priority-review-title" className="text-sm">Needs review</strong><span className="text-xs text-muted">{dailyPriorities.counts.attention_tasks} failed or interrupted</span></div>
                  <ul className="list">
                    {dailyPriorities.attention_tasks.slice(0, 5).map((item) => (
                      <li className="list-item" key={item.id}>
                        <Badge value={item.status} />
                        <div className="list-item-main"><div className="list-item-title">{item.title}</div><div className="list-item-meta">{item.project_name ?? "Project unavailable"} · {item.priority}</div></div>
                        <div className="list-item-trail"><Button size="sm" variant="quiet" onClick={() => onNavigate("tasks")}>Open tasks</Button></div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {dailyPriorities.tasks_due.length > 0 ? (
                <section className="stack" style={{ gap: "var(--sp-2)" }} aria-labelledby="priority-deadlines-title">
                  <div className="row"><strong id="priority-deadlines-title" className="text-sm">Task deadlines</strong><span className="text-xs text-muted">{dailyPriorities.counts.tasks_due} active</span></div>
                  <ul className="list">
                    {dailyPriorities.tasks_due.slice(0, 5).map((item) => (
                      <li className="list-item" key={item.id}>
                        <Badge value={item.state} />
                        <div className="list-item-main"><div className="list-item-title">{item.title}</div><div className="list-item-meta">{item.project_name ?? "Project unavailable"} · {new Date(item.due_at).toLocaleString()}</div></div>
                        <div className="list-item-trail"><Button size="sm" variant="quiet" onClick={() => onNavigate("tasks")}>Tasks</Button></div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {dailyPriorities.reminders_due.length > 0 ? (
                <section className="stack" style={{ gap: "var(--sp-2)" }} aria-labelledby="priority-reminders-title">
                  <div className="row"><strong id="priority-reminders-title" className="text-sm">Reminders due</strong><span className="text-xs text-muted">{dailyPriorities.counts.reminders_due} scheduled</span></div>
                  <ul className="list">
                    {dailyPriorities.reminders_due.slice(0, 5).map((item) => (
                      <li className="list-item" key={item.id}>
                        <Badge value={item.state} />
                        <div className="list-item-main"><div className="list-item-title">{item.title}</div><div className="list-item-meta">{item.project_name ?? "Personal"} · {new Date(item.due_at).toLocaleString()}</div></div>
                        <div className="list-item-trail"><Button size="sm" variant="quiet" onClick={() => onNavigate("activity")}>Activity</Button></div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {dailyPriorities.calendar_events.length > 0 ? (
                <section className="stack" style={{ gap: "var(--sp-2)" }} aria-labelledby="priority-calendar-title">
                  <div className="row"><strong id="priority-calendar-title" className="text-sm">Calendar today</strong><span className="text-xs text-muted">{dailyPriorities.counts.calendar_events} scheduled</span></div>
                  <ul className="list">
                    {dailyPriorities.calendar_events.slice(0, 5).map((item) => (
                      <li className="list-item" key={item.id}>
                        <Badge value={item.state} />
                        <div className="list-item-main"><div className="list-item-title">{item.title}</div><div className="list-item-meta">{item.project_name ?? "Personal"} · {new Date(item.starts_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}–{new Date(item.ends_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</div></div>
                        <div className="list-item-trail"><Button size="sm" variant="quiet" onClick={() => onNavigate("calendar")}>Calendar</Button></div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {dailyPriorities.tasks_by_priority.length > 0 ? (
                <section className="stack" style={{ gap: "var(--sp-2)" }} aria-labelledby="priority-tasks-title">
                  <div className="row"><strong id="priority-tasks-title" className="text-sm">Open tasks by saved priority</strong><span className="text-xs text-muted">{dailyPriorities.counts.tasks_by_priority} active</span></div>
                  <ul className="list">
                    {dailyPriorities.tasks_by_priority.slice(0, 5).map((item) => (
                      <li className="list-item" key={item.id}>
                        <Badge value={item.priority} />
                        <div className="list-item-main"><div className="list-item-title">{item.title}</div><div className="list-item-meta">{item.project_name ?? "Project unavailable"} · {item.status.replaceAll("_", " ")}</div></div>
                        <div className="list-item-trail"><Button size="sm" variant="quiet" onClick={() => onNavigate("tasks")}>Tasks</Button></div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              <p className="text-xs text-muted">The Overview shows up to five records per section; each API section is bounded to 100. {dailyPriorities.truncated.attention_tasks || dailyPriorities.truncated.tasks_by_priority || dailyPriorities.truncated.tasks_due || dailyPriorities.truncated.reminders_due || dailyPriorities.truncated.calendar_events ? "At least one section has more than 100 records; open the related page for the full list. " : ""}Ordering uses saved priority and actual due times only. No tasks, deadlines or events are inferred.</p>
            </div>
          </CardBody>
        )}
      </Card>

      {failing ? (
        <Banner
          tone="danger"
          title={`Execution ${shortId(failing.id)} failed`}
          action={
            <Button size="sm" variant="quiet" onClick={() => onNavigate("controller")}>
              Inspect
            </Button>
          }
        >
          {failing.exit_reason ? humanise(failing.exit_reason) : "The run ended without a reason recorded."}
        </Banner>
      ) : null}

      <div className="split">
        <div className="stack" style={{ gap: "var(--sp-4)" }}>
          <Card>
            <CardHead
              title="Recent activity"
              subtitle="From the append-only event log"
              icon={<Icon.activity size={15} />}
              actions={
                <Button size="sm" variant="ghost" onClick={() => onNavigate("activity")}>
                  All events
                </Button>
              }
            />
            {recentEvents.length === 0 ? (
              <EmptyState
                icon={<Icon.activity size={18} />}
                title={loaded ? "No events yet" : "Loading events"}
                body={
                  loaded
                    ? "Events appear as soon as the agent creates, dispatches or finishes work."
                    : undefined
                }
              />
            ) : (
              <CardBody>
                <ol className="timeline">
                  {recentEvents.map((event) => (
                    <li className="timeline-item" key={event.seq}>
                      <span className="timeline-node" data-tone={channelTone(event.channel)}>
                        <Icon.dot size={9} />
                      </span>
                      <div className="timeline-body">
                        <div className="timeline-head">
                          <span className="timeline-title">{humanise(event.type)}</span>
                          <span className="timeline-time">
                            {event.created_at ? ago(event.created_at) : `#${event.seq}`}
                          </span>
                        </div>
                        <div className="timeline-note">
                          {humanise(event.channel)}
                          {event.execution_id ? ` · ${shortId(event.execution_id)}` : ""}
                          {event.task_id ? ` · task ${shortId(event.task_id)}` : ""}
                        </div>
                      </div>
                    </li>
                  ))}
                </ol>
              </CardBody>
            )}
          </Card>

          <Card>
            <CardHead
              title="Executions"
              subtitle={executions.length === 0 ? "Nothing submitted yet" : `${executions.length} recorded`}
              icon={<Icon.terminal size={15} />}
              actions={
                <Button size="sm" variant="ghost" onClick={() => onNavigate("controller")}>
                  Open
                </Button>
              }
            />
            {executions.length === 0 ? (
              <EmptyState
                icon={<Icon.send size={18} />}
                title="No executions"
                body="Submit a prompt from the OpenCode Controller to see it here."
                action={
                  <Button size="sm" variant="primary" onClick={() => onNavigate("controller")}>
                    Send a prompt
                  </Button>
                }
              />
            ) : (
              <ul className="list">
                {executions.slice(0, 5).map((execution) => (
                  <li key={execution.id}>
                    <button
                      type="button"
                      className="exec"
                      data-tone={toneFor(execution.status)}
                      onClick={() => onNavigate("controller")}
                      style={{ width: "100%", border: 0, background: "transparent", textAlign: "left" }}
                    >
                      <div className="exec-main">
                        <div className="exec-top">
                          <span className="exec-prompt">
                            {truncate(execution.output_text || "Prompt submitted", 74)}
                          </span>
                          <Badge value={execution.status} live={isLive(execution.status)} />
                        </div>
                        <div className="exec-meta">
                          <span className="mono">{shortId(execution.id)}</span>
                          <span>·</span>
                          <span>{ago(execution.created_at)}</span>
                          <span>·</span>
                          <span>{execution.output_chars} chars</span>
                        </div>
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div className="stack" style={{ gap: "var(--sp-4)" }}>
          <Card>
            <CardHead title="Quick actions" icon={<Icon.zap size={15} />} />
            <CardBody>
              <div className="quick-grid">
                <button type="button" className="quick" onClick={() => onNavigate("controller")}>
                  <span className="quick-icon">
                    <Icon.send size={13} />
                  </span>
                  Send prompt
                </button>
                <button type="button" className="quick" onClick={() => onNavigate("approvals")}>
                  <span className="quick-icon">
                    <Icon.shield size={13} />
                  </span>
                  Approvals{approvals.length > 0 ? ` (${approvals.length})` : ""}
                </button>
                <button type="button" className="quick" onClick={() => onNavigate("backups")}>
                  <span className="quick-icon">
                    <Icon.database size={13} />
                  </span>
                  Backups
                </button>
                <button
                  type="button"
                  className="quick"
                  onClick={() => void refresh()}
                  disabled={busy}
                >
                  <span className="quick-icon">
                    <Icon.refresh size={13} />
                  </span>
                  Refresh
                </button>
              </div>
            </CardBody>
          </Card>

          <Card>
            <CardHead title="Laptop" subtitle="Reported by /agent/status" icon={<Icon.laptop size={15} />} />
            <CardBody>
              {status ? (
                <dl className="kv">
                  <dt>OpenCode</dt>
                  <dd>
                    {status.opencode.available ? (
                      <span className="row" style={{ gap: 6 }}>
                        <span className="pulse-dot" style={{ color: "var(--ok)" }} />
                        v{status.opencode.version ?? "?"} running
                      </span>
                    ) : (
                      status.opencode.reason ?? "not running"
                    )}
                  </dd>
                  <dt>Agent</dt>
                  <dd>{status.agent.enabled ? "enabled" : "disabled"}</dd>
                  <dt>Capacity</dt>
                  <dd>
                    {status.agent.running} / {status.agent.max_concurrency}
                  </dd>
                  <dt>Devices</dt>
                  <dd>{status.counts.devices_active ?? 0} paired</dd>
                  <dt>Database</dt>
                  <dd>
                    {readiness ? (
                      <span className="row" style={{ gap: 6 }}>
                        <span
                          className="pulse-dot"
                          style={{
                            color:
                              readiness.database.integrity === "ok" ? "var(--ok)" : "var(--danger)",
                          }}
                        />
                        {readiness.database.integrity} · schema v{readiness.database.schema_version}
                      </span>
                    ) : (
                      "checking…"
                    )}
                  </dd>
                </dl>
              ) : (
                <div className="stack" style={{ gap: 8 }}>
                  <span className="skeleton skeleton-line" style={{ width: "70%" }} />
                  <span className="skeleton skeleton-line" style={{ width: "52%" }} />
                  <span className="skeleton skeleton-line" style={{ width: "62%" }} />
                </div>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHead title="Last backup" icon={<Icon.database size={15} />} />
            <CardBody>
              {lastBackup ? (
                <div className="stack" style={{ gap: 6 }}>
                  <div className="row">
                    <Badge value={lastBackup.status} />
                    <span className="text-xs text-muted">{lastBackupAge}</span>
                  </div>
                  <div className="text-xs text-muted">
                    {lastBackup.filename.split(/[\\/]/).pop()}
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => onNavigate("backups")}>
                    Manage backups
                  </Button>
                </div>
              ) : (
                <div className="stack" style={{ gap: 6 }}>
                  <span className="text-xs text-muted">No backup recorded yet.</span>
                  <Button size="sm" variant="quiet" onClick={() => onNavigate("backups")}>
                    Create the first one
                  </Button>
                </div>
              )}
            </CardBody>
          </Card>
        </div>
      </div>
    </div>
  );
}
