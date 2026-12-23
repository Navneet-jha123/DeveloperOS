/**
 * Cinematic application entrance.
 *
 * The splash is deliberately short (about 1.2s total) and `pointer-events: none`
 * from the first frame, so it can never block a click or a keyboard focus — it
 * is an overlay, not a gate. It plays once per full page load and is skipped
 * entirely after sign-in navigation because <App> only mounts it on boot.
 *
 * The phase is advanced by a timer rather than by an animation event, because
 * `animationend` does not fire when animations are disabled for reduced motion.
 */

import { useEffect, useState } from "react";
import { useMotionAllowed } from "../lib/motion";

export function BootSplash() {
  const allowed = useMotionAllowed();
  const [done, setDone] = useState(false);
  const [phase, setPhase] = useState<"enter" | "exit">("enter");

  useEffect(() => {
    // Timings mirror cinematic.css exactly: hold the enter pose, then hand over
    // to the CSS exit fade, then unmount once that fade has finished. If the
    // unmount fired earlier the overlay would disappear mid-fade.
    const enterMs = allowed ? 620 : 60;
    const exitMs = allowed ? 420 : 140;

    const toExit = setTimeout(() => setPhase("exit"), enterMs);
    const finish = setTimeout(() => setDone(true), enterMs + exitMs);

    return () => {
      clearTimeout(toExit);
      clearTimeout(finish);
    };
  }, [allowed]);

  if (done) return null;

  return (
    <div className="boot" data-phase={phase} aria-hidden="true">
      <div style={{ display: "grid", justifyItems: "center" }}>
        <div className="boot-mark">
          <span className="boot-ring" />
          D
        </div>
        <div className="boot-word">Developer OS</div>
        <div className="boot-sub">Local control plane</div>
        <div className="boot-bar">
          <i />
        </div>
      </div>
    </div>
  );
}

/**
 * The fixed atmospheric field: drifting light, a fine grid, and slow particles.
 * Purely decorative and inert; it sits behind everything and never animates
 * layout.
 */
export function AmbientField() {
  return (
    <div className="ambient" aria-hidden="true">
      <div className="ambient-particles">
        {Array.from({ length: 14 }, (_, index) => {
          // Deterministic positions and durations: no layout thrash, no randomness
          // between renders, and the same scene on every load.
          const left = (index * 37 + 11) % 96;
          const delay = (index * 1.7) % 21;
          const duration = 15 + ((index * 5) % 14);
          const drift = ((index % 5) - 2) * 9;
          return (
            <i
              key={index}
              data-cyan={index % 3 === 0 ? "true" : undefined}
              style={{
                left: `${left}%`,
                top: `${72 + (index % 4) * 7}%`,
                animationDelay: `${delay}s`,
                animationDuration: `${duration}s`,
                ["--drift" as string]: `${drift}px`,
              }}
            />
          );
        })}
      </div>
    </div>
  );
}
