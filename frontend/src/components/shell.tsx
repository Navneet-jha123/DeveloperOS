/** App shell: sidebar, top bar, mobile tab bar, command palette. */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAppData } from "../data/store";
import { api, type SearchResult } from "../api";
import { endSession } from "../lib/session";
import { until } from "../lib/format";
import { isLive } from "../lib/status";
import { useDialog, useIsMobile, useNow, useOutsideClick } from "../lib/hooks";
import { GROUP_LABEL, NAV_GROUPS, NAV_ITEMS, navItem, type ViewId } from "../lib/nav";
import { Icon, type IconName } from "./Icons";
import { Badge, IconButton } from "./ui";
import { AICore } from "./AICore";

/* ------------------------------------------------------------------ brand */

function Brand({ collapsed }: { collapsed: boolean }) {
  return (
    <div className="brand">
      <div className="brand-mark" aria-hidden="true">
        D
      </div>
      <div className="brand-text">
        <div className="brand-name">Developer OS</div>
        {/* The subtitle states the real environment rather than a marketing line. */}
        <div className="brand-env">{collapsed ? "" : "Local control plane"}</div>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- sidebar */

function SidebarNav({
  current,
  onNavigate,
  counts,
}: {
  current: ViewId;
  onNavigate: (id: ViewId) => void;
  counts: { approvals: number; running: number };
}) {
  return (
    <nav className="sidebar-nav" aria-label="Main navigation">
      {NAV_GROUPS.map((group) => {
        const items = NAV_ITEMS.filter((item) => item.group === group);
        if (items.length === 0) return null;
        return (
          <div key={group} role="group" aria-label={GROUP_LABEL[group]}>
            <div className="nav-group-label" aria-hidden="true">
              {GROUP_LABEL[group]}
            </div>
            {items.map((item) => {
              const badge =
                item.id === "approvals" && counts.approvals > 0
                  ? counts.approvals
                  : item.id === "controller" && counts.running > 0
                    ? counts.running
                    : null;
              const Glyph = Icon[item.icon];
              return (
                <button
                  key={item.id}
                  type="button"
                  className="nav-link"
                  aria-current={current === item.id ? "page" : undefined}
                  onClick={() => onNavigate(item.id)}
                  title={item.label}
                >
                  <span className="nav-icon">
                    <Glyph size={17} />
                  </span>
                  <span className="nav-label">
                    {item.label}
                    {!item.implemented ? (
                      <span className="text-xs text-muted" style={{ marginLeft: 6 }}>
                        planned
                      </span>
                    ) : null}
                  </span>
                  {badge !== null ? (
                    <span
                      className="nav-count"
                      data-tone={item.id === "approvals" ? "warn" : undefined}
                      aria-label={`${badge} ${item.id === "approvals" ? "waiting for approval" : "running"}`}
                    >
                      {badge}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>
        );
      })}
    </nav>
  );
}

export function Sidebar({
  current,
  onNavigate,
  collapsed,
  onToggle,
  counts,
}: {
  current: ViewId;
  onNavigate: (id: ViewId) => void;
  collapsed: boolean;
  onToggle: () => void;
  counts: { approvals: number; running: number };
}) {
  return (
    <nav className="sidebar" aria-label="Primary">
      <div className="sidebar-head">
        <Brand collapsed={collapsed} />
        <IconButton
          size="sm"
          className="btn-ghost hide-sm"
          label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          icon={<Icon.sidebar size={15} />}
          onClick={onToggle}
          aria-expanded={!collapsed}
        />
      </div>
      <SidebarNav current={current} onNavigate={onNavigate} counts={counts} />

      {!collapsed ? (
        <div className="sidebar-core">
          <AICore compact />
        </div>
      ) : null}

      <div className="sidebar-foot">
        <ConnectionChip />
        <button
          type="button"
          className="nav-link"
          onClick={() => void endSession().then(() => window.location.reload())}
          title="Sign out"
        >
          <span className="nav-icon">
            <Icon.logout size={17} />
          </span>
          <span className="nav-label">Sign out</span>
        </button>
      </div>
    </nav>
  );
}

/* ------------------------------------------------------------ connection */

function ConnectionChip() {
  const { connection } = useAppData();
  const label =
    connection === "live"
      ? "Live"
      : connection === "connecting"
        ? "Connecting"
        : connection === "degraded"
          ? "Reconnecting"
          : "Offline";
  const state = connection === "live" ? "live" : connection === "down" ? "down" : "degraded";
  return (
    <span className="conn" data-state={state} role="status" aria-live="polite">
      <span className="pulse-dot" data-live={connection === "live" ? "true" : undefined} />
      {label}
    </span>
  );
}

/* ------------------------------------------------------------ system readout */

/**
 * A compact instrument panel in the top bar.
 *
 * Every value comes from the store. If a value is genuinely unknown (no status
 * yet) it renders an em dash rather than a plausible-looking placeholder.
 */
function SystemReadout() {
  const { status, executions, approvals, readiness, loaded } = useAppData();

  const running = executions.filter((execution) => isLive(execution.status)).length;
  const schema = status?.schema_version ?? readiness?.database.schema_version ?? null;

  return (
    <div className="sysbar hide-md" role="status" aria-label="System summary">
      <span className="sysbar-item">
        <span className="sysbar-key">schema</span>
        <span className="sysbar-value">{schema === null ? "—" : `v${schema}`}</span>
      </span>
      <span className="sysbar-sep" aria-hidden="true" />
      <span className="sysbar-item">
        <span className="sysbar-key">run</span>
        <span className="sysbar-value">{loaded ? running : "—"}</span>
      </span>
      <span className="sysbar-sep" aria-hidden="true" />
      <span className="sysbar-item">
        <span className="sysbar-key">queue</span>
        <span className="sysbar-value">{loaded ? approvals.length : "—"}</span>
      </span>
      <span className="sysbar-sep" aria-hidden="true" />
      <span className="sysbar-item">
        <span className="sysbar-key">capacity</span>
        <span className="sysbar-value">
          {status ? `${status.agent.running}/${status.agent.max_concurrency}` : "—"}
        </span>
      </span>
    </div>
  );
}

/* --------------------------------------------------------------- top bar */

export function TopBar({
  current,
  onOpenPalette,
  onToggleSidebar,
  mobileSidebarOpen,
}: {
  current: ViewId;
  onOpenPalette: () => void;
  onToggleSidebar: () => void;
  mobileSidebarOpen: boolean;
}) {
  const item = navItem(current);
  const { approvals, connection, status } = useAppData();
  const [menu, setMenu] = useState<"none" | "account" | "notifications">("none");
  const isMobile = useIsMobile();
  const menuRef = useRef<HTMLDivElement | null>(null);

  useOutsideClick(menuRef, () => setMenu("none"), menu !== "none");

  // Ticking clock: computing "15 minutes from now" during render would make the
  // component impure, and would also never update on its own.
  const now = useNow(30_000);

  const expiringSoon = useMemo(
    () =>
      approvals.filter((approval) => {
        if (!approval.expires_at) return false;
        const left = Date.parse(approval.expires_at) - now;
        return left > 0 && left < 15 * 60_000;
      }).length,
    [approvals, now],
  );

  return (
    <header className="topbar">
      {isMobile ? (
        <IconButton
          label={mobileSidebarOpen ? "Close menu" : "Open menu"}
          icon={<Icon.sidebar size={17} />}
          onClick={onToggleSidebar}
          aria-expanded={mobileSidebarOpen}
        />
      ) : null}

      <div className="topbar-titles">
        <div className="crumbs">
          <span>Developer OS</span>
          <Icon.chevronRight size={10} />
          <span>{GROUP_LABEL[item.group]}</span>
          <Icon.chevronRight size={10} />
          <span aria-current="page">{item.label}</span>
        </div>
        <div className="page-title" role="heading" aria-level={1}>
          {item.label}
        </div>
      </div>

      <div className="topbar-actions">
        <SystemReadout />

        <button type="button" className="palette-trigger" onClick={onOpenPalette} aria-label="Open command palette">
          <Icon.search size={14} />
          <span>Search or jump to…</span>
          <span className="spacer" />
          <kbd>Ctrl</kbd>
          <kbd>K</kbd>
        </button>

        <span className="conn hide-sm" data-state={connection === "live" ? "live" : connection === "down" ? "down" : "degraded"}>
          <span className="pulse-dot" data-live={connection === "live" ? "true" : undefined} />
          {connection === "live" ? "Live" : connection === "down" ? "Offline" : "Reconnecting"}
        </span>

        <div style={{ position: "relative" }}>
          <button
            type="button"
            className="icon-btn"
            aria-label={`Notifications${approvals.length > 0 ? `, ${approvals.length} pending` : ""}`}
            aria-expanded={menu === "notifications"}
            onClick={() => setMenu(menu === "notifications" ? "none" : "notifications")}
          >
            <Icon.bell size={17} />
            {approvals.length > 0 ? <span className="dot" /> : null}
          </button>
        </div>

        <div style={{ position: "relative" }}>
          <IconButton
            label="Account menu"
            icon={<Icon.user size={16} />}
            aria-expanded={menu === "account"}
            onClick={() => setMenu(menu === "account" ? "none" : "account")}
          />
        </div>
      </div>

      {menu !== "none" ? (
        <div className="menu" ref={menuRef}>
          {menu === "notifications" ? (
            <NotificationsMenu
              onClose={() => setMenu("none")}
              onOpenApprovals={() => {
                setMenu("none");
                window.location.hash = "#/approvals";
              }}
            />
          ) : (
            <AccountMenu
              onClose={() => setMenu("none")}
              opencodeAvailable={status?.opencode.available ?? false}
              expiringSoon={expiringSoon}
            />
          )}
        </div>
      ) : null}
    </header>
  );
}

function NotificationsMenu({
  onClose,
  onOpenApprovals,
}: {
  onClose: () => void;
  onOpenApprovals: () => void;
}) {
  const { approvals } = useAppData();
  return (
    <>
      <div className="menu-head">
        <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600 }}>Notifications</div>
        <div className="text-xs text-muted">
          {approvals.length === 0 ? "Nothing needs you right now" : `${approvals.length} pending approval(s)`}
        </div>
      </div>
      {approvals.length === 0 ? (
        <div style={{ padding: "16px", fontSize: "var(--fs-xs)", color: "var(--muted)" }}>
          Approvals and execution failures appear here.
        </div>
      ) : (
        approvals.slice(0, 4).map((approval) => (
          <button key={approval.id} type="button" className="menu-item" onClick={onOpenApprovals}>
            <Icon.shield size={14} />
            <span style={{ flex: 1, minWidth: 0 }}>
              <span style={{ display: "block" }} className="truncate">
                {approval.operation ?? approval.action}
              </span>
              <span className="text-xs text-muted">
                {approval.risk_level} · {until(approval.expires_at)}
              </span>
            </span>
          </button>
        ))
      )}
      <div style={{ borderTop: "1px solid var(--border)" }}>
        <button type="button" className="menu-item" onClick={onOpenApprovals}>
          <Icon.chevronRight size={14} />
          Open Approval Centre
        </button>
        <button type="button" className="menu-item" onClick={onClose}>
          <Icon.close size={14} />
          Close
        </button>
      </div>
    </>
  );
}

function AccountMenu({
  onClose,
  opencodeAvailable,
  expiringSoon,
}: {
  onClose: () => void;
  opencodeAvailable: boolean;
  expiringSoon: number;
}) {
  const { status, connection, refresh, busy } = useAppData();

  const signOut = async () => {
    await endSession();
    window.location.reload();
  };

  return (
    <>
      <div className="menu-head">
        <div style={{ fontSize: "var(--fs-sm)", fontWeight: 600 }}>Owner session</div>
        <div className="text-xs text-muted">
          {connection === "live" ? "Connected" : "Connection degraded"}
          {status ? ` · schema v${status.schema_version}` : ""}
        </div>
      </div>
      <button
        type="button"
        className="menu-item"
        onClick={() => {
          onClose();
          window.location.hash = "#/settings";
        }}
      >
        <Icon.settings size={14} />
        Settings
      </button>
      <button type="button" className="menu-item" onClick={() => void refresh()} disabled={busy}>
        <Icon.refresh size={14} />
        Refresh now
      </button>
      <div style={{ padding: "0 16px 10px", display: "flex", gap: 6, flexWrap: "wrap" }}>
        <Badge value={opencodeAvailable ? "OPENCODE UP" : "OPENCODE DOWN"} tone={opencodeAvailable ? "ok" : "danger"} />
        {expiringSoon > 0 ? <Badge value={`${expiringSoon} EXPIRING`} tone="warn" /> : null}
      </div>
      <div style={{ borderTop: "1px solid var(--border)" }}>
        <button type="button" className="menu-item" data-danger="true" onClick={() => void signOut()}>
          <Icon.logout size={14} />
          Sign out
        </button>
      </div>
    </>
  );
}

/* ------------------------------------------------------------ tab bar */

export function TabBar({ current, onNavigate }: { current: ViewId; onNavigate: (id: ViewId) => void }) {
  const { approvals, executions } = useAppData();
  const running = executions.filter((item) => item.status === "RUNNING").length;
  const tabs = NAV_ITEMS.filter((item) => item.inTabBar);

  return (
    <nav className="tabbar" aria-label="Primary (compact)">
      {tabs.map((item) => {
        const Glyph = Icon[item.icon];
        const badge =
          item.id === "approvals" ? approvals.length : item.id === "controller" ? running : 0;
        return (
          <button
            key={item.id}
            type="button"
            className="tab"
            aria-current={current === item.id ? "page" : undefined}
            onClick={() => onNavigate(item.id)}
          >
            <Glyph size={19} />
            {badge > 0 ? <span className="dot" aria-label={`${badge} pending`} /> : null}
            <span>{item.id === "controller" ? "Control" : item.label.split(" ")[0]}</span>
          </button>
        );
      })}
    </nav>
  );
}

/* --------------------------------------------------------- command palette */

type Command = {
  id: string;
  label: string;
  group: string;
  icon: IconName;
  hint?: string;
  run: () => void;
  keywords?: string;
};

export function CommandPalette({
  open,
  onClose,
  onNavigate,
  onToggleTheme,
  onToggleMotion,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (id: ViewId) => void;
  onToggleTheme: () => void;
  onToggleMotion: () => void;
}) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [searchResults, setSearchResults] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState(false);
  const searchGeneration = useRef(0);
  const dialogRef = useDialog(open, onClose);
  const listRef = useRef<HTMLDivElement | null>(null);

  const commands = useMemo<Command[]>(() => {
    const navCommands: Command[] = NAV_ITEMS.map((item) => ({
      id: `nav:${item.id}`,
      label: item.label,
      group: "Go to",
      icon: item.icon,
      hint: item.group,
      keywords: item.description,
      run: () => {
        onNavigate(item.id);
        onClose();
      },
    }));
    return [
      ...navCommands,
      {
        id: "appearance:theme",
        label: "Toggle colour theme",
        group: "Appearance",
        icon: "moon",
        run: () => {
          onToggleTheme();
          onClose();
        },
      },
      {
        id: "appearance:motion",
        label: "Toggle motion",
        group: "Appearance",
        icon: "zap",
        run: () => {
          onToggleMotion();
          onClose();
        },
      },
      {
        id: "session:signout",
        label: "Sign out",
        group: "Session",
        icon: "logout",
        run: () => {
          void endSession().then(() => window.location.reload());
        },
      },
    ];
  }, [onNavigate, onClose, onToggleTheme, onToggleMotion]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return commands;
    return commands.filter((command) =>
      `${command.label} ${command.group} ${command.keywords ?? ""}`.toLowerCase().includes(needle),
    );
  }, [commands, query]);

  useEffect(() => {
    const term = query.trim();
    const generation = ++searchGeneration.current;
    if (!open || term.length < 2) {
      setSearchResults([]);
      setSearching(false);
      setSearchError(false);
      return;
    }
    setSearchResults([]);
    setSearching(true);
    setSearchError(false);
    const timeout = window.setTimeout(() => {
      void api.search(term).then((result) => {
        if (searchGeneration.current === generation) setSearchResults(result.items);
      }).catch(() => {
        if (searchGeneration.current === generation) {
          setSearchResults([]);
          setSearchError(true);
        }
      }).finally(() => {
        if (searchGeneration.current === generation) setSearching(false);
      });
    }, 220);
    return () => {
      window.clearTimeout(timeout);
      if (searchGeneration.current === generation) searchGeneration.current += 1;
    };
  }, [query, open]);

  const searchCommands = useMemo<Command[]>(() => searchResults.map((result) => ({
    id: `result:${result.kind}:${result.id}`,
    label: result.title,
    group: "Search results",
    icon: result.kind === "project" ? "folder" : result.kind === "task" ? "tasks" : result.kind === "execution" ? "terminal" : result.kind === "learning" || result.kind === "document" ? "book" : "models",
    hint: `${result.kind} · ${result.detail}`,
    run: () => {
      const destination: ViewId = result.kind === "project" ? "projects" : result.kind === "task" ? "tasks" : result.kind === "learning" ? "learning" : result.kind === "execution" ? "controller" : result.kind === "opportunity" ? "opportunities" : "planning";
      onNavigate(destination);
      onClose();
    },
  })), [searchResults, onNavigate, onClose]);
  const displayed = query.trim().length >= 2 ? [...filtered, ...searchCommands] : filtered;

  useEffect(() => {
    setActive(0);
  }, [query, open]);

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const run = useCallback(
    (command: Command | undefined) => {
      if (!command) return;
      command.run();
    },
    [],
  );

  if (!open) return null;

  const grouped = displayed.reduce<Record<string, Command[]>>((accumulator, command) => {
    (accumulator[command.group] ??= []).push(command);
    return accumulator;
  }, {});

  let index = -1;

  return (
    <>
      <div className="scrim" onClick={onClose} aria-hidden="true" />
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        ref={dialogRef}
        style={{ top: "12vh" }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setActive((previous) => (previous + 1) % Math.max(displayed.length, 1));
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setActive((previous) => (previous - 1 + displayed.length) % Math.max(displayed.length, 1));
          } else if (event.key === "Enter") {
            event.preventDefault();
            run(displayed[active]);
          }
        }}
      >
        <div className="palette-input-wrap">
          <Icon.search size={16} />
          <input
            className="palette-input"
            placeholder="Jump to a screen or run a command…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            aria-label="Search commands"
            aria-controls="palette-results"
            aria-activedescendant={displayed[active] ? `palette-${displayed[active].id}` : undefined}
          />
          <kbd>Esc</kbd>
        </div>

        <div className="palette-list" id="palette-results" role="listbox" ref={listRef}>
          {displayed.length === 0 ? (
            <div className="palette-empty">{searching ? "Searching your workspace…" : searchError ? "Workspace search is unavailable. Check the backend connection." : `No results for “${query}”.`}</div>
          ) : (
            Object.entries(grouped).map(([group, items]) => (
              <div key={group}>
                <div className="palette-group">{group}</div>
                {items.map((command) => {
                  index += 1;
                  const selected = index === active;
                  const Glyph = Icon[command.icon];
                  return (
                    <button
                      key={command.id}
                      id={`palette-${command.id}`}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className="palette-item"
                      onMouseEnter={() => setActive(displayed.indexOf(command))}
                      onClick={() => run(command)}
                    >
                      <span className="nav-icon">
                        <Glyph size={15} />
                      </span>
                      {command.label}
                      {command.hint ? <span className="palette-item-hint">{command.hint}</span> : null}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="palette-foot">
          <span>
            <kbd>↑</kbd>
            <kbd>↓</kbd> navigate
          </span>
          <span>
            <kbd>Enter</kbd> select
          </span>
          <span className="spacer" />
          <span>{displayed.length} result(s){searching ? " · searching" : ""}</span>
        </div>
      </div>
    </>
  );
}

/* --------------------------------------------------------------- hook-up */
