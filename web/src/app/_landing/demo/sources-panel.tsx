import { EyeOff, Lock, ShieldCheck, X } from "lucide-react";
import { ConnectorIcon } from "@/components/brand";
import { cn } from "@/lib/utils";
import { CITATIONS, LOCKED } from "./script";
import { between, reached, T } from "./timeline";

/**
 * Beats 5–6 · Verify, then stay private: clicking [2] opens the sources panel on that passage.
 * Then the source the user can't open shows up as skipped, not as a citation.
 */
export function SourcesPanel({ ms }: { ms: number }) {
  if (!reached(ms, T.panelOpen)) return null;
  return (
    <aside className="absolute inset-y-0 right-0 z-10 flex w-[300px] animate-in flex-col border-l border-border bg-bg shadow-[-16px_0_32px_-24px_rgb(16_24_90/0.35)] duration-300 ease-out slide-in-from-right-8 fade-in">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-border px-4">
        <span className="text-body font-medium text-fg">Sources</span>
        <X className="size-3.5 text-fg-subtle" />
      </div>
      <ol className="flex flex-col gap-1 p-2">
        {CITATIONS.map((c) => {
          const active = c.n === 2;
          return (
            <li key={c.n} className={cn("rounded-lg px-2.5 py-2", active ? "bg-brand-subtle ring-1 ring-brand-border" : "")}>
              <div className="flex items-center gap-2">
                <span
                  className={cn(
                    "inline-flex size-[18px] shrink-0 items-center justify-center rounded-xs text-[10.5px] font-semibold tabular-nums",
                    active ? "bg-brand text-white" : "bg-muted text-fg-muted",
                  )}
                >
                  {c.n}
                </span>
                <ConnectorIcon connector={c.connector} className="size-3.5 shrink-0" />
                <span className="min-w-0 truncate text-body font-medium text-fg">{c.title}</span>
              </div>
              <p className="mt-0.5 pl-[26px] text-data text-fg-subtle">{c.meta}</p>
              {active ? (
                <p className="mt-1.5 ml-[26px] border-l-2 border-brand pl-2 text-caption leading-[18px] text-fg-body">
                  {c.before}
                  <mark className="sl-sweep rounded-xs bg-transparent text-fg [animation-delay:200ms]">{c.quote}</mark>
                  {c.after}
                </p>
              ) : null}
            </li>
          );
        })}
      </ol>

      {reached(ms, T.lockedRow) ? (
        <div className="mx-2 mt-1 animate-in border-t border-border pt-3 duration-300 fade-in slide-in-from-bottom-2">
          <p className="px-2.5 text-[10.5px] font-medium tracking-wide text-fg-subtle uppercase">Skipped</p>
          <div className="mt-1.5 flex items-center gap-2 rounded-lg px-2.5 py-2 opacity-70">
            <Lock className="sl-wiggle size-3.5 shrink-0 text-fg-muted" />
            <ConnectorIcon connector={LOCKED.connector} className="size-3.5 shrink-0 grayscale" />
            <span className="min-w-0 truncate text-body text-fg-muted line-through decoration-fg-subtle/60">{LOCKED.title}</span>
          </div>
          <p className="flex items-center gap-1.5 px-2.5 text-data text-fg-subtle">
            <EyeOff className="size-3" />
            You don&apos;t have access, so it was never read.
          </p>
        </div>
      ) : null}
    </aside>
  );
}

/** Beat 6 · the toast that says it out loud. */
export function PrivacyToast({ ms }: { ms: number }) {
  const show = ms < 0 || between(ms, T.toastIn, T.toastOut);
  return (
    <div
      className={cn(
        "pointer-events-none absolute bottom-[132px] left-1/2 z-30 flex -translate-x-1/2 items-center gap-2.5 rounded-full bg-fg py-2 pr-4 pl-2.5 text-body whitespace-nowrap text-white shadow-lg transition-[opacity,translate] duration-300 ease-out",
        show ? "translate-y-0 opacity-100" : "translate-y-3 opacity-0",
      )}
    >
      <span className="inline-flex size-6 items-center justify-center rounded-full bg-white/15">
        <ShieldCheck className="size-3.5" />
      </span>
      Only sources you can open were used.
    </div>
  );
}
