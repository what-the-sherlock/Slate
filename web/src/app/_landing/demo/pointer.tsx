"use client";

import { useLayoutEffect, useRef, type RefObject } from "react";
import { cn } from "@/lib/utils";
import { pointerAt } from "./timeline";

/** Resting spots that aren't elements, as fractions of the canvas. */
const SPOTS: Record<string, [number, number]> = {
  rest: [0.62, 0.42],
  "rest-low": [0.7, 0.72],
};

/**
 * The pretend pointer that drives the story. Each keyframe names a data-demo-target; the pointer
 * measures that element (in canvas pixels, so CSS scaling doesn't matter) and glides to it.
 * The measured position is written straight to the element's style: it's a DOM fact, not React
 * state, so it costs no re-render.
 */
export function Pointer({ ms, canvas, size }: { ms: number; canvas: RefObject<HTMLDivElement | null>; size: { w: number; h: number } }) {
  const key = pointerAt(ms);
  const ref = useRef<SVGSVGElement>(null);

  useLayoutEffect(() => {
    const root = canvas.current;
    const svg = ref.current;
    if (!root || !svg || !key.target) return;
    const spot = SPOTS[key.target];
    let x: number;
    let y: number;
    if (spot) {
      [x, y] = [spot[0] * size.w, spot[1] * size.h];
    } else {
      const el = root.querySelector(`[data-demo-target="${key.target}"]`);
      if (!el) return;
      const box = root.getBoundingClientRect();
      const scale = box.width / root.offsetWidth || 1;
      const r = el.getBoundingClientRect();
      // Aim a little right of and below centre, the way a hand lands on a target.
      x = (r.left - box.left + r.width * 0.55) / scale;
      y = (r.top - box.top + r.height * 0.6) / scale;
    }
    svg.style.translate = `${x}px ${y}px`;
  }, [key.target, key.at, canvas, size.w, size.h]);

  return (
    <svg
      ref={ref}
      viewBox="0 0 16 20"
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute top-0 left-0 z-40 h-5 w-4 drop-shadow-[0_2px_3px_rgb(0_0_0/0.25)]",
        key.target ? "opacity-100" : "opacity-0",
        key.press && "scale-[0.82]",
      )}
      style={{
        translate: `${size.w * 0.62}px ${size.h * 0.6}px`,
        // Glide slowly, press quickly (UI_DESIGN §2.7 standard ease).
        transition: "translate 650ms cubic-bezier(.44,0,.56,1), opacity 250ms ease-out, scale 120ms ease-out",
      }}
    >
      <path d="M1.5 1.5l12 11.2H8.3l3 6.1-2.3 1-3-6.2-4.5 4Z" fill="var(--sl-fg)" stroke="white" strokeWidth="1.4" strokeLinejoin="round" />
    </svg>
  );
}
