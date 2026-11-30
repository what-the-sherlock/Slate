"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState, type RefObject } from "react";
import { GrainPanel } from "@/components/hero-surface";
import { useClock, useInView } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { Conversation } from "./conversation";
import { Pointer } from "./pointer";
import { Sidebar } from "./sidebar";
import { PrivacyToast, SourcesPanel } from "./sources-panel";
import { beatOf, BEATS, T, TICK, TOTAL } from "./timeline";

/** The canvas is drawn at one fixed size per layout and scaled to fit, so it looks identical at every width. */
const WIDE = { w: 1120, h: 680 };
const NARROW = { w: 480, h: 620 };
const WIDE_FROM = 860;

/**
 * The hero's product walkthrough (docs/UI_DESIGN.md §4.0): a pretend Slate window playing the
 * story in demo/timeline.ts on one clock. Pauses offscreen, in a hidden tab, and on the pause
 * button (WCAG 2.2.2). Reduced motion shows the finished frame. The window is an illustration
 * (aria-hidden); the chapter list under it carries the story for screen readers.
 */
export function ProductDemo() {
  const outer = useRef<HTMLDivElement>(null);
  const win = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLDivElement>(null);
  const inView = useInView(outer);
  const [stopped, setStopped] = useState(false);
  const paused = stopped || !inView;
  const { ms, seek } = useClock(TOTAL, TICK, { paused });
  const width = useWidth(win);
  const wide = width >= WIDE_FROM;
  const size = wide ? WIDE : NARROW;
  const scale = width ? Math.min(1, width / size.w) : 1;
  const beat = beatOf(ms);
  const fading = ms >= T.fadeOut;

  return (
    <div className="w-full">
      {/* The gradient + grain card frames the window only; the copy above sits on the white page. */}
      <GrainPanel className="mx-auto w-full max-w-[1240px] rounded-[24px] px-[clamp(10px,4vw,64px)] pt-[clamp(20px,6vw,80px)] pb-[clamp(10px,3vw,40px)] sm:rounded-[28px]">
      <div ref={outer} className="relative mx-auto w-full max-w-[1120px]">
        {/* Glass bezel, then the white window. */}
        <div className="rounded-[22px] bg-white/20 p-2 shadow-[0_40px_80px_-40px_rgb(16_24_90/0.6)] ring-1 ring-white/40 backdrop-blur-md sm:p-2.5">
          <div ref={win} className="overflow-hidden rounded-[15px] bg-bg ring-1 ring-black/5" style={{ height: width ? size.h * scale + 34 : undefined }}>
            <WindowBar />
            <div aria-hidden="true" className={cn("relative", !width && "aspect-[1120/680]")} style={width ? { height: size.h * scale } : undefined}>
              {width ? (
                <div
                  ref={canvas}
                  data-demo-canvas
                  className="absolute top-0 left-0 origin-top-left text-left"
                  style={{ width: size.w, height: size.h, transform: `scale(${scale})` }}
                >
                  <div className={cn("flex h-full transition-opacity duration-500", fading ? "opacity-0" : "opacity-100")}>
                    {wide ? <Sidebar ms={ms} /> : null}
                    <div className="relative flex min-w-0 flex-1">
                      <Conversation ms={ms} paused={paused} wide={wide} />
                      {wide ? <SourcesPanel ms={ms} /> : null}
                      <PrivacyToast ms={ms} />
                    </div>
                  </div>
                  <Pointer ms={ms} canvas={canvas} size={size} />
                </div>
              ) : null}
            </div>
          </div>
        </div>
      </div>
      </GrainPanel>

      <div className="mt-5 flex items-center justify-center gap-2">
        <button
          type="button"
          onClick={() => setStopped((s) => !s)}
          aria-label={stopped ? "Play the walkthrough" : "Pause the walkthrough"}
          className="inline-flex size-8 shrink-0 items-center justify-center rounded-full text-fg-muted ring-1 ring-border transition-colors hover:bg-muted hover:text-fg active:scale-[0.96]"
          disabled={ms < 0}
        >
          {stopped ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
        </button>
        <ol className="flex flex-wrap items-center justify-center gap-1" aria-label="Walkthrough chapters">
          {BEATS.map((b, i) => {
            const end = BEATS[i + 1]?.start ?? T.fadeOut;
            const progress = ms < 0 ? 1 : i < beat ? 1 : i > beat ? 0 : (ms - b.start) / (end - b.start);
            return (
              <li key={b.label}>
                <button
                  type="button"
                  aria-current={i === beat ? "step" : undefined}
                  onClick={() => seek(b.start)}
                  className={cn(
                    "relative overflow-hidden rounded-full px-3 py-1.5 text-caption font-medium transition-colors",
                    i === beat ? "bg-brand-subtle text-brand" : "text-fg-muted hover:bg-muted hover:text-fg",
                  )}
                >
                  {b.label}
                  {i === beat && ms >= 0 ? (
                    <span aria-hidden="true" className="absolute bottom-0 left-0 h-0.5 bg-brand transition-[width] duration-100 ease-linear" style={{ width: `${progress * 100}%` }} />
                  ) : null}
                </button>
              </li>
            );
          })}
        </ol>
      </div>
      <p className="sr-only">
        An animated walkthrough: sources connect and sync, a question is asked with an @ source, Slate checks permissions and ranks passages,
        streams an answer with numbered citations, opens a citation to show the exact passage, and skips a file the user can&apos;t open.
      </p>
    </div>
  );
}

/** The browser chrome above the window: three dots and an address. */
function WindowBar() {
  return (
    <div aria-hidden="true" className="flex h-[34px] items-center gap-1.5 border-b border-border bg-subtle px-3.5">
      <span className="size-2.5 rounded-full bg-border-strong" />
      <span className="size-2.5 rounded-full bg-border-strong" />
      <span className="size-2.5 rounded-full bg-border-strong" />
      <span className="mx-auto rounded-md bg-bg px-3 py-0.5 font-mono text-[11px] text-fg-subtle ring-1 ring-border">slate.app/chat</span>
      <span className="w-[42px]" />
    </div>
  );
}

/** The element's width, kept current with a ResizeObserver. 0 until mounted (and on the server). */
function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // jsdom has no layout (clientWidth 0): fall back to the wide canvas, unscaled.
    setWidth(el.clientWidth || WIDE.w);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.round(entry?.contentRect.width || el.clientWidth || WIDE.w)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return width;
}
