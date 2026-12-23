/**
 * One polling + live-event store for the whole app.
 *
 * The app has no state library. A single provider fetches the same fan-out the
 * original dashboard used (one `Promise.all` every 8 s) and merges the WebSocket
 * stream on top. Screens read slices; nothing polls on its own, so opening a
 * screen never adds a request.
 *
 * Every field here comes from an endpoint in `docs/api.md`. If a call fails the
 * previous data stays on screen and the failure is surfaced as a status, not as
 * an empty page.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiError,
  api,
  openEventStream,
  type AgentStatus,
  type Approval,
  type Backup,
  type Device,
  type EventItem,
  type Execution,
  type HealthResponse,
  type Me,
  type OpenCodeSession,
  type Project,
  type ReadinessResponse,
  type Task,
} from "../api";

const POLL_MS = 8000;
const MAX_EVENTS = 120;

export type Connection = "live" | "degraded" | "down" | "connecting";

type Snapshot = {
  status: AgentStatus | null;
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  projects: Project[];
  tasks: Task[];
  approvals: Approval[];
  executions: Execution[];
  sessions: OpenCodeSession[];
  devices: Device[];
  backups: Backup[];
  events: EventItem[];
  latestSeq: number;
};

const emptySnapshot: Snapshot = {
  status: null,
  health: null,
  readiness: null,
  projects: [],
  tasks: [],
  approvals: [],
  executions: [],
  sessions: [],
  devices: [],
  backups: [],
  events: [],
  latestSeq: 0,
};

export type AppData = Snapshot & {
  /** First load has finished at least once. */
  loaded: boolean;
  /** Refreshing right now. */
  busy: boolean;
  /** Last fetch failure, cleared by the next success. */
  error: ApiError | null;
  connection: Connection;
  /** Most recent event, or null. Screens use it to animate a row in. */
  lastEvent: EventItem | null;
  refresh: () => Promise<void>;
  /** Merge a response we already have so a mutation feels instant. */
  applyExecution: (execution: Execution) => void;
  applyApproval: (approval: Approval) => void;
  applyBackup: (backup: Backup) => void;
  applyTask: (task: Task) => void;
  applyProject: (project: Project) => void;
  /** Push a local event so Activity reflects a mutation before the poll. */
  noteLocalEvent: (event: Omit<EventItem, "seq">) => void;
};

const Context = createContext<AppData | null>(null);

export function useAppData(): AppData {
  const value = useContext(Context);
  if (!value) throw new Error("useAppData must be used inside <DataProvider>");
  return value;
}

/**
 * Non-throwing variant for components that can legitimately render before the
 * provider exists — the sign-in screen, where there is no session, therefore no
 * stream and nothing to report. Returns null and callers must say so honestly
 * rather than implying live data.
 */
export function useAppDataOptional(): AppData | null {
  return useContext(Context);
}

/** Merge by id, newest first, keeping a stable order for unchanged items. */
function upsert<T extends { id: string }>(items: T[], next: T): T[] {
  const index = items.findIndex((item) => item.id === next.id);
  if (index === -1) return [next, ...items];
  const copy = items.slice();
  copy[index] = next;
  return copy;
}

