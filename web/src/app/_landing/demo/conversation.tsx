"use client";

import { ArrowUp, Check, ChevronRight, Copy, CornerDownRight, FileText, Lock, Paperclip, RotateCcw, Sparkles, ThumbsDown, ThumbsUp } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { ConnectorIcon, LogoTile } from "@/components/brand";
import { ThinkingOrb } from "@/components/thinking-orb";
import { cn } from "@/lib/utils";
import { ConnectCard } from "./connect-scene";
import { CITATIONS, SOURCES, STEPS, TOKENS, type Citation } from "./script";
import { between, QUESTION_A, QUESTION_B, reached, rowAt, shownCount, T } from "./timeline";

/** Beats 2–5: the chat column. Empty state → typed question → thinking → cited answer. */
export function Conversation({ ms, paused, wide }: { ms: number; paused: boolean; wide: boolean }) {
  const sent = reached(ms, T.send);
  return (
    <div className="relative flex h-full min-w-0 flex-1 flex-col">
      <div className="flex h-11 shrink-0 items-center border-b border-border px-5 text-body font-medium text-fg">
        {sent ? <span className="animate-in fade-in">Refund policy changes</span> : <span className="text-fg-muted">New chat</span>}
      </div>
      <div className="relative min-h-0 flex-1 overflow-visible px-6 pt-5">
        <div data-demo-column className="mx-auto flex max-w-[620px] flex-col gap-3">
          {sent ? (
            <>
              <UserBubble />
              <Thinking ms={ms} paused={paused} />
              {reached(ms, T.sourcesIn) ? <Answer ms={ms} wide={wide} /> : null}
            </>
          ) : (
            <Welcome ms={ms} wide={wide} />
          )}
        </div>
      </div>
      <div className="shrink-0 px-6 pb-5">
        <div className="mx-auto max-w-[620px]">
          <Composer ms={ms} />
        </div>
      </div>
    </div>
  );
}

function Welcome({ ms, wide }: { ms: number; wide: boolean }) {
  const typing = reached(ms, T.composerFocus);
  const rows = SOURCES.filter((_, i) => reached(ms, rowAt(i))).length;
  const onboarding = ms >= 0 && ms < T.foldEnd;
  return (
    <div className="flex flex-col items-center pt-[40px] text-center">
      {/* Narrow layout has no sidebar: the onboarding card folds into this chip instead. */}
      {!wide ? (
        <span
          data-demo-target="slot-chip"
          className={cn(
            "inline-flex h-7 items-center gap-1.5 rounded-full px-3 text-caption ring-1 transition-colors duration-300",
            rows ? "bg-success-subtle text-success ring-success-border" : "bg-muted text-fg-subtle ring-border",
            between(ms, T.foldEnd, T.foldEnd + 400) && "sl-pop",
          )}
        >
          <Check className="size-3" strokeWidth={2.5} />
          <span className="tabular-nums">{rows}</span> sources connected
        </span>
      ) : null}
      {onboarding ? (
        <ConnectCard ms={ms} wide={wide} />
      ) : (
        <div
          className={cn(
            "flex flex-col items-center pt-6 transition-[opacity,translate] duration-500 ease-out",
            reached(ms, T.welcomeIn) ? (typing ? "opacity-40" : "opacity-100") : "translate-y-2 opacity-0",
          )}
        >
          <ThinkingOrb state="breathing" size={64} decorative />
          <p className="mt-4 text-[22px] font-semibold tracking-[-0.02em] text-fg">What do you want to know?</p>
          <p className="mt-1 text-body text-fg-muted">Answers come from your sources, with a citation for every claim.</p>
        </div>
      )}
    </div>
  );
}

function DriveChip() {
  return (
    <span className="mx-0.5 inline-flex h-5 translate-y-px animate-in items-center gap-1 rounded-sm border border-brand-border bg-brand-subtle px-1.5 align-baseline font-mono text-[11px] text-brand duration-200 zoom-in-75">
      <ConnectorIcon connector="googledrive" className="size-3" />
      Policies
    </span>
  );
}

