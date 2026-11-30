"use client";

import { ArrowRight, Sparkles } from "lucide-react";
import Link from "next/link";
import { useRef } from "react";
import { LogoMark } from "@/components/brand";
import { GrainPanel, heroSurface } from "@/components/hero-surface";
import { useClock, useInView } from "@/lib/motion";
import { cn } from "@/lib/utils";

export const QUESTIONS = ["What's our refund window for annual plans?", "Who approved the Q3 budget?", "Where's the onboarding checklist?"] as const;

const PER_CHAR = 35;
const HOLD = 1_600;
const ERASE_PER_CHAR = 14;
const GAP = 300;

const slot = (q: string) => q.length * PER_CHAR + HOLD + q.length * ERASE_PER_CHAR + GAP;
/** One full cycle through every question, rounded up to the clock's 50 ms tick. */
export const ASK_TOTAL = Math.ceil(QUESTIONS.reduce((t, q) => t + slot(q), 0) / 50) * 50;

/**
 * What the ask box shows at `ms`: a question typing out, holding, erasing fast, then the next.
 * Periodic over ASK_TOTAL. `ms < 0` (reduced motion) is the first question, whole and still.
 */
export function questionAt(ms: number): { text: string; typing: boolean } {
  if (ms < 0) return { text: QUESTIONS[0], typing: false };
  let t = ((ms % ASK_TOTAL) + ASK_TOTAL) % ASK_TOTAL;
  for (const q of QUESTIONS) {
    const s = slot(q);
    if (t < s) {
      const typeEnd = q.length * PER_CHAR;
      const holdEnd = typeEnd + HOLD;
      const eraseEnd = holdEnd + q.length * ERASE_PER_CHAR;
      if (t < typeEnd) return { text: q.slice(0, Math.floor(t / PER_CHAR)), typing: true };
      if (t < holdEnd) return { text: q, typing: true };
      if (t < eraseEnd) return { text: q.slice(0, q.length - Math.floor((t - holdEnd) / ERASE_PER_CHAR)), typing: true };
      return { text: "", typing: true };
    }
    t -= s;
  }
  return { text: "", typing: true };
}

const LINKS = [
  { href: "/privacy", label: "Privacy" },
  { href: "/sign-in", label: "Sign in" },
  { href: "/sign-up", label: "Create account" },
] as const;

/**
 * The page's closing block (docs/UI_DESIGN.md §4.0): the hero's gradient and grain once more,
 * holding the last call to action and the footer, and ending on the name set huge and cropped by
 * the panel's edge. The call to action is the product's own gesture, an ask box typing real
 * questions; the whole box is one link to sign-up, so nobody tries to type into a fake input.
 */
export function Closing() {
  const ref = useRef<HTMLElement>(null);
  const inView = useInView(ref);
  const { ms } = useClock(ASK_TOTAL, 50, { paused: !inView });
  const { text, typing } = questionAt(ms);

  return (
    <footer ref={ref} className="mt-[clamp(72px,12vh,128px)] w-full">
      <GrainPanel className="rounded-[24px] px-5 pt-[clamp(56px,8vw,104px)] text-center sm:rounded-[28px] sm:px-10">
        <div className="relative">
          <h2 className="mx-auto max-w-[640px] text-[clamp(30px,4.4vw,52px)] leading-[1.05] font-semibold tracking-[-0.03em] text-balance text-white [text-shadow:0_2px_24px_rgb(16_24_90/0.25)]">
            Ask your first question.
          </h2>
          <p className="mx-auto mt-4 max-w-[480px] text-[16px] leading-relaxed text-pretty text-white">
            Free, private workspace. Connect a source and every answer comes with its citations.
          </p>

          <Link
            href="/sign-up"
            aria-label="Start free"
            className={cn(
              "group mx-auto mt-8 flex h-14 w-full max-w-[620px] items-center gap-3 rounded-2xl p-1.5 pl-4 text-left transition-[box-shadow,transform] duration-300 hover:ring-4 hover:ring-white/45 focus-visible:ring-4 focus-visible:ring-white/60 focus-visible:outline-none active:scale-[0.99]",
              heroSurface,
            )}
          >
            <Sparkles className="size-4.5 shrink-0 text-brand" aria-hidden="true" />
            <span aria-hidden="true" className="min-w-0 flex-1 truncate text-[15px] text-fg">
              {text || <span className="text-fg-subtle">Ask anything</span>}
              {typing ? <span className="sl-caret bg-brand!" /> : null}
            </span>
            <span
              aria-hidden="true"
              className="flex h-11 shrink-0 items-center gap-2 rounded-xl bg-brand px-4 text-ui font-semibold text-white shadow-[0_6px_16px_-8px_rgb(48_80_240/0.9)] transition-colors group-hover:bg-brand-strong sm:px-5"
            >
              <span className="hidden sm:inline">Start free</span>
              <ArrowRight className="size-4 transition-transform duration-200 group-hover:translate-x-0.5 motion-reduce:transition-none" strokeWidth={2.25} />
            </span>
          </Link>

          <p className="mt-4 text-body text-white/90">
            Already have an account?{" "}
            <Link
              href="/sign-in"
              className="group inline-flex items-center gap-1 font-semibold text-white underline decoration-white/50 underline-offset-[3px] hover:decoration-white"
            >
              Sign in
              <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" />
            </Link>
          </p>

          <div className="mt-[clamp(56px,8vw,96px)] flex flex-col items-center gap-3 border-t border-white/20 pt-5 sm:flex-row sm:justify-between">
            <span className="inline-flex items-center gap-2 text-ui font-semibold text-white">
              <span className="inline-flex size-6 items-center justify-center rounded-md bg-white text-brand">
                <LogoMark className="size-3.5" />
              </span>
              Slate
            </span>
            <div className="flex flex-wrap items-center justify-center gap-x-5 gap-y-1">
              <nav aria-label="Footer" className="flex gap-x-5">
                {LINKS.map((l) => (
                  <Link key={l.href} href={l.href} className="text-body text-white/80 transition-colors hover:text-white">
                    {l.label}
                  </Link>
                ))}
              </nav>
              <span className="text-body text-white/60">© 2026 Slate</span>
            </div>
          </div>

          <p
            aria-hidden="true"
            className="mt-4 -mb-[0.2em] text-[clamp(110px,27vw,420px)] text-white leading-[0.78] font-semibold tracking-[-0.065em] select-none"
          >
            Slate
          </p>
        </div>
      </GrainPanel>
    </footer>
  );
}
