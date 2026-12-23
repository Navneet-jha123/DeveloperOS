/** Projects: list, create, archive. Backed by /projects only. */

import { useMemo, useState } from "react";
import { ApiError, api, type Project } from "../api";
import { useAppData } from "../data/store";
import { ago, plural } from "../lib/format";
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
} from "../components/ui";

export function ProjectsPage({
  notify,
  onOpenController,
}: {
  notify: (toast: { tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }) => void;
  onOpenController: () => void;
}) {
  const { projects, tasks, applyProject, refresh, loaded } = useAppData();
  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [archiveTarget, setArchiveTarget] = useState<Project | null>(null);

  const counts = useMemo(() => {
    const map = new Map<string, { total: number; open: number }>();
    for (const task of tasks) {
      const current = map.get(task.project_id) ?? { total: 0, open: 0 };
      current.total += 1;
      if (!["COMPLETED", "CANCELLED", "FAILED"].includes(task.status)) current.open += 1;
      map.set(task.project_id, current);
    }
    return map;
  }, [tasks]);

  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase();
    if (!needle) return projects;
    return projects.filter((project) =>
      `${project.name} ${project.key} ${project.description}`.toLowerCase().includes(needle),
    );
  }, [projects, search]);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const project = await api.createProject(name, description);
      applyProject(project);
      notify({ tone: "ok", title: "Project created", body: project.name });
      setCreateOpen(false);
      setName("");
      setDescription("");
      void refresh();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
    } finally {
      setBusy(false);
    }
  };

  const archive = async (force: boolean) => {
    if (!archiveTarget) return;
    setBusy(true);
    setError(null);
    try {
      const project = await api.archiveProject(archiveTarget.id, force);
      applyProject(project);
      notify({ tone: "info", title: "Project archived", body: project.name });
      setArchiveTarget(null);
      void refresh();
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "PROJECT_HAS_ACTIVE_TASKS") {
        setError("This project still has unfinished tasks. Archiving with force will leave them open.");
      } else {
        setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : String(cause));
      }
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
          title="Projects"
          subtitle={`${projects.length} registered · ${plural(projects.filter((p) => p.status === "ACTIVE").length, "active project")}`}
          icon={<Icon.folder size={15} />}
          actions={
            <Button variant="primary" size="sm" icon={<Icon.plus size={13} />} onClick={() => setCreateOpen(true)}>
              New project
            </Button>
          }
        />

        <div className="filters">
          <input
            className="search"
            type="search"
            placeholder="Search name, key or description…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            aria-label="Search projects"
          />
          <span className="spacer" />
          <span className="text-xs text-muted">{visible.length} shown</span>
        </div>

        {visible.length === 0 ? (
          <EmptyState
            icon={<Icon.folder size={18} />}
            title={!loaded ? "Loading projects" : projects.length === 0 ? "No projects yet" : "No match"}
            body={
              projects.length === 0
                ? "A project is the container a prompt and its tasks belong to. Create one to start."
                : "No project matches that search."
            }
            action={
              projects.length === 0 ? (
                <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
                  Create a project
                </Button>
              ) : undefined
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th scope="col">Project</th>
                  <th scope="col">Key</th>
                  <th scope="col">Status</th>
                  <th scope="col" className="num">Tasks</th>
                  <th scope="col">Updated</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {visible.map((project) => {
                  const stats = counts.get(project.id);
                  return (
                    <tr key={project.id}>
                      <td data-label="Project">
                        <div style={{ fontWeight: 550, color: "var(--text)" }}>{project.name}</div>
                        {project.description ? (
                          <div className="text-xs text-muted clamp-2" style={{ maxWidth: "46ch" }}>
                            {project.description}
                          </div>
                        ) : null}
                      </td>
                      <td data-label="Key">
                        <code className="code-inline">{project.key}</code>
                      </td>
                      <td data-label="Status">
                        <Badge value={project.status} />
                      </td>
                      <td data-label="Tasks" className="num">
                        {stats ? (
                          <>
                            {stats.open}
                            <span className="text-muted"> / {stats.total}</span>
                          </>
                        ) : (
                          "0"
                        )}
                      </td>
                      <td data-label="Updated">
                        <span className="text-xs text-muted">{ago(project.updated_at)}</span>
                      </td>
                      <td>
                        <div className="row" style={{ justifyContent: "flex-end" }}>
                          <Button size="sm" variant="ghost" onClick={onOpenController}>
                            Prompt
                          </Button>
                          {project.status === "ACTIVE" ? (
                            <Button size="sm" variant="ghost" onClick={() => setArchiveTarget(project)}>
                              Archive
                            </Button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New project"
        footer={
          <>
            <Button variant="primary" onClick={() => void create()} loading={busy} disabled={!name.trim()}>
              Create project
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              Cancel
            </Button>
          </>
        }
      >
        <div className="stack">
          <Field label="Name" htmlFor="project-name" hint="The key is derived from the name and kept unique.">
            <input
              id="project-name"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Developer OS"
              maxLength={120}
                        />
          </Field>
          <Field label="Description (optional)" htmlFor="project-description">
            <textarea
              id="project-description"
              rows={3}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder="What this project is for"
              maxLength={4000}
            />
          </Field>
        </div>
      </Dialog>

      <Dialog
        open={archiveTarget !== null}
        onClose={() => setArchiveTarget(null)}
        title="Archive this project?"
        footer={
          <>
            <Button variant="danger" onClick={() => void archive(false)} loading={busy}>
              Archive
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={() => setArchiveTarget(null)}>
              Cancel
            </Button>
          </>
        }
      >
        {archiveTarget ? (
          <div className="confirm-body">
            <p>
              <strong>{archiveTarget.name}</strong> becomes read-only. Nothing is deleted; its tasks and
              history stay intact.
            </p>
            {error ? <div className="danger-note">{error}</div> : null}
            <div className="row">
              <Button size="sm" variant="ghost" onClick={() => void archive(true)} loading={busy}>
                Archive anyway, leaving tasks open
              </Button>
            </div>
          </div>
        ) : null}
      </Dialog>
    </div>
  );
}
