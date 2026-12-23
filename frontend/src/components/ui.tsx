/** Shared UI primitives. Small, unopinionated, and used by every screen. */

import { useEffect, useState, type ReactNode } from "react";
import { useDialog, useNumberTicker, useReducedMotion } from "../lib/hooks";
import { useTilt, useMagnetic } from "../lib/motion";
import { toneFor, type Tone } from "../lib/status";
import { Icon } from "./Icons";

/* --------------------------------------------------------------- badge */

export function Badge({
  value,
  tone,
  live = false,
}: {
  value: string;
  tone?: Tone;
  live?: boolean;
}) {
  const resolved = tone ?? toneFor(value);
  return (
    <span className="badge" data-tone={resolved}>
      <span className="sr-only">status: </span>
      {live ? <span className="pulse-dot" data-live="true" /> : null}
      {value.replace(/_/g, " ")}
    </span>
  );
}

/** A badge for text that is not a status, e.g. a tag or model name. */
export function Chip({ children, tone }: { children: ReactNode; tone?: Tone }) {
  return (
    <span className="badge badge-plain" data-tone={tone ?? "idle"}>
      {children}
    </span>
  );
}

/* --------------------------------------------------------------- button */

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "ghost" | "quiet" | "ok" | "danger";
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  icon?: ReactNode;
  block?: boolean;
};

export function Button({
  variant = "default",
  size = "md",
  loading = false,
  icon,
  block = false,
  children,
  className = "",
  disabled,
  type = "button",
  ...rest
}: ButtonProps) {
  const classes = [
    "btn",
    variant !== "default" ? `btn-${variant}` : "",
    size !== "md" ? `btn-${size}` : "",
    block ? "btn-block" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  // Magnetic pull, primary only. A 3px drift toward the pointer reads as a
  // deliberate flourish; applying it to every button would feel unstable.
  const magnetic = useMagnetic(3);
  const isPrimary = variant === "primary";

  return (
    <button
      type={type}
      className={classes}
      disabled={disabled || loading}
      data-loading={loading ? "true" : undefined}
      ref={isPrimary ? magnetic.ref : undefined}
      onPointerMove={isPrimary ? magnetic.onPointerMove : undefined}
      onPointerLeave={isPrimary ? magnetic.onPointerLeave : undefined}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}

export function IconButton({
  label,
  icon,
  size = "md",
  className = "",
  ...rest
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  label: string;
  icon: ReactNode;
  size?: "sm" | "md";
}) {
  return (
    <button
      type="button"
      className={`btn btn-icon ${size === "sm" ? "btn-sm" : ""} ${className}`}
      aria-label={label}
      title={label}
      {...rest}
    >
      {icon}
    </button>
  );
}

/* ---------------------------------------------------------------- card */

export function Card({
  children,
  className = "",
  hover = false,
  active,
  as: Tag = "section",
  style,
}: {
  children: ReactNode;
  className?: string;
  hover?: boolean;
  active?: boolean;
  as?: "section" | "div" | "article" | "li";
  style?: React.CSSProperties;
}) {
  return (
    <Tag
      className={`card ${hover ? "card-hover" : ""} ${className}`}
      data-active={active ? "true" : undefined}
      style={style}
    >
      {children}
    </Tag>
  );
}

export function CardHead({
  title,
  subtitle,
  icon,
  actions,
  tight = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  tight?: boolean;
}) {
  return (
    <div className={`card-head ${tight ? "card-head-tight" : ""}`}>
      <div>
        <div className="card-title">
          {icon}
          {title}
        </div>
        {subtitle ? <div className="card-subtitle">{subtitle}</div> : null}
      </div>
      {actions ? <div className="row">{actions}</div> : null}
    </div>
  );
}

export function CardBody({
  children,
  tight = false,
}: {
  children: ReactNode;
  tight?: boolean;
}) {
  return <div className={`card-body ${tight ? "card-body-tight" : ""}`}>{children}</div>;
}

/* ------------------------------------------------------------- page band */

/**
 * The context strip at the top of every screen.
 *
 * It carries a one-line statement of what the screen is and, optionally, live
 * status chips and actions. Deliberately NOT an <h1>: the single page heading
 * lives in the top bar (`.page-title`), so each route has exactly one heading
 * and the document outline stays flat and predictable for screen readers.
 */
export function PageBand({
  summary,
  meta,
  actions,
  tone,
}: {
  summary: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  /** Tints the leading rule. Use only for genuine state, never decoration. */
  tone?: Tone;
}) {
  return (
    <div className="page-band" data-tone={tone}>
      <span className="page-band-rail" aria-hidden="true" />
      <div className="page-band-text">
        <p className="page-band-summary">{summary}</p>
        {meta ? <div className="page-band-meta">{meta}</div> : null}
      </div>
      {actions ? <div className="page-band-actions">{actions}</div> : null}
    </div>
  );
}

/* -------------------------------------------------------------- metrics */

/** A metric that counts to its value when the value changes. */
export function Metric({
  label,
  value,
  suffix,
  hint,
  icon,
  tone,
  loading = false,
  animate = true,
}: {
  label: string;
  value: number;
  suffix?: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  tone?: Tone;
  loading?: boolean;
  animate?: boolean;
}) {
  const reduce = useReducedMotion();
  const displayed = useNumberTicker(value, { enabled: animate && !reduce });
  const rounded = Math.round(displayed);

  // Pointer-relative depth. Attached to the card root rather than a wrapper so
  // it costs no extra element, and it is a no-op under reduced motion.
  const tilt = useTilt(3);

  return (
    <div
      className="card metric tilt"
      data-tone={tone}
      ref={tilt.ref}
      onPointerMove={tilt.onPointerMove}
      onPointerLeave={tilt.onPointerLeave}
    >
      <div className="metric-label">
        {icon}
        {label}
      </div>
      <div className="metric-value" aria-label={`${label}: ${value}`}>
        {loading ? <span className="skeleton" style={{ width: 46, height: 26 }} /> : rounded}
        {suffix ? <small>{suffix}</small> : null}
      </div>
      {hint ? <div className="metric-foot">{hint}</div> : null}
    </div>
  );
}

/* ---------------------------------------------------------- empty state */

export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon?: ReactNode;
  title: string;
  body?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      {icon ? <div className="empty-icon">{icon}</div> : null}
      <div className="empty-title">{title}</div>
      {body ? <div className="empty-body">{body}</div> : null}
      {action ? <div style={{ marginTop: 6 }}>{action}</div> : null}
    </div>
  );
}

