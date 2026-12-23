/** Tasks: queue with real lifecycle transitions from /tasks/{id}/transition. */

import { useMemo, useState } from "react";
import { ApiError, api, type Task, type TaskEvent } from "../api";
import { useAppData } from "../data/store";
import { ago, humanise, shortId } from "../lib/format";
import { priorityRank, toneFor } from "../lib/status";
import { Icon } from "../components/Icons";
import {
  Badge,
  Banner,
  Button,
  Card,
  CardHead,
  Dialog,
  EmptyState,
  Field,
  Segmented,
} from "../components/ui";

type Filter = "open" | "all" | "done";

export function TasksPage({
  notify,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
}) {
  const { tasks, projects, applyTask, refresh, loaded } = useAppData();
  const [filter, setFilter] = useState<Filter>("open");
  const [projectFilter, setProjectFilter] = useState<string>("");
  const [createOpen, setCreateOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [deadlineInput, setDeadlineInput] = useState("");
  const [detailDeadlineInput, setDetailDeadlineInput] = useState("");
  const [createProjectId, setCreateProjectId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [detail, setDetail] = useState<Task | null>(null);
  const [history, setHistory] = useState<TaskEvent[]>([]);
  const [historyBusy, setHistoryBusy] = useState(false);

  const projectName = useMemo(() => {
    const map = new Map(projects.map((project) => [project.id, project.name]));
    return (id: string) => map.get(id) ?? shortId(id, 8);
  }, [projects]);

  const visible = useMemo(() => {
    let list = tasks;
    if (projectFilter) list = list.filter((task) => task.project_id === projectFilter);
    if (filter === "open") {
      list = list.filter((task) => !["COMPLETED", "CANCELLED"].includes(task.status));
    } else if (filter === "done") {
      list = list.filter((task) => ["COMPLETED", "CANCELLED"].includes(task.status));
    }
    return [...list].sort((a, b) => priorityRank(a.priority) - priorityRank(b.priority));
  }, [tasks, filter, projectFilter]);

  const effectiveProject = createProjectId || projects[0]?.id || "";

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const task = await api.createTask(
        effectiveProject,
        title,
        deadlineInput ? new Date(deadlineInput).toISOString() : null,
      );
      applyTask(task);
      notify({ tone: "ok", title: "Task created", body: task.title });
      setCreateOpen(false);
      setTitle("");
      setDeadlineInput("");
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const transition = async (task: Task, status: string) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.transitionTask(task.id, status, `Moved to ${status} from the dashboard`);
      applyTask(updated);
      setDetail(updated);
      notify({ tone: "ok", title: `Task ${humanise(status).toLowerCase()}`, body: updated.title });
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const cancelTask = async (task: Task) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.cancelTask(task.id, "Cancelled from the dashboard");
      applyTask(updated);
      setDetail(updated);
      notify({ tone: "warn", title: "Task cancelled", body: updated.title });
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const openDetail = async (task: Task) => {
    setDetail(task);
    setDetailDeadlineInput(toLocalDateTimeInput(task.due_at));
    setHistoryBusy(true);
    setHistory([]);
    try {
      const events = await api.taskEvents(task.id);
      setHistory(events);
    } catch {
      setHistory([]);
    } finally {
      setHistoryBusy(false);
    }
  };

  const saveDeadline = async () => {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.updateTask(detail.id, {
        due_at: detailDeadlineInput ? new Date(detailDeadlineInput).toISOString() : null,
      });
      applyTask(updated);
      setDetail(updated);
      notify({ tone: "ok", title: "Task deadline saved", body: updated.title });
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      {error ? (
        <Banner tone="danger" title="Action failed">
          {error}
        </Banner>
      ) : null}

      <Card>
        <CardHead
          title="Tasks"
          subtitle={`${tasks.length} total · ${tasks.filter((t) => !["COMPLETED", "CANCELLED"].includes(t.status)).length} open`}
          icon={<Icon.tasks size={15} />}
          actions={
            <Button
              variant="primary"
              size="sm"
              icon={<Icon.plus size={13} />}
              onClick={() => setCreateOpen(true)}
              disabled={projects.length === 0}
            >
              New task
            </Button>
          }
        />

        <div className="filters">
          <Segmented
            label="Task filter"
            value={filter}
            onChange={setFilter}
            options={[
              { value: "open", label: "Open" },
              { value: "all", label: "All", count: tasks.length },
              { value: "done", label: "Done" },
            ]}
          />
          <span className="spacer" />
          <label className="sr-only" htmlFor="task-project-filter">
            Filter by project
          </label>
          <select
            id="task-project-filter"
            value={projectFilter}
            onChange={(event) => setProjectFilter(event.target.value)}
            style={{ maxWidth: 220 }}
          >
            <option value="">All projects</option>
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
        </div>

        {visible.length === 0 ? (
          <EmptyState
            icon={<Icon.tasks size={18} />}
            title={!loaded ? "Loading tasks" : tasks.length === 0 ? "No tasks yet" : "Nothing in this view"}
            body={
              tasks.length === 0
                ? projects.length === 0
                  ? "Create a project first; tasks need a project to belong to."
                  : "Add a task to track work that a prompt will address."
                : "Change the filter or project selection."
            }
            action={
              projects.length > 0 ? (
                <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
                  New task
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Task</th>
                  <th scope="col">Project</th>
                  <th scope="col">Status</th>
                  <th scope="col">Priority</th>
                  <th scope="col">Due</th>
                  <th scope="col" className="num">Attempts</th>
                  <th scope="col">Created</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((task) => (
                  <tr
                    key={task.id}
                    onClick={() => void openDetail(task)}
                    style={{ cursor: "pointer" }}
                  >
                    <td data-label="Task">
                      <div style={{ fontWeight: 550, color: "var(--text)" }}>{task.title}</div>
                      <div className="text-xs text-muted mono">{shortId(task.id, 10)}</div>
                    </td>
                    <td data-label="Project">{projectName(task.project_id)}</td>
                    <td data-label="Status">
                      <Badge value={task.status} />
                    </td>
                    <td data-label="Priority">
                      <Badge value={task.priority} tone={toneFor(task.priority)} />
                    </td>
                    <td data-label="Due">
                      <span className="text-xs text-muted">
                        {task.due_at ? new Date(task.due_at).toLocaleString() : "No deadline"}
                      </span>
                    </td>
                    <td data-label="Attempts" className="num">
                      {task.attempts}
                    </td>
                    <td data-label="Created">
                      <span className="text-xs text-muted">{ago(task.created_at)}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New task"
        footer={
          <>
            <Button variant="primary" onClick={() => void create()} loading={busy} disabled={!title.trim()}>
              Create task
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
          </>
        }
      >
        <div className="stack">
          <Field label="Project" htmlFor="task-project">
            <select
              id="task-project"
              value={effectiveProject}
              onChange={(event) => setCreateProjectId(event.target.value)}
            >
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Title" htmlFor="task-title" hint="Tasks start in CREATED; move them through their own transitions.">
            <input
              id="task-title"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Make the failing test pass"
              maxLength={200}
            />
          </Field>
          <Field label="Due date" htmlFor="task-due-at" hint="Optional. Uses your device’s local time and stores an explicit timezone-aware deadline.">
            <input
              id="task-due-at"
              type="datetime-local"
              value={deadlineInput}
              onChange={(event) => setDeadlineInput(event.target.value)}
            />
          </Field>
        </div>
      </Dialog>

      <Dialog
        open={detail !== null}
        onClose={() => setDetail(null)}
        title={detail?.title ?? "Task"}
        wide
        footer={
          detail ? (
            <>
              {detail.allowed_transitions?.map((status) => (
                <Button key={status} size="sm" variant="quiet" onClick={() => void transition(detail, status)} loading={busy}>
                  {humanise(status)}
                </Button>
              ))}
              {!["COMPLETED", "CANCELLED"].includes(detail.status) && detail.status !== "INTERRUPTED" ? (
                <Button size="sm" variant="danger" onClick={() => void cancelTask(detail)} loading={busy}>
                  Cancel task
                </Button>
              ) : null}
              <span className="spacer" />
              <Button size="sm" variant="ghost" onClick={() => setDetail(null)}>
                Close
              </Button>
            </>
          ) : null
        }
      >
        {detail ? (
          <div className="stack" style={{ gap: "var(--sp-4)" }}>
            <div className="row-wrap">
              <Badge value={detail.status} />
              <Badge value={detail.priority} tone={toneFor(detail.priority)} />
              <span className="text-xs text-muted mono">{detail.id}</span>
            </div>

            {detail.description ? <p className="text-sm">{detail.description}</p> : null}

            <div className="row-wrap" style={{ alignItems: "end" }}>
              <Field label="Due date" htmlFor="task-detail-due-at" hint="Leave blank to remove the deadline.">
                <input
                  id="task-detail-due-at"
                  type="datetime-local"
                  value={detailDeadlineInput}
                  onChange={(event) => setDetailDeadlineInput(event.target.value)}
                />
              </Field>
              <Button size="sm" variant="default" onClick={() => void saveDeadline()} loading={busy}>
                Save deadline
              </Button>
            </div>

            <dl className="kv">
              <dt>Project</dt>
              <dd>{projectName(detail.project_id)}</dd>
              <dt>Attempts</dt>
              <dd>{detail.attempts}</dd>
              <dt>Created</dt>
              <dd>{ago(detail.created_at)}</dd>
              <dt>Due</dt>
              <dd>{detail.due_at ? new Date(detail.due_at).toLocaleString() : "No deadline"}</dd>
              <dt>Started</dt>
              <dd>{detail.started_at ? ago(detail.started_at) : "not started"}</dd>
              {detail.error_code ? (
                <>
                  <dt>Error</dt>
                  <dd>
                    {detail.error_code}
                    {detail.error_message ? ` — ${detail.error_message}` : ""}
                  </dd>
                </>
              ) : null}
            </dl>

            <div>
              <div className="text-xs text-muted" style={{ fontWeight: 600, marginBottom: 8 }}>
                History
              </div>
              {historyBusy ? (
                <span className="text-xs text-muted">Loading history…</span>
              ) : history.length === 0 ? (
                <span className="text-xs text-muted">No history recorded.</span>
              ) : (
                <ol className="timeline">
                  {history.map((event) => (
                    <li className="timeline-item" key={event.id}>
                      <span className="timeline-node" data-tone="info">
                        <Icon.dot size={9} />
                      </span>
                      <div className="timeline-body">
                        <div className="timeline-head">
                          <span className="timeline-title">{humanise(event.event_type)}</span>
                          <span className="timeline-time">{ago(event.created_at)}</span>
                        </div>
                        <div className="timeline-note">
                          {event.from_status ? `${humanise(event.from_status)} → ` : ""}
                          {event.to_status ? humanise(event.to_status) : ""}
                          {event.message ? ` · ${event.message}` : ""}
                        </div>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}

function toLocalDateTimeInput(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return localDate.toISOString().slice(0, 16);
}
