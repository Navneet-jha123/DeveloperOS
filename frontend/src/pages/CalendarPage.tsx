import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type CalendarEvent } from "../api";
import { useAppData } from "../data/store";
import { Badge, Banner, Button, Card, CardBody, CardHead, EmptyState, Field } from "../components/ui";
import { Icon } from "../components/Icons";

function localInputValue(date: Date): string {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function displayTime(value: string): string {
  return new Date(value).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

export function CalendarPage() {
  const { projects } = useAppData();
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [total, setTotal] = useState(0);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [projectId, setProjectId] = useState("");
  const [startsAt, setStartsAt] = useState(() => localInputValue(new Date(Date.now() + 60 * 60_000)));
  const [endsAt, setEndsAt] = useState(() => localInputValue(new Date(Date.now() + 2 * 60 * 60_000)));
  const [from, setFrom] = useState(() => localInputValue(new Date(Date.now() - 12 * 60 * 60_000)));
  const [until, setUntil] = useState(() => localInputValue(new Date(Date.now() + 14 * 24 * 60 * 60_000)));
  const [statusFilter, setStatusFilter] = useState<"SCHEDULED" | "COMPLETED" | "CANCELLED" | "ALL">("SCHEDULED");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!from || !until) return;
    setLoading(true);
    try {
      const page = await api.calendarEvents(new Date(from).toISOString(), new Date(until).toISOString(), statusFilter === "ALL" ? undefined : statusFilter);
      setEvents(page.items);
      setTotal(page.total);
      setError(null);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "Calendar events could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [from, until, statusFilter]);

  useEffect(() => { void load(); }, [load]);

  const save = async () => {
    setBusy("create"); setError(null);
    try {
      const body = {
        title,
        description,
        starts_at: new Date(startsAt).toISOString(),
        ends_at: new Date(endsAt).toISOString(),
        timezone_name: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
        project_id: projectId || null,
      };
      if (editingId) await api.updateCalendarEvent(editingId, body);
      else await api.createCalendarEvent(body);
      setEditingId(null); setTitle(""); setDescription(""); await load();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Calendar event could not be saved.");
    } finally { setBusy(null); }
  };

  const beginEdit = (event: CalendarEvent) => {
    setEditingId(event.id);
    setTitle(event.title);
    setDescription(event.description);
    setProjectId(event.project_id ?? "");
    setStartsAt(localInputValue(new Date(event.starts_at)));
    setEndsAt(localInputValue(new Date(event.ends_at)));
    setError(null);
  };

  const cancelEdit = () => {
    setEditingId(null);
    setTitle("");
    setDescription("");
  };

  const transition = async (event: CalendarEvent, action: "complete" | "cancel") => {
    setBusy(event.id); setError(null);
    try {
      if (action === "complete") await api.completeCalendarEvent(event.id);
      else await api.cancelCalendarEvent(event.id);
      await load();
    } catch (cause) {
      setError(cause instanceof ApiError ? `${cause.code}: ${cause.message}` : "Calendar event could not be updated.");
    } finally { setBusy(null); }
  };

  return <div className="page">
    <header className="page-head"><div><div className="eyebrow">M10 / LOCAL PLANNING</div><h1>Calendar</h1><p className="text-sm text-muted">Events are saved locally. Times are stored in UTC and displayed in this browser’s timezone; nothing is sent to a calendar provider.</p></div><Button size="sm" variant="ghost" loading={loading} onClick={() => void load()}>Refresh</Button></header>
    {error ? <Banner tone="danger" title="Calendar request failed">{error}</Banner> : null}
    <Card><CardHead title={editingId ? "Edit event" : "Schedule an event"} subtitle="Add a real time block to the shared command-centre calendar." icon={<Icon.activity size={15} />} /><CardBody><div className="grid grid-2"><Field label="Title"><input className="input" value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200} /></Field><Field label="Project"><select className="input" value={projectId} onChange={(event) => setProjectId(event.target.value)}><option value="">Personal</option>{projects.filter((project) => project.status === "ACTIVE").map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}</select></Field><Field label="Starts"><input className="input" type="datetime-local" value={startsAt} onChange={(event) => setStartsAt(event.target.value)} /></Field><Field label="Ends"><input className="input" type="datetime-local" value={endsAt} onChange={(event) => setEndsAt(event.target.value)} /></Field><Field label="Description"><textarea className="input" rows={2} value={description} onChange={(event) => setDescription(event.target.value)} maxLength={4000} /></Field><div className="row" style={{ alignItems: "end" }}><Button variant="primary" loading={busy === "create"} disabled={!title.trim() || !startsAt || !endsAt} onClick={() => void save()}>{editingId ? "Update event" : "Save event"}</Button>{editingId ? <Button variant="ghost" disabled={busy !== null} onClick={cancelEdit}>Cancel edit</Button> : null}</div></div></CardBody></Card>
    <Card><CardHead title="Schedule" subtitle={`${total} event${total === 1 ? "" : "s"} · shown in local time`} actions={<label className="field"><span className="field-label">Status</span><select className="input" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as typeof statusFilter)}><option value="SCHEDULED">Scheduled</option><option value="COMPLETED">Completed</option><option value="CANCELLED">Cancelled</option><option value="ALL">All statuses</option></select></label>} /><CardBody><div className="row"><Field label="From"><input className="input" type="datetime-local" value={from} onChange={(event) => setFrom(event.target.value)} /></Field><Field label="Until"><input className="input" type="datetime-local" value={until} onChange={(event) => setUntil(event.target.value)} /></Field></div>{loading && !events.length ? <div className="text-sm text-muted">Loading scheduled events…</div> : events.length ? <div className="list">{events.map((event) => <div className="list-item" key={event.id}><span className="list-item-main"><span className="list-item-title">{event.title}</span><span className="list-item-meta">{displayTime(event.starts_at)} – {displayTime(event.ends_at)} · {event.project_name ?? "Personal"} · {event.timezone_name}</span>{event.description ? <span className="text-xs text-muted">{event.description}</span> : null}</span><div className="row"><Badge value={event.status} tone={event.status === "SCHEDULED" ? "info" : event.status === "COMPLETED" ? "ok" : "warn"} />{event.status === "SCHEDULED" ? <><Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => beginEdit(event)}>Edit</Button><Button size="sm" variant="ghost" loading={busy === event.id} onClick={() => void transition(event, "complete")}>Complete</Button><Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void transition(event, "cancel")}>Cancel</Button></> : null}</div></div>)}</div> : <EmptyState icon={<Icon.activity size={18} />} title={loading ? "Loading schedule" : "No events in this range"} body={loading ? "Reading saved local calendar entries." : "Schedule an event or widen the date range. No events are generated."} />}</CardBody></Card>
  </div>;
}
