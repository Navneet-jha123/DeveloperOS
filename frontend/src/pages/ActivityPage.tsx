/** Activity: the full event log, live. Newest first. */

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ApiError, api, type NotificationItem, type ReminderItem } from "../api";
import { useAppData } from "../data/store";
import { ago, channelLabel, humanise, shortId } from "../lib/format";
import { channelTone } from "../lib/status";
import { Icon } from "../components/Icons";
import { Badge, Button, Card, CardBody, CardHead, EmptyState, Field, Segmented } from "../components/ui";

function localDateTimeAfter(hours: number): string {
  const date = new Date(Date.now() + hours * 60 * 60 * 1000);
  date.setSeconds(0, 0);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export function ActivityPage() {
  const { events, latestSeq, connection, refresh, busy, loaded } = useAppData();
  const [channel, setChannel] = useState<string>("all");
  const [expanded, setExpanded] = useState<number | null>(null);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [notificationCount, setNotificationCount] = useState(0);
  const [notificationTotal, setNotificationTotal] = useState(0);
  const [notificationLoading, setNotificationLoading] = useState(false);
  const [notificationError, setNotificationError] = useState<string | null>(null);
  const [notificationAction, setNotificationAction] = useState<string | null>(null);
  const [reminders, setReminders] = useState<ReminderItem[]>([]);
  const [reminderTitle, setReminderTitle] = useState("");
  const [reminderBody, setReminderBody] = useState("");
  const [reminderDueAt, setReminderDueAt] = useState(localDateTimeAfter(1));
  const [reminderLoading, setReminderLoading] = useState(false);
  const [reminderAction, setReminderAction] = useState<string | null>(null);
  const [reminderError, setReminderError] = useState<string | null>(null);

  const loadNotifications = useCallback(async () => {
    setNotificationLoading(true);
    try {
      const page = await api.notifications(false, 50, 0);
      setNotifications(page.items);
      setNotificationCount(page.unread_count);
      setNotificationTotal(page.total);
      setNotificationError(null);
    } catch (cause) {
      setNotificationError(cause instanceof ApiError ? cause.message : "Notifications could not be loaded.");
    } finally {
      setNotificationLoading(false);
    }
  }, []);

  useEffect(() => { void loadNotifications(); }, [loadNotifications]);

  const loadReminders = useCallback(async () => {
    setReminderLoading(true);
    try {
      const page = await api.reminders("SCHEDULED", 50, 0);
      setReminders(page.items);
      setReminderError(null);
    } catch (cause) {
      setReminderError(cause instanceof ApiError ? cause.message : "Reminders could not be loaded.");
    } finally {
      setReminderLoading(false);
    }
  }, []);

  useEffect(() => { void loadReminders(); }, [loadReminders]);

  const scheduleReminder = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setReminderAction("create");
    try {
      await api.createReminder({
        title: reminderTitle.trim(),
        body: reminderBody.trim(),
        due_at: new Date(reminderDueAt).toISOString(),
      });
      setReminderTitle("");
      setReminderBody("");
      setReminderDueAt(localDateTimeAfter(1));
      await loadReminders();
    } catch (cause) {
      setReminderError(cause instanceof ApiError ? cause.message : "The reminder could not be scheduled.");
    } finally {
      setReminderAction(null);
    }
  };

  const cancelReminder = async (id: string) => {
    setReminderAction(id);
    try {
      const updated = await api.cancelReminder(id);
      setReminders((items) => updated.status === "SCHEDULED" ? items : items.filter((item) => item.id !== id));
      setReminderError(null);
    } catch (cause) {
      setReminderError(cause instanceof ApiError ? cause.message : "The reminder could not be cancelled.");
    } finally {
      setReminderAction(null);
    }
  };

  const markNotificationRead = async (id: string) => {
    setNotificationAction(id);
    try {
      const updated = await api.readNotification(id);
      setNotifications((items) => items.map((item) => item.id === id ? updated : item));
      setNotificationCount((count) => Math.max(0, count - (notifications.find((item) => item.id === id)?.read_at ? 0 : 1)));
      setNotificationError(null);
    } catch (cause) {
      setNotificationError(cause instanceof ApiError ? cause.message : "Notification state could not be updated.");
    } finally {
      setNotificationAction(null);
    }
  };

  const dismissNotification = async (id: string) => {
    setNotificationAction(id);
    try {
      const updated = await api.dismissNotification(id);
      setNotifications((items) => items.filter((item) => item.id !== id));
      setNotificationTotal((total) => Math.max(0, total - 1));
      setNotificationCount((count) => Math.max(0, count - (updated.read_at ? 0 : 1)));
      setNotificationError(null);
    } catch (cause) {
      setNotificationError(cause instanceof ApiError ? cause.message : "Notification could not be dismissed.");
    } finally {
      setNotificationAction(null);
    }
  };

  const markAllNotificationsRead = async () => {
    setNotificationAction("all");
    try {
      await api.readAllNotifications();
      await loadNotifications();
    } catch (cause) {
      setNotificationError(cause instanceof ApiError ? cause.message : "Notifications could not be marked read.");
    } finally {
      setNotificationAction(null);
    }
  };

  const channels = useMemo(() => {
    const set = new Set(events.map((event) => event.channel));
    return ["all", ...Array.from(set).sort()];
  }, [events]);

  const visible = useMemo(
    () => (channel === "all" ? events : events.filter((event) => event.channel === channel)),
    [events, channel],
  );

  return (
    <div className="page">
      <Card>
        <CardHead
          title="Reminders"
          subtitle="Scheduled locally and delivered into this authenticated inbox."
          icon={<Icon.bell size={15} />}
          actions={<Button size="sm" variant="ghost" onClick={() => void loadReminders()} loading={reminderLoading}>Refresh</Button>}
        />
        {reminderError ? <div className="card-body text-sm" role="alert" data-tone="danger">{reminderError}</div> : null}
        <CardBody>
          <div className="grid grid-2">
            <form className="stack" onSubmit={(event) => void scheduleReminder(event)}>
              <Field label="Title" htmlFor="reminder-title">
                <input id="reminder-title" className="input" required maxLength={200} value={reminderTitle} onChange={(event) => setReminderTitle(event.target.value)} />
              </Field>
              <Field label="Details (optional)" htmlFor="reminder-body">
                <textarea id="reminder-body" className="input" rows={2} maxLength={1000} value={reminderBody} onChange={(event) => setReminderBody(event.target.value)} />
              </Field>
              <Field label="Due time" htmlFor="reminder-due" hint="Interpreted in this device's time zone; stored as UTC.">
                <input id="reminder-due" className="input" type="datetime-local" required value={reminderDueAt} onChange={(event) => setReminderDueAt(event.target.value)} />
              </Field>
              <Button type="submit" variant="primary" loading={reminderAction === "create"} disabled={!reminderTitle.trim() || !reminderDueAt}>Schedule reminder</Button>
            </form>
            <div>
              {reminders.length === 0 ? (
                <EmptyState title={reminderLoading ? "Loading reminders" : "No scheduled reminders"} body="A due reminder becomes a persistent notification and event." />
              ) : (
                <ul className="list">
                  {reminders.map((item) => (
                    <li className="list-item" key={item.id}>
                      <Badge value={item.status} tone="info" />
                      <div className="list-item-main">
                        <div className="list-item-title">{item.title}</div>
                        {item.body ? <div className="text-xs text-muted">{item.body}</div> : null}
                        <div className="list-item-meta">{new Date(item.due_at).toLocaleString()}</div>
                      </div>
                      <div className="list-item-trail">
                        <Button size="sm" variant="ghost" disabled={reminderAction !== null} loading={reminderAction === item.id} onClick={() => void cancelReminder(item.id)}>Cancel</Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHead
          title="Notification inbox"
          subtitle={`${notificationTotal} visible · ${notificationCount} unread`}
          icon={<Icon.bell size={15} />}
          actions={
            <>
              <Button size="sm" variant="ghost" onClick={() => void loadNotifications()} loading={notificationLoading}>Refresh</Button>
              <Button size="sm" variant="quiet" onClick={() => void markAllNotificationsRead()} disabled={!notificationCount || notificationAction !== null}>Mark all read</Button>
            </>
          }
        />
        {notificationError ? <div className="card-body text-sm" role="alert" data-tone="danger">{notificationError}</div> : null}
        {notifications.length === 0 ? (
          <EmptyState title={notificationLoading ? "Loading notifications" : "Inbox clear"} body="Approvals and important execution results are saved here until dismissed." />
        ) : (
          <ul className="list">
            {notifications.map((item) => (
              <li className="list-item" key={item.id}>
                <Badge value={item.category} tone={item.tone} />
                <div className="list-item-main">
                  <div className="list-item-title">{item.title}{item.read_at ? null : <span className="text-xs text-muted"> · Unread</span>}</div>
                  <div className="text-xs text-muted">{item.body}</div>
                  <div className="list-item-meta">{ago(item.created_at)} · event #{item.event_seq}</div>
                </div>
                <div className="list-item-trail">
                  {!item.read_at ? <Button size="sm" variant="ghost" disabled={notificationAction !== null} onClick={() => void markNotificationRead(item.id)}>Read</Button> : null}
                  <Button size="sm" variant="ghost" disabled={notificationAction !== null} onClick={() => void dismissNotification(item.id)}>Dismiss</Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <CardHead
          title="Event stream"
          subtitle={`${events.length} events in view · latest seq ${latestSeq}`}
          icon={<Icon.activity size={15} />}
          actions={
            <>
              <span
                className="conn"
                data-state={connection === "live" ? "live" : connection === "down" ? "down" : "degraded"}
              >
                <span className="pulse-dot" data-live={connection === "live" ? "true" : undefined} />
                {connection === "live" ? "Live" : connection === "down" ? "Offline" : "Reconnecting"}
              </span>
              <Button size="sm" variant="ghost" icon={<Icon.refresh size={13} />} onClick={() => void refresh()} loading={busy}>
                Refresh
              </Button>
            </>
          }
        />

        <div className="filters">
          <Segmented
            label="Filter by channel"
            value={channel}
            onChange={setChannel}
            options={channels.slice(0, 5).map((name) => ({
              value: name,
              label: name === "all" ? "All" : channelLabel(name),
            }))}
          />
          <span className="spacer" />
          <span className="text-xs text-muted">{visible.length} shown</span>
        </div>

        {visible.length === 0 ? (
          <EmptyState
            icon={<Icon.activity size={18} />}
            title={!loaded ? "Loading events" : "No events yet"}
            body="Every state change writes an event. Newest appear here as they happen."
          />
        ) : (
          <div style={{ maxHeight: "70vh", overflowY: "auto" }}>
            <ul className="list">
              {visible.map((event) => {
                const isOpen = expanded === event.seq;
                return (
                  <li key={event.seq} className="list-item" style={{ alignItems: "flex-start" }}>
                    <span
                      className="badge badge-plain"
                      data-tone={channelTone(event.channel)}
                      style={{ marginTop: 2, flex: "none" }}
                    >
                      {channelLabel(event.channel)}
                    </span>
                    <div className="list-item-main">
                      <div className="list-item-title" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        {humanise(event.type)}
                        <span className="mono text-xs text-muted">#{event.seq}</span>
                      </div>
                      <div className="list-item-meta">
                        <span>{event.created_at ? ago(event.created_at) : "—"}</span>
                        {event.execution_id ? (
                          <>
                            <span>·</span>
                            <span className="mono">exec {shortId(event.execution_id)}</span>
                          </>
                        ) : null}
                        {event.task_id ? (
                          <>
                            <span>·</span>
                            <span className="mono">task {shortId(event.task_id)}</span>
                          </>
                        ) : null}
                      </div>
                      {isOpen ? (
                        <pre className="code-block" style={{ marginTop: 8 }}>
                          {JSON.stringify(event.payload, null, 2)}
                        </pre>
                      ) : null}
                    </div>
                    <div className="list-item-trail">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setExpanded(isOpen ? null : event.seq)}
                        aria-expanded={isOpen}
                      >
                        {isOpen ? "Hide" : "Payload"}
                      </Button>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </Card>

      <div className="grid grid-2 stagger">
        <Card>
          <CardHead title="What the stream guarantees" icon={<Icon.info size={15} />} />
          <div className="card-body stack" style={{ gap: 10 }}>
            {[
              ["Monotonic seq", "Every event has a strictly increasing sequence number, so a gap is detectable."],
              ["Replay on reconnect", "A dropped link reconnects with the last seq it saw and receives the backlog."],
              ["Append-only", "Events are never rewritten; they are the audit trail of everything that happened."],
            ].map(([title, body]) => (
              <div key={title} className="row" style={{ alignItems: "flex-start", gap: 10 }}>
                <span style={{ color: "var(--ok)", marginTop: 2 }}>
                  <Icon.check size={14} />
                </span>
                <div>
                  <div className="text-sm" style={{ fontWeight: 550 }}>
                    {title}
                  </div>
                  <div className="text-xs text-muted">{body}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card>
          <CardHead title="Channels seen" icon={<Icon.layers size={15} />} />
          <div className="card-body stack" style={{ gap: 8 }}>
            {channels.length <= 1 ? (
              <span className="text-xs text-muted">No channels yet.</span>
            ) : (
              channels
                .filter((name) => name !== "all")
                .map((name) => (
                  <div key={name} className="row" style={{ justifyContent: "space-between" }}>
                    <Badge value={channelLabel(name)} tone={channelTone(name)} />
                    <span className="text-xs text-muted tabular">
                      {events.filter((event) => event.channel === name).length} events
                    </span>
                  </div>
                ))
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
