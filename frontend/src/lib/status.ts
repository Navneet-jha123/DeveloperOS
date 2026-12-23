/** Maps backend status strings to a visual tone. One place, so a new status
 *  cannot silently render grey. Every tone is paired with text elsewhere; this
 *  function never decides meaning on its own. */

export type Tone = "ok" | "warn" | "danger" | "info" | "accent" | "idle";

const TONE_BY_STATUS: Record<string, Tone> = {
  // execution
  RUNNING: "info",
  DISPATCHED: "info",
  PENDING: "warn",
  COMPLETED: "ok",
  FAILED: "danger",
  CANCELLED: "idle",
  INTERRUPTED: "warn",
  // task
  CREATED: "idle",
  QUEUED: "info",
  PLANNING: "info",
  WAITING_FOR_APPROVAL: "warn",
  WAITING_FOR_DEVICE: "warn",
  WAITING_FOR_NETWORK: "warn",
  VERIFYING: "info",
  // approval
  APPROVED: "ok",
  REJECTED: "danger",
  EXPIRED: "idle",
  // risk
  LOW: "ok",
  MEDIUM: "warn",
  HIGH: "danger",
  CRITICAL: "danger",
  // project / device / backup
  ACTIVE: "ok",
  ARCHIVED: "idle",
  REVOKED: "danger",
  VERIFIED: "ok",
  // priority
};

export function toneFor(status: string | null | undefined): Tone {
  if (!status) return "idle";
  return TONE_BY_STATUS[status.toUpperCase()] ?? "idle";
}

/** A status that means work is still in flight. Drives the pulse dot. */
export function isLive(status: string | null | undefined): boolean {
  if (!status) return false;
  const value = status.toUpperCase();
  return value === "RUNNING" || value === "DISPATCHED" || value === "PLANNING";
}

export function isTerminal(status: string | null | undefined): boolean {
  if (!status) return false;
  const value = status.toUpperCase();
  return ["COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(value);
}

export function isExpired(expiresAt: string | null | undefined): boolean {
  if (!expiresAt) return false;
  const ms = Date.parse(expiresAt);
  return !Number.isNaN(ms) && ms <= Date.now();
}

/** Priority ordering used for sorting task lists client-side. */
export function priorityRank(priority: string): number {
  switch (priority.toUpperCase()) {
    case "CRITICAL":
      return 0;
    case "HIGH":
      return 1;
    case "MEDIUM":
      return 2;
    case "LOW":
      return 3;
    default:
      return 4;
  }
}

/** The label shown for an event channel, which the backend sends lowercase. */
export function channelTone(channel: string): Tone {
  switch (channel.toLowerCase()) {
    case "execution":
      return "accent";
    case "approval":
      return "warn";
    case "backup":
      return "ok";
    case "auth":
    case "device":
      return "info";
    case "task":
      return "info";
    default:
      return "idle";
  }
}
