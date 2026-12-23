/** Small pure formatters shared by every screen. No side effects. */

export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return String(iso);
  return fromMs(Date.now() - then);
}

export function agoEpoch(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "never";
  // OpenCode reports Unix seconds; a millisecond value would be absurdly large.
  const ms = seconds > 1e12 ? seconds : seconds * 1000;
  return fromMs(Date.now() - ms);
}

/** Format a duration in milliseconds as a compact relative phrase in the past. */export function fromMs(delta: number): string {
  const seconds = Math.max(0, Math.floor(delta / 1000));
  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)}h ago`;
  if (seconds < 2_592_000) return `${Math.floor(seconds / 86_400)}d ago`;
  return `${Math.floor(seconds / 2_592_000)}mo ago`;
}

/**
 * Time until an ISO timestamp, or "expired". Approvals expire, so the direction
 * matters more than the precision.
 */
export function until(iso: string | null | undefined): string {
  if (!iso) return "no expiry";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return String(iso);
  const delta = then - Date.now();
  if (delta <= 0) return "expired";
  const minutes = Math.floor(delta / 60_000);
  if (minutes < 1) return `${Math.max(1, Math.floor(delta / 1000))}s left`;
  if (minutes < 60) return `${minutes}m left`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m left`;
  return `${Math.floor(hours / 24)}d left`;
}

export function bytes(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "–";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function clock(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function dayStamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/** `tsk_01J…` → `01J…` so a column can stay narrow without losing identity. */
export function shortId(id: string | null | undefined, keep = 8): string {
  if (!id) return "—";
  const base = id.includes("_") ? id.slice(id.indexOf("_") + 1) : id;
  return base.length <= keep ? base : base.slice(0, keep);
}

/** Title-case `WAITING_FOR_APPROVAL` into `Waiting for approval`. */
export function humanise(value: string | null | undefined): string {
  if (!value) return "—";
  const text = value.replace(/[_-]+/g, " ").trim().toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function plural(count: number, singular: string, pluralForm?: string): string {
  return count === 1 ? singular : (pluralForm ?? `${singular}s`);
}

export function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length <= max ? clean : `${clean.slice(0, max - 1)}…`;
}

/** Event channels come from the backend; this only affects presentation. */
export function channelLabel(channel: string): string {
  return humanise(channel);
}
