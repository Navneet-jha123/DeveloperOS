/**
 * Motion primitives.
 *
 * Everything here is opt-in and degrades to "no motion" without losing meaning:
 * the AI core still changes colour and ring geometry when animation is off, so
 * the state is never conveyed by movement alone.
 *
 * No animation library is used. CSS keyframes do the ambient work; these hooks
 * add only what CSS cannot express — pointer-relative depth and the one-shot
 * boot sequence.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useReducedMotion } from "./hooks";

/**
 * True when motion is allowed.
 *
 * Two switches must agree: the OS preference and the in-app toggle. The toggle
 * writes `data-motion` on <html>, so the DOM attribute is the source of truth
 * and CSS and JS can never disagree about whether to animate.
 */
export function useMotionAllowed(): boolean {
  const reduced = useReducedMotion();
  const [appAllowed, setAppAllowed] = useState(() => {
    if (typeof document === "undefined") return true;
    return document.documentElement.dataset.motion !== "off";
  });

  useEffect(() => {
    const root = document.documentElement;
    const read = () => setAppAllowed(root.dataset.motion !== "off");
    read();
    const observer = new MutationObserver(read);
    observer.observe(root, { attributes: true, attributeFilter: ["data-motion"] });
    return () => observer.disconnect();
  }, []);

  return !reduced && appAllowed;
}

/**
 * Pointer-relative 3D tilt.
 *
 * Returns a ref to attach to the container and the current transform. Updates
 * are written straight to the element's style inside requestAnimationFrame so a
 * fast pointer cannot queue a React render per pixel. Max 5deg — enough to read
 * as depth, small enough that text never looks skewed.
 */
export function useTilt(max = 5): {
  ref: React.RefObject<HTMLDivElement | null>;
  onPointerMove: (event: React.PointerEvent<HTMLDivElement>) => void;
  onPointerLeave: () => void;
} {
  const ref = useRef<HTMLDivElement | null>(null);
  const frame = useRef<number | null>(null);
  const allowed = useMotionAllowed();

  const onPointerMove = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (!allowed) return;
      const node = ref.current;
      if (!node) return;
      const rect = node.getBoundingClientRect();
      const px = (event.clientX - rect.left) / rect.width - 0.5;
      const py = (event.clientY - rect.top) / rect.height - 0.5;

      if (frame.current !== null) cancelAnimationFrame(frame.current);
      frame.current = requestAnimationFrame(() => {
        node.style.transform = `perspective(1100px) rotateY(${(px * max).toFixed(2)}deg) rotateX(${(
          -py * max
        ).toFixed(2)}deg) translateZ(0)`;
        frame.current = null;
      });
    },
    [allowed, max],
  );

  const onPointerLeave = useCallback(() => {
    const node = ref.current;
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      frame.current = null;
    }
    if (node) node.style.transform = "";
  }, []);

  // If motion becomes disallowed while the pointer is still over the element
  // (OS setting changed, or the in-app toggle flipped), no further pointermove
  // will arrive to undo the transform — so clear it here. Otherwise a card can
  // stay skewed forever, which is exactly the kind of stale visual state that
  // makes an interface feel broken.
  useEffect(() => {
    if (allowed) return;
    const node = ref.current;
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      frame.current = null;
    }
    if (node) node.style.transform = "";
  }, [allowed]);

  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );

  return { ref, onPointerMove, onPointerLeave };
}

/**
 * Magnetic pull toward the pointer, capped at `strength` pixels.
 *
 * Used only on the primary action so it reads as a deliberate flourish rather
 * than everything on screen chasing the cursor.
 */
export function useMagnetic(strength = 4): {
  ref: React.RefObject<HTMLButtonElement | null>;
  onPointerMove: (event: React.PointerEvent<HTMLButtonElement>) => void;
  onPointerLeave: () => void;
} {
  const ref = useRef<HTMLButtonElement | null>(null);
  const allowed = useMotionAllowed();

  const onPointerMove = useCallback(
    (event: React.PointerEvent<HTMLButtonElement>) => {
      if (!allowed) return;
      const node = ref.current;
      if (!node) return;
      const rect = node.getBoundingClientRect();
      const dx = ((event.clientX - rect.left) / rect.width - 0.5) * 2 * strength;
      const dy = ((event.clientY - rect.top) / rect.height - 0.5) * 2 * strength;
      node.style.transform = `translate3d(${dx.toFixed(2)}px, ${dy.toFixed(2)}px, 0)`;
    },
    [allowed, strength],
  );

  const onPointerLeave = useCallback(() => {
    const node = ref.current;
    if (node) node.style.transform = "";
  }, []);

  // Same reasoning as useTilt: clear a stale pull when motion is switched off
  // while the pointer is still hovering the button.
  useEffect(() => {
    if (allowed) return;
    const node = ref.current;
    if (node) node.style.transform = "";
  }, [allowed]);

  return { ref, onPointerMove, onPointerLeave };
}