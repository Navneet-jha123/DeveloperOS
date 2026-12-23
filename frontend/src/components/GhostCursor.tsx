import { useEffect, useRef } from "react";

type TrailPoint = { x: number; y: number };

const POINT_COUNT = 24;
const MAX_CANVAS_PIXELS = 900_000;
const INERTIA = 0.38;
const IDLE_DELAY_MS = 180;
const FADE_MS = 820;

/**
 * A small, local 2D canvas interpretation of the supplied GhostCursor effect.
 * It draws only while a mouse or pen is moving and while the short trail fades.
 * No WebGL, external assets, extra package, or per-frame React render is used.
 */
export function GhostCursor() {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d", { alpha: true });
    if (!canvas || !context) return;

    const points: TrailPoint[] = Array.from({ length: POINT_COUNT }, () => ({ x: 0, y: 0 }));
    const target: TrailPoint = { x: 0, y: 0 };
    let initialized = false;
    let frame: number | null = null;
    let lastMove = 0;
    let velocity = 0;
    let pixelScale = 1;
    let width = 0;
    let height = 0;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const motionDisabled = () =>
      reducedMotion.matches || document.documentElement.dataset.motion === "off";

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      pixelScale = Math.min(
        window.devicePixelRatio || 1,
        1,
        Math.sqrt(MAX_CANVAS_PIXELS / Math.max(1, width * height)),
      );
      canvas.width = Math.max(1, Math.round(width * pixelScale));
      canvas.height = Math.max(1, Math.round(height * pixelScale));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      context.setTransform(pixelScale, 0, 0, pixelScale, 0, 0);
    };

    const clear = () => context.clearRect(0, 0, width, height);

    const stop = () => {
      if (frame !== null) window.cancelAnimationFrame(frame);
      frame = null;
      clear();
    };

    const draw = (now: number) => {
      frame = null;
      if (motionDisabled() || document.hidden || !initialized) {
        stop();
        return;
      }

      points[0].x += (target.x - points[0].x) * INERTIA;
      points[0].y += (target.y - points[0].y) * INERTIA;
      for (let index = 1; index < points.length; index += 1) {
        points[index].x += (points[index - 1].x - points[index].x) * 0.48;
        points[index].y += (points[index - 1].y - points[index].y) * 0.48;
      }

      const idleFor = Math.max(0, now - lastMove - IDLE_DELAY_MS);
      const fade = Math.max(0, 1 - idleFor / FADE_MS);
      clear();

      if (fade > 0.005) {
        context.globalCompositeOperation = "screen";
        context.lineCap = "round";
        context.lineJoin = "round";

        // Soft violet smoke, with a restrained icy-blue offset for depth.
        for (let index = points.length - 1; index >= 1; index -= 1) {
          const point = points[index];
          const age = index / points.length;
          const strength = Math.pow(1 - age, 1.65) * fade;
          if (strength < 0.012) continue;

          const radius = 4 + (1 - age) * (16 + velocity * 9);
          const gradient = context.createRadialGradient(
            point.x,
            point.y,
            0,
            point.x,
            point.y,
            radius,
          );
          gradient.addColorStop(0, `rgba(220, 211, 255, ${strength * 0.3})`);
          gradient.addColorStop(0.38, `rgba(126, 95, 255, ${strength * 0.24})`);
          gradient.addColorStop(1, "rgba(53, 208, 232, 0)");
          context.fillStyle = gradient;
          context.fillRect(point.x - radius, point.y - radius, radius * 2, radius * 2);
        }

        // The two tapered strokes give the smoke a bright, readable center.
        for (let index = 1; index < points.length; index += 1) {
          const previous = points[index - 1];
          const point = points[index];
          const strength = Math.pow(1 - index / points.length, 1.5) * fade;
          if (strength < 0.015) continue;

          context.beginPath();
          context.moveTo(previous.x, previous.y);
          context.lineTo(point.x, point.y);
          context.strokeStyle = `rgba(143, 111, 255, ${strength * 0.52})`;
          context.lineWidth = 2.5 + (1 - index / points.length) * (13 + velocity * 4);
          context.stroke();

          // A cool, offset filament adds the layered bloom seen in the reference.
          // Its offset follows the trail normal, so it responds to direction changes.
          const dx = point.x - previous.x;
          const dy = point.y - previous.y;
          const length = Math.hypot(dx, dy) || 1;
          const offset = Math.min(10, velocity * 9) * (1 - index / points.length);
          context.beginPath();
          context.moveTo(previous.x - (dy / length) * offset, previous.y + (dx / length) * offset);
          context.lineTo(point.x - (dy / length) * offset, point.y + (dx / length) * offset);
          context.strokeStyle = `rgba(53, 208, 232, ${strength * (0.12 + velocity * 0.16)})`;
          context.lineWidth = 1 + (1 - index / points.length) * 3.2;
          context.stroke();

          context.beginPath();
          context.moveTo(previous.x, previous.y);
          context.lineTo(point.x, point.y);
          context.strokeStyle = `rgba(238, 241, 255, ${strength * 0.62})`;
          context.lineWidth = 0.9 + (1 - index / points.length) * 3.2;
          context.stroke();
        }

        const head = points[0];
        const coreRadius = 5 + velocity * 2;
        const core = context.createRadialGradient(
          head.x,
          head.y,
          0,
          head.x,
          head.y,
          coreRadius * 3,
        );
        core.addColorStop(0, `rgba(235, 242, 255, ${fade * 0.38})`);
        core.addColorStop(0.22, `rgba(163, 140, 255, ${fade * 0.25})`);
        core.addColorStop(1, "rgba(53, 208, 232, 0)");
        context.fillStyle = core;
        context.fillRect(
          head.x - coreRadius * 3,
          head.y - coreRadius * 3,
          coreRadius * 6,
          coreRadius * 6,
        );
        context.globalCompositeOperation = "source-over";
      }

      velocity *= 0.9;
      if (fade > 0.005) frame = window.requestAnimationFrame(draw);
      else clear();
    };

    const schedule = () => {
      if (frame === null && !motionDisabled() && !document.hidden) {
        frame = window.requestAnimationFrame(draw);
      }
    };

    const onPointerMove = (event: PointerEvent) => {
      if (motionDisabled() || (event.pointerType !== "mouse" && event.pointerType !== "pen")) return;
      const now = performance.now();
      if (!initialized) {
        for (const point of points) {
          point.x = event.clientX;
          point.y = event.clientY;
        }
        initialized = true;
      }
      const elapsed = Math.max(1, now - lastMove);
      const distance = Math.hypot(event.clientX - target.x, event.clientY - target.y);
      velocity = Math.min(1, distance / elapsed / 1.5);
      target.x = event.clientX;
      target.y = event.clientY;
      lastMove = now;
      schedule();
    };

    const onPointerOut = (event: PointerEvent) => {
      if (event.relatedTarget === null && initialized) {
        lastMove = performance.now() - IDLE_DELAY_MS;
        schedule();
      }
    };

    const onMotionPreferenceChange = () => {
      if (motionDisabled()) stop();
    };
    const onVisibilityChange = () => {
      if (document.hidden) stop();
    };
    const rootObserver = new MutationObserver(onMotionPreferenceChange);

    resize();
    window.addEventListener("resize", resize, { passive: true });
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    window.addEventListener("pointerout", onPointerOut, { passive: true });
    window.addEventListener("blur", onVisibilityChange);
    document.addEventListener("visibilitychange", onVisibilityChange);
    reducedMotion.addEventListener("change", onMotionPreferenceChange);
    rootObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-motion"] });

    return () => {
      stop();
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerout", onPointerOut);
      window.removeEventListener("blur", onVisibilityChange);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      reducedMotion.removeEventListener("change", onMotionPreferenceChange);
      rootObserver.disconnect();
      canvas.width = 1;
      canvas.height = 1;
    };
  }, []);

  return <canvas ref={canvasRef} className="ghost-cursor" aria-hidden="true" />;
}
