/** Reusable hooks. No component logic lives here, only browser state. */

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

/* ------------------------------------------------------------------ storage */

/** localStorage that survives a corrupt value or a private-mode failure. */
export function readStored<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeStored(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // A full or unavailable quota must not break the app.
  }
}

/**
 * State mirrored to localStorage. The write happens in the setter, not an
 * effect, so there is no extra render pass and no write on first mount.
 */
export function usePersistentState<T>(
  key: string,
  fallback: T,
): [T, (next: T | ((previous: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => readStored(key, fallback));

  const update = useCallback(
    (next: T | ((previous: T) => T)) => {
      setValue((previous) => {
        const resolved =
          typeof next === "function" ? (next as (previous: T) => T)(previous) : next;
        writeStored(key, resolved);
        return resolved;
      });
    },
    [key],
  );

  return [value, update];
}

/* ------------------------------------------------------------------ media */

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => {
    if (typeof window === "undefined" || !window.matchMedia) return false;
    return window.matchMedia(query).matches;
  });

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const list = window.matchMedia(query);
    const onChange = (event: MediaQueryListEvent) => setMatches(event.matches);
    setMatches(list.matches);
    list.addEventListener("change", onChange);
    return () => list.removeEventListener("change", onChange);
  }, [query]);

  return matches;
}

export function useReducedMotion(): boolean {
  return useMediaQuery("(prefers-reduced-motion: reduce)");
}

/* ------------------------------------------------------------------ ticker */

/**
 * Counts a displayed number toward its target.
 *
 * Only animates when the target *changes*, never on first paint, so a page load
 * does not fire a dozen simultaneous animations. Reduced motion jumps straight
 * to the value. The frame loop stops as soon as it arrives.
 */
export function useNumberTicker(
  target: number,
  { duration = 320, enabled = true }: { duration?: number; enabled?: boolean } = {},
): number {
  const [display, setDisplay] = useState(target);
  const fromRef = useRef(target);
  const startedRef = useRef(false);
  const frameRef = useRef<number | null>(null);

  useLayoutEffect(() => {
    if (!enabled) {
      setDisplay(target);
      fromRef.current = target;
      return;
    }
    if (!startedRef.current) {
      startedRef.current = true;
      fromRef.current = target;
      setDisplay(target);
      return;
    }
    const from = fromRef.current;
    if (from === target) return;
    const start = performance.now();

    const step = (now: number) => {
      const progress = Math.min(1, (now - start) / duration);
      // easeOutCubic: quick start, soft landing
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(from + (target - from) * eased);
      if (progress < 1) {
        frameRef.current = requestAnimationFrame(step);
      } else {
        fromRef.current = target;
        frameRef.current = null;
      }
    };

    frameRef.current = requestAnimationFrame(step);
    return () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    };
  }, [target, duration, enabled]);

  return enabled ? display : target;
}

/* ------------------------------------------------------------- live clock */

/** A ticking clock for relative timestamps. One interval for the whole app. */
export function useNow(intervalMs = 15_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/* -------------------------------------------------------------- shortcuts */

/**
 * Global key binding.
 *
 * Ignores keystrokes typed into a field unless the caller opts in, so a global
 * "r" cannot refresh the page while the user is writing a prompt.
 */
export function useHotkey(
  combo: { key: string; meta?: boolean; shift?: boolean; alt?: boolean },
  handler: (event: KeyboardEvent) => void,
  { allowInInput = false }: { allowInInput?: boolean } = {},
): void {
  const handlerRef = useRef(handler);

  // Assigned in a layout effect rather than during render: the listener only
  // fires after commit, and this keeps the ref write out of the render phase.
  useLayoutEffect(() => {
    handlerRef.current = handler;
  });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT" ||
        target?.isContentEditable;
      if (typing && !allowInInput) return;

      const hasMeta = event.metaKey || event.ctrlKey;
      // An unspecified modifier means "must be absent", so a plain "k" hotkey
      // never fires on Ctrl+K.
      if (combo.meta ? !hasMeta : hasMeta) return;
      if (combo.shift !== undefined && event.shiftKey !== combo.shift) return;
      if (combo.alt !== undefined && event.altKey !== combo.alt) return;
      if (event.key.toLowerCase() !== combo.key.toLowerCase()) return;

      event.preventDefault();
      handlerRef.current(event);
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [combo.key, combo.meta, combo.shift, combo.alt, allowInInput]);
}