export function DataProvider({
  user,
  onUnauthorized,
  children,
}: {
  user: Me;
  onUnauthorized: () => void;
  children: React.ReactNode;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot>(emptySnapshot);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [connection, setConnection] = useState<Connection>("connecting");
  const [lastEvent, setLastEvent] = useState<EventItem | null>(null);

  const seqRef = useRef(0);
  const socketRef = useRef<WebSocket | null>(null);
  const retryRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const attemptRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      const [
        status,
        health,
        readiness,
        projectPage,
        taskPage,
        approvalPage,
        executionPage,
        sessionPage,
        deviceList,
        backupPage,
      ] = await Promise.all([
        api.agentStatus(),
        api.health(),
        api.readiness(),
        api.projects(),
        api.tasks(),
        api.approvals("PENDING"),
        api.executions(),
        api.opencodeSessions(20).catch(() => ({ items: [], total: 0 })),
        api.devices().catch(() => [] as Device[]),
        api.backups(),
      ]);
      if (!mountedRef.current) return;
      setSnapshot((previous) => ({
        ...previous,
        status,
        health,
        readiness,
        projects: projectPage.items,
        tasks: taskPage.items,
        approvals: approvalPage.items,
        executions: executionPage.items,
        sessions: sessionPage.items,
        devices: deviceList,
        backups: backupPage.items,
        latestSeq: Math.max(previous.latestSeq, status.counts.events_latest_seq ?? 0),
      }));
      setError(null);
      setConnection((previous) => (previous === "down" ? "degraded" : previous));
      setLoaded(true);
    } catch (cause) {
      if (!mountedRef.current) return;
      if (cause instanceof ApiError && cause.status === 401) {
        onUnauthorized();
        return;
      }
      setError(cause instanceof ApiError ? cause : new ApiError(0, "UNKNOWN", String(cause)));
      setConnection("down");
    } finally {
      if (mountedRef.current) setBusy(false);
    }
  }, [onUnauthorized]);

  // Initial load plus polling.
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), POLL_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  // Live stream, with backoff and replay from the last sequence seen.
  useEffect(() => {
    let closed = false;

    const connect = () => {
      if (closed) return;
      setConnection((previous) => (previous === "live" ? previous : "connecting"));
      const socket = openEventStream(seqRef.current, {
        onReady: (latest) => {
          if (closed) return;
          attemptRef.current = 0;
          setConnection("live");
          seqRef.current = Math.max(seqRef.current, latest);
          setSnapshot((previous) => ({ ...previous, latestSeq: Math.max(previous.latestSeq, latest) }));
        },
        onEvent: (event) => {
          if (closed) return;
          seqRef.current = Math.max(seqRef.current, event.seq);
          setLastEvent(event);
          setSnapshot((previous) => ({
            ...previous,
            events: [event, ...previous.events].slice(0, MAX_EVENTS),
            latestSeq: Math.max(previous.latestSeq, event.seq),
          }));
          // A state-changing event is a hint to re-read the authoritative rows;
          // the event payload is not trusted as a source of record.
          if (event.channel === "execution" || event.channel === "approval") {
            void refresh();
          }
        },
        onError: () => {
          if (closed) return;
          setConnection("degraded");
        },
      });

      socket.onopen = () => {
        if (closed) return;
        attemptRef.current = 0;
        setConnection("live");
      };

      socket.onclose = () => {
        if (closed) return;
        setConnection("degraded");
        attemptRef.current += 1;
        // 1s, 2s, 4s, capped at 8s: a phone on weak Wi-Fi recovers fast without
        // hammering the laptop.
        const delay = Math.min(8000, 1000 * 2 ** Math.min(attemptRef.current - 1, 3));
        retryRef.current = setTimeout(connect, delay);
      };

      socketRef.current = socket;
    };

    connect();

    return () => {
      closed = true;
      if (retryRef.current) clearTimeout(retryRef.current);
      socketRef.current?.close();
      socketRef.current = null;
    };
  }, [refresh]);

  // Backfill the REST event history once, so Activity is not empty before the
  // first live event arrives.
  useEffect(() => {
    let cancelled = false;
    void api
      .events(0)
      .then((page) => {
        if (cancelled) return;
        setSnapshot((previous) => ({
          ...previous,
          events: previous.events.length > 0 ? previous.events : [...page.items].reverse(),
          latestSeq: Math.max(previous.latestSeq, page.latest_seq),
        }));
        seqRef.current = Math.max(seqRef.current, page.latest_seq);
      })
      .catch(() => {
        // A failed backfill only means Activity starts from live events.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const applyExecution = useCallback((execution: Execution) => {
    setSnapshot((previous) => ({ ...previous, executions: upsert(previous.executions, execution) }));
  }, []);

  const applyApproval = useCallback((approval: Approval) => {
    setSnapshot((previous) => {
      const remaining = previous.approvals.filter((item) => item.id !== approval.id);
      return {
        ...previous,
        approvals: approval.status === "PENDING" ? [approval, ...remaining] : remaining,
      };
    });
  }, []);

  const applyBackup = useCallback((backup: Backup) => {
    setSnapshot((previous) => ({ ...previous, backups: upsert(previous.backups, backup) }));
  }, []);

  const applyTask = useCallback((task: Task) => {
    setSnapshot((previous) => ({ ...previous, tasks: upsert(previous.tasks, task) }));
  }, []);

  const applyProject = useCallback((project: Project) => {
    setSnapshot((previous) => ({ ...previous, projects: upsert(previous.projects, project) }));
  }, []);

  const noteLocalEvent = useCallback((event: Omit<EventItem, "seq">) => {
    setSnapshot((previous) => {
      const seq = previous.latestSeq + 1;
      return {
        ...previous,
        events: [{ ...event, seq }, ...previous.events].slice(0, MAX_EVENTS),
        latestSeq: seq,
      };
    });
  }, []);

  const value = useMemo<AppData>(
    () => ({
      ...snapshot,
      loaded,
      busy,
      error,
      connection,
      lastEvent,
      refresh,
      applyExecution,
      applyApproval,
      applyBackup,
      applyTask,
      applyProject,
      noteLocalEvent,
    }),
    [
      snapshot,
      loaded,
      busy,
      error,
      connection,
      lastEvent,
      refresh,
      applyExecution,
      applyApproval,
      applyBackup,
      applyTask,
      applyProject,
      noteLocalEvent,
    ],
  );

  // `user` is part of the identity of this provider; a change re-mounts it.
  void user;

  return <Context.Provider value={value}>{children}</Context.Provider>;
}