/* -------------------------------------------------------------- banner */

export function Banner({
  tone = "info",
  title,
  children,
  action,
}: {
  tone?: "ok" | "warn" | "danger" | "info";
  title?: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="banner" data-tone={tone} role={tone === "danger" ? "alert" : "status"}>
      {tone === "danger" ? <Icon.alert size={15} /> : tone === "warn" ? <Icon.alert size={15} /> : <Icon.info size={15} />}
      <div className="banner-text">
        {title ? <div className="banner-title">{title}</div> : null}
        {children}
      </div>
      {action}
    </div>
  );
}

/* -------------------------------------------------------------- skeleton */

export function SkeletonRows({ rows = 3 }: { rows?: number }) {
  return (
    <div style={{ padding: 16 }}>
      {Array.from({ length: rows }).map((_, index) => (
        <div key={index} className="skeleton skeleton-line" style={{ width: `${92 - index * 11}%` }} />
      ))}
    </div>
  );
}

/* --------------------------------------------------------------- dialog */

export function Dialog({
  open,
  onClose,
  title,
  children,
  footer,
  wide = false,
  dialogRef,
}: {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  dialogRef?: React.RefObject<HTMLDivElement | null>;
}) {
  // Every dialog gets modal behaviour by default: Escape to close, a focus trap,
  // and a scroll lock on the page behind it. `useDialog` returns its own ref; an
  // explicit `dialogRef` still wins so the command palette keeps its behaviour.
  const internalRef = useDialog(open, onClose);
  const ref = dialogRef ?? internalRef;

  if (!open) return null;
  return (
    <>
      <div className="scrim" onClick={onClose} aria-hidden="true" />
      <div
        className={`dialog ${wide ? "dialog-lg" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : undefined}
        ref={ref}
      >
        <div className="dialog-head">
          <div className="dialog-title">{title}</div>
          <IconButton label="Close dialog" icon={<Icon.close size={15} />} onClick={onClose} />
        </div>
        <div className="dialog-body">{children}</div>
        {footer ? <div className="dialog-foot">{footer}</div> : null}
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ field */

export function Field({
  label,
  hint,
  error,
  htmlFor,
  children,
}: {
  label: string;
  hint?: ReactNode;
  error?: string | null;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <div className="field">
      <label className="field-label" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {error ? (
        <div className="field-error" role="alert">
          {error}
        </div>
      ) : hint ? (
        <div className="field-hint">{hint}</div>
      ) : null}
    </div>
  );
}

/* ---------------------------------------------------------------- switch */

export function Switch({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className="switch"
      onClick={() => onChange(!checked)}
    />
  );
}

/* ------------------------------------------------------------------ copy */

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);

  return (
    <IconButton
      size="sm"
      label={copied ? "Copied" : label}
      icon={copied ? <Icon.check size={13} /> : <Icon.copy size={13} />}
      onClick={() => {
        if (navigator.clipboard?.writeText) {
          void navigator.clipboard.writeText(text).then(
            () => setCopied(true),
            () => setCopied(false),
          );
        }
      }}
    />
  );
}

/* ------------------------------------------------------------- segmented */

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
}: {
  options: { value: T; label: string; count?: number }[];
  value: T;
  onChange: (next: T) => void;
  label: string;
}) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
          {option.count !== undefined ? ` ${option.count}` : ""}
        </button>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- toasts */

export function ToastStack({
  toasts,
  onDismiss,
}: {
  toasts: { id: number; tone: "ok" | "warn" | "danger" | "info"; title: string; body?: string }[];
  onDismiss: (id: number) => void;
}) {
  if (toasts.length === 0) return null;
  return (
    <div className="toast-stack" aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => (
        <div key={toast.id} className="toast" data-tone={toast.tone} role="status">
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontWeight: 600, color: "var(--text)" }}>{toast.title}</div>
            {toast.body ? (
              <div style={{ marginTop: 2, fontSize: "var(--fs-xs)", wordBreak: "break-word" }}>
                {toast.body}
              </div>
            ) : null}
          </div>
          <button
            type="button"
            className="toast-close"
            aria-label="Dismiss notification"
            onClick={() => onDismiss(toast.id)}
          >
            <Icon.close size={13} />
          </button>
        </div>
      ))}
    </div>
  );
}