/* ------------------------------------------------------------------ dialog */

/**
 * Modal behaviour: focus the first control, trap Tab, close on Escape, restore
 * focus to whatever was focused before opening.
 */
export function useDialog(open: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement | null>(null);
  const previousFocus = useRef<Element | null>(null);

  // Callers pass an inline arrow, so `onClose` changes identity on every render
  // of the owning screen. Keeping it in a ref means the effect below depends on
  // `open` alone — otherwise typing in a dialog field would re-run it, steal
  // focus back to the first control, and make the textarea unusable.
  const onCloseRef = useRef(onClose);
  useLayoutEffect(() => {
    onCloseRef.current = onClose;
  });

  useEffect(() => {
    if (!open) return;
    previousFocus.current = document.activeElement;
    const node = ref.current;
    // Prefer an editable field, not whatever happens to be first in the DOM —
    // the head's close button precedes the body, and focusing it means a stray
    // Enter dismisses the dialog instead of submitting it.
    const field = node?.querySelector<HTMLElement>(
      'input:not(:disabled), textarea:not(:disabled), select:not(:disabled)',
    );
    (field ?? node)?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !node) return;

      const items = Array.from(
        node.querySelectorAll<HTMLElement>(
          'input:not(:disabled), button:not(:disabled), [href], select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.offsetParent !== null);
      if (items.length === 0) return;

      const first = items[0];
      const last = items[items.length - 1];
      if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown);
    // Lock the page behind the dialog without shifting the layout.
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = overflow;
      (previousFocus.current as HTMLElement | null)?.focus?.();
    };
  }, [open]);

  return ref;
}

/* -------------------------------------------------------- outside dismiss */

/** Calls `handler` on a pointer-down outside the referenced element. */
export function useOutsideClick(
  ref: React.RefObject<HTMLElement | null>,
  handler: () => void,
  active = true,
): void {
  const handlerRef = useRef(handler);

  useLayoutEffect(() => {
    handlerRef.current = handler;
  });

  useEffect(() => {
    if (!active) return;
    const onPointerDown = (event: PointerEvent) => {
      const node = ref.current;
      if (!node) return;
      if (event.target instanceof Node && node.contains(event.target)) return;
      handlerRef.current();
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [ref, active]);
}

/* ---------------------------------------------------------- media + ui */

/** True when the viewport is phone-sized. Used to swap the sidebar for tabs. */
export function useIsMobile(): boolean {
  return useMediaQuery("(max-width: 860px)");
}

/** Copy to the clipboard, with a transient "copied" flag for the button. */
export function useCopy(timeout = 1600): [boolean, (text: string) => void] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const copy = useCallback(
    (text: string) => {
      const done = () => {
        setCopied(true);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), timeout);
      };
      if (navigator.clipboard?.writeText) {
        void navigator.clipboard.writeText(text).then(done, () => setCopied(false));
      } else {
        done();
      }
    },
    [timeout],
  );

  return [copied, copy];
}

/* ------------------------------------------------------------ toast queue */

export type Toast = {
  id: number;
  tone: "ok" | "warn" | "danger" | "info";
  title: string;
  body?: string;
};

let toastSeq = 0;

export function useToasts(): {
  toasts: Toast[];
  push: (toast: Omit<Toast, "id">) => void;
  dismiss: (id: number) => void;
} {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    setToasts((previous) => previous.filter((toast) => toast.id !== id));
    const timer = timers.current.get(id);
    if (timer) {
      clearTimeout(timer);
      timers.current.delete(id);
    }
  }, []);

  const push = useCallback(
    (toast: Omit<Toast, "id">) => {
      const id = ++toastSeq;
      setToasts((previous) => [...previous.slice(-3), { ...toast, id }]);
      timers.current.set(
        id,
        setTimeout(() => dismiss(id), toast.tone === "danger" ? 9000 : 5000),
      );
    },
    [dismiss],
  );

  useEffect(
    () => () => {
      for (const timer of timers.current.values()) clearTimeout(timer);
      timers.current.clear();
    },
    [],
  );

  return useMemo(() => ({ toasts, push, dismiss }), [toasts, push, dismiss]);
}
