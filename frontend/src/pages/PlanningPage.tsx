import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, type PlanProgress, type ProjectMemory, type ProjectMemoryRevision, type ProjectPlan } from "../api";
import { useAppData } from "../data/store";
import { Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";

export function PlanningPage() {
  const { projects } = useAppData();
  const [projectId, setProjectId] = useState("");
  const [plans, setPlans] = useState<ProjectPlan[]>([]);
  const [progressByPlan, setProgressByPlan] = useState<Record<string, PlanProgress>>({});
  const [progressLoading, setProgressLoading] = useState<string | null>(null);
  const [memory, setMemory] = useState<ProjectMemory[]>([]);
  const [title, setTitle] = useState("");
  const [objective, setObjective] = useState("");
  const [breakdown, setBreakdown] = useState("");
  const [memoryTitle, setMemoryTitle] = useState("");
  const [memoryContent, setMemoryContent] = useState("");
  const [memoryKind, setMemoryKind] = useState("NOTE");
  const [historyEntry, setHistoryEntry] = useState<string | null>(null);
  const [historyItems, setHistoryItems] = useState<ProjectMemoryRevision[]>([]);
  const [historyLoading, setHistoryLoading] = useState<string | null>(null);
  const historyRequestId = useRef(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  useEffect(() => { if (!projectId && projects[0]) setProjectId(projects[0].id); }, [projects, projectId]);
  const load = useCallback(async () => {
    if (!projectId) return;
    try { const [p, m] = await Promise.all([api.plans(projectId), api.projectMemory(projectId)]); setPlans(p); setMemory(m); setError(null); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not load project workspace data."); }
  }, [projectId]);
  useEffect(() => { void load(); }, [load]);
  const createPlan = async () => {
    if (!projectId) return;
    setBusy(true); setError(null);
    try { const tasks = breakdown.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => { const [rawTitle, rawPriority, rawDependencies] = line.split("|"); const deps = (rawDependencies ?? "").split(",").map((value) => value.trim()).filter(Boolean).map((value) => Number(value) - 1); return { title: rawTitle.trim(), priority: (rawPriority?.trim().toUpperCase() || "MEDIUM"), dependencies: deps }; }); await api.createPlan(projectId, { title, objective, tasks }); setTitle(""); setObjective(""); setBreakdown(""); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not save plan."); } finally { setBusy(false); }
  };
  const saveMemory = async () => {
    if (!projectId) return;
    setBusy(true); setError(null);
    try { await api.createMemory(projectId, { kind: memoryKind, title: memoryTitle, content: memoryContent, tags: [] }); setMemoryTitle(""); setMemoryContent(""); setMemoryKind("NOTE"); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not save memory."); } finally { setBusy(false); }
  };
  const handoff = async (plan: ProjectPlan) => { setBusy(true); setError(null); try { await api.handoffPlan(plan.id); const progress = await api.planProgress(plan.id); setProgressByPlan((previous) => ({ ...previous, [plan.id]: progress })); await load(); } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Task handoff failed."); } finally { setBusy(false); } };
  const checkProgress = async (plan: ProjectPlan) => { setProgressLoading(plan.id); setError(null); try { const progress = await api.planProgress(plan.id); setProgressByPlan((previous) => ({ ...previous, [plan.id]: progress })); } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not load plan progress."); } finally { setProgressLoading(null); } };
  const archive = async (entry: ProjectMemory) => { setBusy(true); setError(null); try { await api.archiveMemory(entry.id); await load(); } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not archive memory."); } finally { setBusy(false); } };
  const showHistory = async (entry: ProjectMemory) => {
    if (historyEntry === entry.id) { historyRequestId.current += 1; setHistoryEntry(null); setHistoryItems([]); return; }
    const requestId = ++historyRequestId.current;
    setHistoryLoading(entry.id); setError(null);
    try { const result = await api.memoryHistory(entry.id); if (historyRequestId.current === requestId) { setHistoryEntry(entry.id); setHistoryItems(result.items); } }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not load memory history."); }
    finally { if (historyRequestId.current === requestId) setHistoryLoading(null); }
  };
  const exportMemory = async () => {
    if (!projectId) return;
    setExporting(true); setError(null);
    try {
      const backup = await api.exportProjectMemory(projectId);
      const url = URL.createObjectURL(new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" }));
      const link = document.createElement("a"); link.href = url; link.download = backup.filename; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (cause) { setError(cause instanceof ApiError ? cause.message : "Could not export project memory."); }
    finally { setExporting(false); }
  };
  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">PROJECT WORKSPACE / M02 + M06</div><h1>Planning & Memory</h1><p className="text-sm text-muted">Create explicit project plans, hand breakdowns to the task engine, and keep notes scoped to each project.</p></div><label className="field"><span className="field-label">Project</span><select className="input" value={projectId} onChange={(e) => { historyRequestId.current += 1; setHistoryEntry(null); setHistoryItems([]); setProjectId(e.target.value); }}><option value="" disabled>Select a project</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label></header>
    {error ? <Banner tone="danger" title="Workspace request failed">{error}</Banner> : null}
    {!projects.length ? <Card><CardBody><EmptyState title="Create a project first" body="Plans and memory are always attached to a real project." /></CardBody></Card> : <div className="grid grid-2">
      <Card><CardHead title="New project plan" subtitle="Tasks are created only after you choose handoff." /><CardBody><div className="stack"><Field label="Plan title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} /></Field><Field label="Objective"><textarea className="input" rows={3} value={objective} onChange={(e) => setObjective(e.target.value)} maxLength={8000} /></Field><Field label="Task breakdown" hint="One task per line: title | priority (optional) | prerequisite line numbers (optional). Example: Add tests | HIGH | 1"><textarea className="input" rows={4} value={breakdown} onChange={(e) => setBreakdown(e.target.value)} /></Field><Button variant="primary" loading={busy} disabled={!title.trim() || !objective.trim()} onClick={() => void createPlan()}>Save draft plan</Button></div></CardBody></Card>
      <Card><CardHead title="Project memory" subtitle="Notes and decisions stay isolated to the selected project." /><CardBody><div className="stack"><Button size="sm" variant="ghost" loading={exporting} disabled={busy || !projectId} onClick={() => void exportMemory()}>Export project memory</Button><Field label="Record type"><select className="input" value={memoryKind} onChange={(event) => setMemoryKind(event.target.value)}><option value="NOTE">Note</option><option value="DECISION">Decision</option><option value="ARCHITECTURE">Architecture</option><option value="REFERENCE">Reference</option></select></Field><Field label="Title"><input className="input" value={memoryTitle} onChange={(e) => setMemoryTitle(e.target.value)} maxLength={200} /></Field><Field label={memoryKind === "DECISION" ? "Decision" : "Content"}><textarea className="input" rows={3} value={memoryContent} onChange={(e) => setMemoryContent(e.target.value)} maxLength={12000} /></Field><Button loading={busy} disabled={!memoryTitle.trim() || !memoryContent.trim()} onClick={() => void saveMemory()}>Save {memoryKind === "DECISION" ? "decision" : "memory"}</Button></div><div className="list" style={{ marginTop: 18 }}>{memory.map((entry) => <div className="list-item" key={entry.id}><div className="list-item-main"><div className="list-item-title">{entry.title} <span className="badge">{entry.kind}</span></div><div className="text-xs text-muted">{entry.content}</div></div><div className="row"><Button size="sm" variant="ghost" loading={historyLoading === entry.id} onClick={() => void showHistory(entry)}>{historyEntry === entry.id ? "Hide history" : "History"}</Button><Button size="sm" variant="ghost" disabled={busy} onClick={() => void archive(entry)}>Archive</Button></div></div>)}{memory.length === 0 ? <div className="text-xs text-muted">No saved notes for this project.</div> : null}</div>{historyEntry ? <section aria-live="polite" style={{ marginTop: 18 }}><h3 className="text-sm">Revision history</h3><div className="list">{historyItems.map((item) => <div className="list-item" key={item.id}><div className="list-item-main"><div className="list-item-title">Revision {item.revision} · {item.change_type}</div><div className="list-item-meta">{item.recorded_at} · {item.actor}</div><div className="text-xs text-muted">{item.title}: {item.content}</div></div></div>)}</div></section> : null}</CardBody></Card>
      <Card style={{ gridColumn: "1 / -1" }}><CardHead title="Saved plans" subtitle="Progress is calculated from linked task-engine records." /><CardBody><div className="list">{plans.map((plan) => { const progress = progressByPlan[plan.id]; return <div className="list-item" key={plan.id}><div className="list-item-main"><div className="list-item-title">{plan.title}</div><div className="text-xs text-muted">{plan.objective} · {plan.task_breakdown.length} tasks · {plan.status}</div><div className="list-item-meta">{plan.task_breakdown.map((task, index) => `${index + 1}. ${task.title} [${task.priority ?? "MEDIUM"}]${task.dependencies?.length ? ` ← ${task.dependencies.map((dependency) => dependency + 1).join(",")}` : ""}`).join(" · ")}</div>{progress ? <div className="list-item-meta" aria-live="polite">{progress.completed}/{progress.total} completed · {progress.completion_percent}% · {progress.blocked} blocked · {progress.phase.replaceAll("_", " ")}</div> : null}{progress?.items.map((item) => <div className="list-item-meta" key={item.ordinal}>{item.ordinal + 1}. {item.title} — {item.status}{item.blocked_by.length ? ` · waiting for ${item.blocked_by.map((dependency) => dependency.title ?? `step ${dependency.ordinal + 1}`).join(", ")}` : ""}</div>)}</div><div className="row">{plan.task_breakdown_locked ? <span className="badge">HANDED OFF</span> : <Button size="sm" variant="primary" loading={busy} disabled={!plan.task_breakdown.length} onClick={() => void handoff(plan)}>Hand off tasks</Button>}<Button size="sm" variant="ghost" loading={progressLoading === plan.id} disabled={progressLoading !== null} onClick={() => void checkProgress(plan)}>Progress</Button></div></div>; })}{plans.length === 0 ? <div className="text-xs text-muted">No plans created for this project yet.</div> : null}</div></CardBody></Card>
    </div>}</div>;
}
