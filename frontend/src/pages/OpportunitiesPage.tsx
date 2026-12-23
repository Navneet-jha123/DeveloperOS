import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type Opportunity, type ProjectPlan } from "../api";
import { useAppData } from "../data/store";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";
import { Icon } from "../components/Icons";

const STATUSES = ["SAVED", "ELIGIBLE", "INELIGIBLE", "APPLIED", "IN_PROGRESS", "CLOSED"];
const KINDS = ["INTERNSHIP", "COMPETITION", "LEARNING", "PROGRAM", "PROJECT"];

function withLocalOffset(value: string): string {
  const date = new Date(value);
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const absolute = Math.abs(offset);
  const hours = String(Math.floor(absolute / 60)).padStart(2, "0");
  const minutes = String(absolute % 60).padStart(2, "0");
  return `${value}:00${sign}${hours}:${minutes}`;
}

function localToday(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

export function OpportunitiesPage() {
  const { projects } = useAppData();
  const [items, setItems] = useState<Opportunity[]>([]);
  const [title, setTitle] = useState("");
  const [organization, setOrganization] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [kind, setKind] = useState("INTERNSHIP");
  const [deadline, setDeadline] = useState("");
  const [summary, setSummary] = useState("");
  const [eligibility, setEligibility] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [linkTarget, setLinkTarget] = useState<Opportunity | null>(null);
  const [linkProject, setLinkProject] = useState("");
  const [linkPlan, setLinkPlan] = useState("");
  const [plans, setPlans] = useState<ProjectPlan[]>([]);
  const [reminderTarget, setReminderTarget] = useState<Opportunity | null>(null);
  const [reminderDueAt, setReminderDueAt] = useState("");

  const load = useCallback(async () => {
    try { const result = await api.opportunities(); setItems(result.items); setError(null); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Opportunity records could not be loaded."); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!linkProject) { setPlans([]); return; }
    let live = true;
    void api.plans(linkProject).then((result) => { if (live) setPlans(result); }).catch((cause) => { if (live) setError(cause instanceof ApiError ? cause.message : "Project plans could not be loaded."); });
    return () => { live = false; };
  }, [linkProject]);

  const create = async () => {
    setBusy(true); setError(null);
    try {
      await api.createOpportunity({ kind, title, organization, source_url: sourceUrl, source_label: "User provided", summary, deadline: deadline || null, eligibility, relevance_score: 50, notes: "" });
      setTitle(""); setOrganization(""); setSourceUrl(""); setDeadline(""); setSummary(""); setEligibility(""); await load();
    } catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Opportunity could not be saved."); }
    finally { setBusy(false); }
  };
  const updateStatus = async (item: Opportunity, next: string) => {
    try { await api.updateOpportunity(item.id, { status: next }); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Status could not be updated."); }
  };
  const savePlanLink = async () => {
    if (!linkTarget) return;
    setBusy(true);
    try { await api.updateOpportunity(linkTarget.id, { project_id: linkProject || null, preparation_plan_id: linkPlan || null }); setLinkTarget(null); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Preparation plan could not be linked."); }
    finally { setBusy(false); }
  };
  const startLink = (item: Opportunity) => { setLinkTarget(item); setLinkProject(item.project_id ?? ""); setLinkPlan(item.preparation_plan_id ?? ""); };
  const scheduleReminder = async () => {
    if (!reminderTarget || !reminderDueAt) return;
    setBusy(true); setError(null);
    try {
      await api.createReminder({
        title: `Deadline: ${reminderTarget.title}`,
        body: `Recorded opportunity deadline: ${reminderTarget.deadline}. ${reminderTarget.source_url}`,
        due_at: withLocalOffset(reminderDueAt),
        opportunity_id: reminderTarget.id,
      });
      setReminderTarget(null); setReminderDueAt(""); await load();
    } catch (cause) { setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Deadline reminder could not be scheduled."); }
    finally { setBusy(false); }
  };
  const cancelDeadlineReminder = async (item: Opportunity) => {
    if (!item.reminder_id) return;
    try { await api.cancelReminder(item.reminder_id); await load(); }
    catch (cause) { setError(cause instanceof ApiError ? cause.message : "Deadline reminder could not be cancelled."); }
  };

  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M08 / SOURCE-TRACKED OPPORTUNITIES</div><h1>Opportunities</h1><p className="text-sm text-muted">Save listings you find from their source, record real deadlines and track your own eligibility and application status. No listings or deadlines are generated.</p></div><Button size="sm" variant="ghost" onClick={() => void load()}>Refresh</Button></header>
    {error ? <Banner tone="danger" title="Opportunity action failed">{error}</Banner> : null}
    <Card><CardHead title="Save a sourced opportunity" subtitle="The source link is required and duplicate links are rejected." icon={<Icon.search size={15} />} /><CardBody><div className="grid grid-2">
      <Field label="Title"><input className="input" value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} /></Field>
      <Field label="Type"><select className="input" value={kind} onChange={(event) => setKind(event.target.value)}>{KINDS.map((item) => <option key={item}>{item}</option>)}</select></Field>
      <Field label="Organization"><input className="input" value={organization} onChange={(event) => setOrganization(event.target.value)} maxLength={160} /></Field>
      <Field label="Source URL" hint="Paste the real listing page; the app stores but does not fetch it."><input className="input" type="url" value={sourceUrl} onChange={(event) => setSourceUrl(event.target.value)} maxLength={2048} placeholder="https://…" /></Field>
      <Field label="Deadline" hint="Only enter a date shown by the source."><input className="input" type="date" value={deadline} onChange={(event) => setDeadline(event.target.value)} /></Field>
      <Field label="Eligibility notes"><input className="input" value={eligibility} onChange={(event) => setEligibility(event.target.value)} maxLength={4000} /></Field>
      <Field label="Summary"><textarea className="input" rows={2} value={summary} onChange={(event) => setSummary(event.target.value)} maxLength={4000} /></Field>
      <div className="row" style={{ alignItems: "end" }}><Button variant="primary" loading={busy} disabled={!title.trim() || !sourceUrl.trim()} onClick={() => void create()}>Save opportunity</Button></div>
    </div></CardBody></Card>

    <Card><CardHead title="Saved opportunities" subtitle={`${items.length} saved · ordered by upcoming deadline`} icon={<Icon.activity size={15} />} /><CardBody>{items.length ? <div className="list">{items.map((item) => <div className="list-item" key={item.id} style={{ alignItems: "flex-start" }}><div className="list-item-main"><div className="row" style={{ flexWrap: "wrap" }}><span className="list-item-title">{item.title}</span><Badge value={item.kind} tone="info" /></div><div className="list-item-meta">{item.organization || "Organization not recorded"} · {item.deadline ? `Deadline ${item.deadline}` : "No deadline recorded"} · relevance {item.relevance_score}/100</div>{item.eligibility ? <div className="text-xs text-muted">Eligibility: {item.eligibility}</div> : null}{item.project_id ? <div className="text-xs text-muted">Preparation plan linked to project {projects.find((project) => project.id === item.project_id)?.name ?? "(unavailable)"}</div> : null}{item.reminder_status ? <div className="text-xs text-muted">Deadline reminder: {item.reminder_status.toLowerCase()} · {item.reminder_due_at ? new Date(item.reminder_due_at).toLocaleString() : "time unavailable"}</div> : null}<a className="text-xs" href={item.source_url} target="_blank" rel="noreferrer">Open source listing</a></div><div className="stack" style={{ minWidth: 160 }}><select className="input" aria-label={`Status for ${item.title}`} value={item.status} onChange={(event) => void updateStatus(item, event.target.value)}>{STATUSES.map((status) => <option key={status}>{status}</option>)}</select><Button size="sm" variant="ghost" onClick={() => startLink(item)}>Link preparation plan</Button>{item.reminder_status === "SCHEDULED" ? <Button size="sm" variant="quiet" onClick={() => void cancelDeadlineReminder(item)}>Cancel reminder</Button> : item.deadline && item.deadline >= localToday() ? <Button size="sm" variant="quiet" onClick={() => { setReminderTarget(item); setReminderDueAt(""); }}>Schedule reminder</Button> : null}</div></div>)}</div> : <EmptyState icon={<Icon.search size={18} />} title="No opportunities saved" body="Save a listing from its real source to track its deadline and application progress." />}</CardBody></Card>

    {reminderTarget ? <Card><CardHead title="Schedule deadline reminder" subtitle={reminderTarget.title} /><CardBody><form className="grid grid-2" onSubmit={(event) => { event.preventDefault(); void scheduleReminder(); }}><Field label="Reminder time" hint={`Uses this device's time zone. Choose a time on or before ${reminderTarget.deadline}.`}><input className="input" type="datetime-local" required value={reminderDueAt} onChange={(event) => setReminderDueAt(event.target.value)} /></Field><div className="row" style={{ alignItems: "end" }}><Button type="submit" variant="primary" loading={busy} disabled={!reminderDueAt}>Schedule reminder</Button><Button type="button" variant="ghost" onClick={() => { setReminderTarget(null); setReminderDueAt(""); }}>Cancel</Button></div></form></CardBody></Card> : null}

    {linkTarget ? <Card><CardHead title={`Link a preparation plan`} subtitle={linkTarget.title} /><CardBody><div className="grid grid-2"><Field label="Project"><select className="input" value={linkProject} onChange={(event) => { setLinkProject(event.target.value); setLinkPlan(""); }}><option value="">No project</option>{projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></Field><Field label="Plan"><select className="input" disabled={!linkProject} value={linkPlan} onChange={(event) => setLinkPlan(event.target.value)}><option value="">No plan linked</option>{plans.map((plan) => <option key={plan.id} value={plan.id}>{plan.title}</option>)}</select></Field><div className="row"><Button loading={busy} onClick={() => void savePlanLink()}>Save link</Button><Button variant="ghost" onClick={() => setLinkTarget(null)}>Cancel</Button></div></div></CardBody></Card> : null}
  </div>;
}
