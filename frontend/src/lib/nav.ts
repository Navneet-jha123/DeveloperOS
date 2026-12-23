/**
 * Navigation model.
 *
 * One list drives the sidebar, the mobile tab bar and the command palette, so a
 * screen cannot appear in one place and be missing from another.
 *
 * `implemented: false` marks a screen that has no backend behind it. It is
 * labelled "Planned", is not reachable from the mobile tabs, and renders a
 * roadmap page rather than an empty imitation of a feature.
 */

import type { IconName } from "../components/Icons";

export type ViewId =
  | "overview"
  | "controller"
  | "planning"
  | "calendar"
  | "projects"
  | "tasks"
  | "agents"
  | "models"
  | "quality"
  | "releases"
  | "opportunities"
  | "creator"
  | "approvals"
  | "activity"
  | "backups"
  | "learning"
  | "settings";

export type NavItem = {
  id: ViewId;
  label: string;
  icon: IconName;
  group: "Work" | "Control" | "System";
  /** Short line shown inside the command palette. */
  description: string;
  implemented: boolean;
  /** Show in the phone tab bar. Only the four most-used screens fit. */
  inTabBar: boolean;
};

export const NAV_ITEMS: NavItem[] = [
  {
    id: "overview",
    label: "Overview",
    icon: "overview",
    group: "Work",
    description: "Laptop status, live metrics and recent activity",
    implemented: true,
    inTabBar: true,
  },
  {
    id: "controller",
    label: "OpenCode Controller",
    icon: "terminal",
    group: "Work",
    description: "Send prompts, watch runs, cancel a session",
    implemented: true,
    inTabBar: true,
  },
  {
    id: "planning",
    label: "Planning & Memory",
    icon: "folder",
    group: "Work",
    description: "Project plans and isolated memory",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "calendar",
    label: "Calendar",
    icon: "activity",
    group: "Work",
    description: "Plan local events and review today’s schedule",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "projects",
    label: "Projects",
    icon: "folder",
    group: "Work",
    description: "Projects registered in Developer OS",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "opportunities",
    label: "Opportunities",
    icon: "activity",
    group: "Work",
    description: "Track sourced opportunities, deadlines and preparation plans",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "creator",
    label: "Creator Workspace",
    icon: "book",
    group: "Work",
    description: "Account references, drafts, schedules and publish reviews",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "tasks",
    label: "Tasks",
    icon: "tasks",
    group: "Work",
    description: "Task queue, lifecycle and history",
    implemented: true,
    inTabBar: true,
  },
  {
    id: "agents",
    label: "AI Agents",
    icon: "agents",
    group: "Control",
    description: "Agent capacity and OpenCode sessions",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "models",
    label: "Models & Providers",
    icon: "models",
    group: "Control",
    description: "Providers and models seen in live sessions",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "quality",
    label: "Quality Centre",
    icon: "activity",
    group: "Control",
    description: "Run local tests, lint and build checks",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "releases",
    label: "Build & Releases",
    icon: "database",
    group: "Control",
    description: "Package local builds and inspect retained artifacts",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "approvals",
    label: "Approvals",
    icon: "shield",
    group: "Control",
    description: "Operations waiting for your decision",
    implemented: true,
    inTabBar: true,
  },
  {
    id: "activity",
    label: "Activity",
    icon: "activity",
    group: "Control",
    description: "Full event stream with live updates",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "backups",
    label: "Backups",
    icon: "database",
    group: "System",
    description: "Create, verify and restore database snapshots",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "learning",
    label: "Learning",
    icon: "book",
    group: "System",
    description: "Skills, learning plans and progress steps",
    implemented: true,
    inTabBar: false,
  },
  {
    id: "settings",
    label: "Settings",
    icon: "settings",
    group: "System",
    description: "Devices, connection, appearance",
    implemented: true,
    inTabBar: false,
  },
];

export const NAV_GROUPS: NavItem["group"][] = ["Work", "Control", "System"];

export function navItem(id: ViewId): NavItem {
  const item = NAV_ITEMS.find((candidate) => candidate.id === id);
  if (!item) throw new Error(`Unknown view: ${id}`);
  return item;
}

export const GROUP_LABEL: Record<NavItem["group"], string> = {
  Work: "Work",
  Control: "Control",
  System: "System",
};

/** Stable hash-based route so a reload lands on the same screen without a router. */
export function readViewFromHash(): ViewId {
  const raw = window.location.hash.replace(/^#\/?/, "").split("?")[0];
  const match = NAV_ITEMS.find((item) => item.id === raw);
  return match ? match.id : "overview";
}

export function writeViewToHash(id: ViewId): void {
  const next = `#/${id}`;
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next);
  }
}