const MENU = [
  { connector: "googledrive", label: "Policies", hint: "Google Drive", locked: false, target: "menu-drive" },
  { connector: "slack", label: "#support", hint: "Slack", locked: false, target: undefined },
  { connector: "googlesheets", label: "Finance", hint: "No access", locked: true, target: undefined },
] as const;

function typed(ms: number, text: string, start: number): string {
  return text.slice(0, Math.max(0, Math.floor((ms - start) / T.perChar)));
}

/** Beat 2 · Ask: the question types itself, @ opens the source menu, the pointer picks Drive. */
function Composer({ ms }: { ms: number }) {
  const sent = reached(ms, T.send);
  const done = ms < 0 || sent;
  const a = done ? "" : typed(ms, QUESTION_A, T.typeA);
  const b = done ? "" : typed(ms, QUESTION_B, T.typeB);
  const at = between(ms, T.atSign, T.chipIn);
  const chip = !done && reached(ms, T.chipIn);
  const menu = between(ms, T.menuOpen, T.chipIn);
  const picking = between(ms, T.menuPick - 300, T.chipIn);
  const focused = between(ms, T.composerFocus, T.send);
  const ready = between(ms, T.sendReady, T.send + 250);
  const empty = !a && !chip;

  return (
    <div className="relative">
      {menu ? (
        <div className="absolute bottom-full left-3 mb-2 w-[230px] origin-bottom-left animate-in rounded-lg border border-border bg-bg p-1 shadow-md duration-200 ease-[cubic-bezier(0.34,1.56,0.64,1)] fade-in zoom-in-95">
          <p className="px-2 pt-1 pb-1.5 text-[10.5px] font-medium tracking-wide text-fg-subtle uppercase">Search in</p>
          {MENU.map((m) => (
            <div
              key={m.label}
              data-demo-target={m.target}
              className={cn(
                "flex h-7 items-center gap-2 rounded-md px-2 text-body transition-[background-color,color,transform] duration-150",
                m.locked ? "text-fg-disabled" : "text-fg",
                m.target && picking && "bg-brand-subtle text-brand",
                m.target && between(ms, T.menuPick, T.chipIn) && "scale-[0.98]",
              )}
            >
              {m.locked ? <Lock className="size-3.5" /> : <ConnectorIcon connector={m.connector} className="size-3.5" />}
              <span className="truncate">{m.label}</span>
              <span className="ml-auto text-data text-fg-subtle">{m.hint}</span>
            </div>
          ))}
        </div>
      ) : null}

      <div
        data-demo-target="composer"
        className={cn(
          "rounded-2xl border bg-bg p-3 pl-4 shadow-xs transition-[border-color,box-shadow] duration-200",
          focused ? "border-brand shadow-[0_0_0_3px_var(--sl-accent-subtle)]" : "border-border",
        )}
      >
        <p className="h-6 truncate text-[14px] leading-6 text-fg">
          {empty ? <span className="text-fg-subtle">Ask anything. Type @ to pick sources</span> : a.trimEnd()}
          {at ? <span className="text-brand"> @</span> : null}
          {chip ? <DriveChip /> : null}
          {b}
          {focused ? <span className="sl-caret !bg-brand" /> : null}
        </p>
        <div className="mt-2 flex items-center gap-3 text-fg-subtle">
          <Paperclip className="size-4" />
          <span className="text-caption">@ Sources</span>
          <span
            data-demo-target="send"
            className={cn(
              "relative ml-auto flex size-8 items-center justify-center rounded-lg transition-[background-color,color,transform] duration-200",
              ready ? "bg-brand text-white" : "bg-muted text-fg-subtle",
              between(ms, T.send - 100, T.send + 150) && "scale-90",
            )}
          >
            <ArrowUp className="size-4" strokeWidth={2.25} />
          </span>
        </div>
      </div>
    </div>
  );
}

