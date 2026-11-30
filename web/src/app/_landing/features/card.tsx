"use client";

import { useRef, type ReactNode } from "react";
import { useClock, useInView } from "@/lib/motion";
import { cn } from "@/lib/utils";

/** Is the loop at or past `t`? Always true in the finished (reduced-motion, ms = -1) frame. */
export function on(ms: number, t: number): boolean {
  return ms < 0 || ms >= t;
}

/** 0→1 progress of `ms` through [start, start + dur], clamped; 1 in the finished frame. */
export function progress(ms: number, start: number, dur: number): number {
  if (ms < 0) return 1;
  return Math.min(1, Math.max(0, (ms - start) / dur));
}

/**
 * One bento card (docs/UI_DESIGN.md §4.0, after Ramp's): the same quiet surface for every
 * feature, a two-tone title (the feature, then its benefit, muted), and an illustration that
 * loops on its own clock. The clock pauses offscreen and in a hidden tab; under reduced motion
 * the illustration shows its finished frame. The art is aria-hidden; `description` says what it
 * shows, for screen readers.
 */
export function FeatureCard({
  title,
  benefit,
  description,
  total,
  size,
  className,
  art,
}: {
  title: string;
  benefit: string;
  description: string;
  /** Loop length in ms. */
  total: number;
  size: "lg" | "sm";
  className?: string;
  art: (ms: number) => ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  const inView = useInView(ref);
  const { ms } = useClock(total, 50, { paused: !inView });
  return (
    <article
      ref={ref}
      className={cn(
        "group relative flex flex-col overflow-hidden rounded-xl border border-border bg-subtle text-left transition-colors duration-300 hover:border-border-strong",
        size === "lg" ? "aspect-[343/429] min-h-[460px] md:aspect-[644/483]" : "aspect-[343/429] min-h-[440px] md:aspect-[421/526]",
        className,
      )}
    >
      <h3 className="relative z-10 max-w-[360px] px-6 pt-7 text-[20px] leading-6 font-semibold tracking-[-0.015em] text-fg lg:px-8 lg:pt-8">
        {title}
        <span className="text-fg-subtle"> {benefit}</span>
      </h3>
      <p className="sr-only">{description}</p>
      <div
        aria-hidden="true"
        className="relative mt-6 min-h-0 flex-1 px-5 pb-5 transition-transform duration-500 ease-[cubic-bezier(.25,.1,.35,1)] group-hover:-translate-y-1 lg:px-7 lg:pb-7"
      >
        {art(ms)}
      </div>
    </article>
  );
}

/** The white "app surface" every illustration sits on, so the five read as one product. */
export function Surface({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("rounded-xl border border-border bg-bg shadow-[0_1px_2px_rgb(16_24_90/0.06),0_12px_32px_-18px_rgb(16_24_90/0.25)]", className)}>{children}</div>;
}
