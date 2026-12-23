/**
 * The AI core — the signature visual of Developer OS.
 *
 * It is an instrument, not an ornament. Every visual parameter (hue, orbit
 * speed, ring geometry, arc visibility) is a function of one of eight states
 * derived in `lib/coreState.ts` from the same store every screen reads. It never
 * implies work that is not happening.
 *
 * Rendering budget: ~15 elements, all animated with transform/opacity only, no
 * filters on animated layers, no blur on moving parts. The scan sweep is a
 * single rotating conic gradient; the arcs are one SVG with three paths.
 *
 * Accessibility: the whole thing is `role="img"` with a label that states the
 * state and the real numbers behind it. All decorative layers are aria-hidden,
 * so meaning never depends on the animation — under reduced motion the state is
 * still conveyed by hue, ring geometry and the caption.
 */

import { useCoreState } from "../lib/coreState";

/** 60 technical tick marks around the outer ring, at fixed angles. */
const TICKS = Array.from({ length: 60 }, (_, index) => {
  const angle = (index / 60) * 360;
  const major = index % 5 === 0;
  return { angle, major };
});

/** Three orbital nodes, each on its own ring plane. */
const ORBITS = [
  { id: 1, nodes: 1 },
  { id: 2, nodes: 1 },
  { id: 3, nodes: 2 },
];

export function AICore({
  compact = false,
  caption = true,
}: {
  compact?: boolean;
  caption?: boolean;
}) {
  const { state, label, detail } = useCoreState();

  return (
    <div
      className="aicore"
      data-state={state}
      data-compact={compact ? "true" : undefined}
      role="img"
      aria-label={`Agent state: ${label}. ${detail}`}
    >
      <div className="aicore-stage" aria-hidden="true">
        {/* Deep glow well. Opacity/colour only — never blurred while moving. */}
        <div className="aicore-halo" />
        <div className="aicore-halo aicore-halo-2" />

        {/* Rotating conic sweep: the "scanner". */}
        <div className="aicore-scan" />

        {/* Outer technical tick ring. */}
        <svg className="aicore-ticks" viewBox="0 0 200 200">
          {TICKS.map((tick) => (
            <line
              key={tick.angle}
              x1="100"
              y1={tick.major ? 4 : 6}
              x2="100"
              y2={tick.major ? 11 : 9}
              transform={`rotate(${tick.angle} 100 100)`}
              className={tick.major ? "tick-major" : "tick-minor"}
            />
          ))}
        </svg>

        {/* Structural rings, each on its own plane and speed. */}
        <div className="aicore-ring" data-ring="1" />
        <div className="aicore-ring" data-ring="2" />
        <div className="aicore-ring" data-ring="3" />
        <div className="aicore-ring" data-ring="4" />

        {/* Orbital nodes. */}
        {ORBITS.map((orbit) => (
          <div className="aicore-orbit" data-orbit={orbit.id} key={orbit.id}>
            {Array.from({ length: orbit.nodes }, (_, node) => (
              <i key={node} data-node={node} />
            ))}
          </div>
        ))}

        {/* Energy arcs — visible only while work is genuinely in flight. */}
        <svg className="aicore-arcs" viewBox="0 0 200 200">
          <path d="M100 14 A86 86 0 0 1 178 62" />
          <path d="M186 108 A86 86 0 0 1 138 182" />
          <path d="M62 182 A86 86 0 0 1 14 96" />
        </svg>

        {/* Central body. */}
        <div className="aicore-core">
          <div className="aicore-core-inner" />
        </div>

        {/* One-shot pulse, re-keyed per state change so it replays. */}
        <div className="aicore-pulse" key={state} />
      </div>

      {caption ? (
        <div className="aicore-caption">
          <div className="aicore-state">
            <span
              className="pulse-dot"
              data-live={state === "processing" || state === "connecting" ? "true" : undefined}
            />
            {label}
          </div>
          <div className="aicore-detail">{detail}</div>
        </div>
      ) : null}
    </div>
  );
}