function UserBubble() {
  return (
    <p className="ml-auto max-w-[85%] animate-in rounded-2xl rounded-br-md bg-muted px-3.5 py-2 text-[14px] leading-6 text-fg duration-300 fade-in slide-in-from-bottom-3">
      {QUESTION_A.trimEnd()}
      <DriveChip />
      {QUESTION_B.trimStart()}
    </p>
  );
}

/** Beat 3 · Think: the orb works through its steps, including the permission check, then folds. */
function Thinking({ ms, paused }: { ms: number; paused: boolean }) {
  const done = reached(ms, T.thoughtDone);
  if (done) {
    return (
      <p className="flex h-6 items-center gap-1.5 text-body text-fg-muted">
        <Sparkles className="size-3.5 text-fg-subtle" />
        Thought for 3 seconds
        <ChevronRight className="size-3.5 text-fg-subtle" />
      </p>
    );
  }
  const shown = shownCount(ms, T.thinkStart + 200, T.stepEvery, STEPS.length);
  return (
    <div className="flex flex-col gap-2">
      <p className="flex h-6 items-center gap-2 text-body">
        <ThinkingOrb state="searching" size={20} decorative paused={paused} />
        <span className="sl-shimmer">Thinking…</span>
      </p>
      <ol className="ml-[9px] flex flex-col gap-1.5 border-l border-border pl-3.5">
        {STEPS.slice(0, shown).map((s, i) => {
          const complete = i < shown - 1;
          return (
            <li key={s.label} className="flex h-5 animate-in items-center gap-2 text-body text-fg duration-300 fade-in slide-in-from-bottom-1">
              {complete ? (
                <Check className="size-3.5 animate-in text-fg-subtle zoom-in-50" strokeWidth={2.25} />
              ) : (
                <span className="size-3.5 animate-spin rounded-full border border-border-strong border-t-brand" />
              )}
              {s.label}
              {s.aside ? <span className="text-caption text-fg-subtle">{s.aside}</span> : null}
              {s.lock ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-success-subtle px-1.5 text-[10.5px] font-medium text-success ring-1 ring-success-border">
                  <Lock className="size-2.5" />
                  ACL
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/** Beat 4–5 · Answer and verify: tokens stream in, badges pop, then [2] is hovered and clicked. */
function Answer({ ms, wide }: { ms: number; wide: boolean }) {
  const shown = ms < 0 ? TOKENS.length : Math.max(0, Math.min(TOKENS.length, Math.floor((ms - T.streamStart) / T.perToken)));
  const streaming = shown < TOKENS.length && ms >= 0;
  const hovering = reached(ms, T.cardOpen);
  // Clicking [2] opens the sources panel, which only the wide layout has room for.
  const opened = wide && reached(ms, T.panelOpen);

  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex h-6 animate-in items-center gap-2 duration-300 fade-in">
        <span className="flex -space-x-1.5">
          {CITATIONS.map((c, i) => (
            <span key={c.n} className="animate-in rounded-md ring-2 ring-bg duration-300 fade-in slide-in-from-left-2" style={{ animationDelay: `${i * 90}ms` }}>
              <LogoTile connector={c.connector} size={20} />
            </span>
          ))}
        </span>
        <span className="text-caption text-fg-muted">3 sources · 1 skipped</span>
      </div>

      <div className="text-[15px] leading-7 text-fg-body">
        {TOKENS.slice(0, shown).map((t, i) => {
          if (t.kind === "cite") {
            const c = CITATIONS[t.n - 1]!;
            return <Badge key={i} citation={c} hovered={hovering && t.n === 2} active={opened && t.n === 2} />;
          }
          const space = t.kind === "punct" || i === 0 ? "" : " ";
          if (t.kind === "bold")
            return (
              <span key={i}>
                {space}
                <strong className="font-semibold text-fg">{t.text}</strong>
              </span>
            );
          return (
            <span key={i} className="animate-in duration-200 fade-in">
              {space}
              {t.text}
            </span>
          );
        })}
        {streaming ? <span className="sl-caret" /> : null}
      </div>

      <div className={cn("flex flex-wrap gap-1.5 transition-opacity duration-300", reached(ms, T.chipsIn) ? "opacity-100" : "opacity-0")}>
        {CITATIONS.map((c, i) => (
          <span
            key={c.n}
            className={cn(
              "inline-flex h-7 items-center gap-1.5 rounded-md border bg-bg pr-2.5 pl-1 text-caption text-fg transition-colors duration-200",
              opened && c.n === 2 ? "border-brand-border bg-brand-subtle" : "border-border",
              reached(ms, T.chipsIn) && "sl-pop",
            )}
            style={{ animationDelay: `${i * 60}ms` }}
          >
            <span className="inline-flex size-[22px] items-center justify-center rounded-sm bg-muted text-[11px] font-semibold text-fg-muted tabular-nums">{c.n}</span>
            <ConnectorIcon connector={c.connector} className="size-3.5" />
            {c.title}
          </span>
        ))}
      </div>

      <div className={cn("flex items-center gap-3 text-fg-subtle transition-opacity duration-300", reached(ms, T.chipsIn + 300) ? "opacity-100" : "opacity-0")}>
        <Copy className="size-3.5" />
        <RotateCcw className="size-3.5" />
        <ThumbsUp className="size-3.5" />
        <ThumbsDown className="size-3.5" />
        <span className="ml-3 flex items-center gap-1.5 text-caption text-fg-muted">
          <CornerDownRight className="size-3" />
          Which customers are affected?
        </span>
      </div>
    </div>
  );
}

/** An [n] badge as the real chat draws it; [2] grows its hover card in the verify beat. */
function Badge({ citation, hovered, active }: { citation: Citation; hovered: boolean; active: boolean }) {
  return (
    <span className="relative inline-block">
      <span
        data-demo-target={`cite-${citation.n}`}
        className={cn(
          "sl-pop relative -top-px mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-xs px-1 align-middle text-[11px] leading-none font-semibold text-white tabular-nums transition-[background-color,box-shadow] duration-200",
          hovered || active ? "bg-brand-strong shadow-[0_0_0_3px_var(--sl-accent-subtle)]" : "bg-brand",
        )}
      >
        {citation.n}
      </span>
      {hovered && !active ? <HoverCard citation={citation} /> : null}
    </span>
  );
}

/**
 * The citation hover card (UI_DESIGN §3.10): 2 px accent bar, source, the quoted passage with a
 * sweeping highlight. Nudged left when it would run off the column's right edge.
 */
function HoverCard({ citation }: { citation: Citation }) {
  const ref = useRef<HTMLDivElement>(null);
  const [shift, setShift] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    const column = el?.closest("[data-demo-column]");
    if (!el || !column) return;
    const scale = el.getBoundingClientRect().width / el.offsetWidth || 1;
    const overflow = (el.getBoundingClientRect().right - column.getBoundingClientRect().right) / scale + 16;
    setShift(overflow > 0 ? overflow : 0);
  }, []);
  return (
    <div
      ref={ref}
      className="absolute top-[calc(100%+8px)] left-[-12px] z-20 w-[320px] origin-top-left animate-in rounded-xl border border-border bg-bg text-left shadow-lg duration-200 fade-in zoom-in-[0.96]"
      style={{ translate: `${-shift}px 0` }}
    >
      <div className="flex items-start gap-2 px-3.5 pt-3">
        <ConnectorIcon connector={citation.connector} className="mt-0.5 size-4 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="truncate text-ui font-medium text-fg">{citation.title}</p>
          <p className="truncate text-caption text-fg-subtle">{citation.meta}</p>
        </div>
      </div>
      <blockquote className="mx-3.5 mt-2 border-l-2 border-brand bg-brand-subtle px-2.5 py-1.5 text-body leading-5 font-normal text-fg-body">
        {citation.before}
        <mark className="sl-sweep rounded-xs bg-transparent text-fg [animation-delay:250ms]">{citation.quote}</mark>
        {citation.after}
      </blockquote>
      <p className="flex items-center gap-1.5 px-3.5 py-2.5 text-caption text-fg-subtle">
        <FileText className="size-3" />
        Click to open the source
      </p>
    </div>
  );
}
