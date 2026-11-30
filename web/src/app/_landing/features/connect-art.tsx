import { FileText } from "lucide-react";
import { LogoTile } from "@/components/brand";
import { cn } from "@/lib/utils";
import { Surface } from "./card";

export const CONNECT_TOTAL = 8_000;
/** The moment shown under reduced motion: one document fetching, one splitting, passages just landed. */
export const CONNECT_FREEZE = 4_700;

type Doc = { connector: string; title: string; meta: string; passages: [string, string, string] };

export const DOCS: readonly Doc[] = [
  { connector: "google_drive", title: "Refund Policy v3", meta: "Doc · 6 pages", passages: ["Annual plans: 14-day refund", "Monthly plans: no refund", "Credits after the window"] },
  { connector: "slack", title: "#support thread", meta: "Thread · 18 replies", passages: ["Heads up: new refund window", "Macro R-12 is updated", "Pinning the policy here"] },
  { connector: "gmail", title: "Re: macro R-12", meta: "Email · 4 messages", passages: ["Updated macro to say 14 days", "Applies to annual plans", "Live from 1 March"] },
  { connector: "github", title: "docs/billing.md", meta: "Markdown · 212 lines", passages: ["Billing cycles explained", "Proration on upgrades", "Refund API endpoint"] },
  { connector: "notion", title: "Support playbook", meta: "Page · 9 sections", passages: ["Escalating a refund", "Tone for billing replies", "When to offer credit"] },
  { connector: "upload", title: "Handbook.pdf", meta: "PDF · 42 pages", passages: ["Customer promises", "Who approves refunds", "Exceptions process"] },
];

const GAP = CONNECT_TOTAL / DOCS.length;
// One document's journey, in ms from when it appears.
const ENTER = 500;
const MOVE = 1_100;
const SPLIT = 1_600;
const STRIP_GO = 2_100;
const STRIP_EVERY = 90;
const STRIP_TRAVEL = 450;
const DONE = STRIP_GO + 2 * STRIP_EVERY + STRIP_TRAVEL;
const ROWS = 6;
const ROW_H = 30;

// Column edges, as % of the art's width: Fetch | Split | Index.
const FETCH_X = 0;
const SPLIT_X = 35;
const INDEX_X = 61;

const ease = (p: number) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);
const clamp01 = (p: number) => Math.min(1, Math.max(0, p));
const lerp = (a: number, b: number, p: number) => a + (b - a) * p;

/** Where document `i` is in its journey at `ms`. Periodic: journey(ms) === journey(ms + TOTAL). */
export function journey(ms: number, i: number): number {
  return (((ms - i * GAP) % CONNECT_TOTAL) + CONNECT_TOTAL) % CONNECT_TOTAL;
}

/** The pipeline stage of document `i` at `ms`, for tests and the stage highlights. */
export function stageOf(ms: number, i: number): "fetch" | "split" | "index" | "done" {
  const t = journey(ms, i);
  if (t < MOVE + 250) return "fetch";
  if (t < STRIP_GO + 2 * STRIP_EVERY) return "split";
  if (t < DONE) return "index";
  return "done";
}

/** The newest passages in the index at `ms`, newest first, with how long ago each landed. */
export function recentPassages(ms: number): { id: string; doc: Doc; text: string; age: number }[] {
  const all = DOCS.flatMap((doc, i) =>
    doc.passages.map((text, k) => {
      const landed = i * GAP + STRIP_GO + k * STRIP_EVERY + STRIP_TRAVEL;
      const age = (((ms - landed) % CONNECT_TOTAL) + CONNECT_TOTAL) % CONNECT_TOTAL;
      return { id: `${i}-${k}`, doc, text, age };
    }),
  );
  return all.sort((a, b) => a.age - b.age).slice(0, ROWS + 1);
}

/**
 * Connect: "and Slate reads every page, thread and inbox", as an ingestion pipeline. Documents
 * arrive from their sources (Fetch), break into passages (Split, i.e. chunking) and the passages
 * stack into the index, newest first (Index). It is a conveyor rather than a sequence: six
 * documents are staggered evenly around the loop and each one's position is a pure function of
 * time modulo the loop, so the strip is always busy and the wrap is invisible.
 */
export function ConnectArt({ ms }: { ms: number }) {
  const now = ms < 0 ? CONNECT_FREEZE : ms;
  const busy = { fetch: false, split: false };
  DOCS.forEach((_, i) => {
    const s = stageOf(now, i);
    if (s === "fetch") busy.fetch = true;
    if (s === "split") busy.split = true;
  });

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="relative flex h-5 shrink-0 text-[11px] font-medium tracking-wide text-fg-subtle uppercase">
        <Stage n={1} label="Fetch" left={FETCH_X} live={busy.fetch} />
        <Stage n={2} label="Split" left={SPLIT_X} live={busy.split} />
        <Stage n={3} label="Index" left={INDEX_X} live />
      </div>

      <div className="relative min-h-0 flex-1">
        {/* The conveyor: a dashed track whose dashes flow toward the index. */}
        <svg className="absolute inset-x-0 top-1/2 h-px w-full -translate-y-1/2 overflow-visible" preserveAspectRatio="none">
          <line x1="0" y1="0" x2="100%" y2="0" stroke="var(--sl-border-strong)" strokeWidth="1.5" strokeDasharray="4 6" className="sl-flow" />
        </svg>

        {DOCS.map((doc, i) => (
          <InFlight key={doc.title} doc={doc} t={journey(now, i)} lane={i % 2} />
        ))}

        <IndexPanel now={now} />
      </div>
    </div>
  );
}

function Stage({ n, label, left, live }: { n: number; label: string; left: number; live: boolean }) {
  return (
    <span className="absolute flex items-center gap-1.5" style={{ left: `${left}%` }}>
      <span className={cn("inline-flex size-4 items-center justify-center rounded-full font-mono text-[9.5px] transition-colors duration-300", live ? "bg-brand text-white" : "bg-muted text-fg-subtle")}>{n}</span>
      {label}
    </span>
  );
}

/** One document on its way: a card through Fetch, then three passage strips through Split. */
function InFlight({ doc, t, lane }: { doc: Doc; t: number; lane: number }) {
  if (t >= DONE) return null;
  if (t < SPLIT) {
    // Slide in from the left, hold while fetching, then glide into Split.
    const enter = ease(clamp01(t / ENTER));
    const move = ease(clamp01((t - MOVE) / (SPLIT - MOVE)));
    const x = t < MOVE ? lerp(-12, FETCH_X, enter) : lerp(FETCH_X, SPLIT_X - 2, move);
    const y = lerp(lane ? 58 : 18, 32, move);
    const fetching = t >= ENTER && t < MOVE;
    return (
      <div
        className="absolute w-[30%] rounded-lg border border-border bg-bg p-2 shadow-[0_6px_18px_-10px_rgb(16_24_90/0.35)]"
        style={{ left: `${x}%`, top: `${y}%`, opacity: Math.min(enter * 1.4, 1 - move * 0.2), scale: lerp(1, 0.92, move), transition: "left 60ms linear, top 60ms linear" }}
      >
        <div className="flex items-center gap-1.5">
          <LogoTile connector={doc.connector} size={18} className="rounded-[5px]" />
          <span className="min-w-0 truncate text-caption font-medium text-fg">{doc.title}</span>
        </div>
        <div className="mt-1.5 flex items-center gap-1 text-[10.5px] text-fg-subtle">
          <FileText className="size-2.5" />
          {fetching ? <span className="sl-shimmer">fetching…</span> : doc.meta}
        </div>
      </div>
    );
  }
  // Split: the card peels into its passages, which then slide on into the index one by one.
  return (
    <>
      {doc.passages.map((text, k) => {
        const born = SPLIT + k * 70;
        const appear = clamp01((t - born) / 220);
        const go = ease(clamp01((t - STRIP_GO - k * STRIP_EVERY) / STRIP_TRAVEL));
        const x = lerp(SPLIT_X - 1, INDEX_X + 4, go);
        return (
          <div
            key={text}
            className="absolute flex h-6 w-[24%] items-center gap-1 rounded-md border border-brand-border bg-bg px-1.5 shadow-xs"
            style={{
              left: `${x}%`,
              top: `calc(${26 + k * 13}% + ${(1 - appear) * -8}px)`,
              opacity: appear * (1 - go * go),
              transition: "left 60ms linear",
            }}
          >
            <LogoTile connector={doc.connector} size={12} className="border-0 bg-transparent" />
            <span className="min-w-0 truncate text-[10.5px] text-fg">{text}</span>
          </div>
        );
      })}
    </>
  );
}

/** The index: a live total and the newest passages, newest on top, pushing older ones down. */
function IndexPanel({ now }: { now: number }) {
  const rows = recentPassages(now);
  return (
    <Surface className="absolute inset-y-0 right-0 left-[61%] z-10 flex flex-col overflow-hidden p-3">
      <div className="flex items-center gap-2">
        <span className="sl-pulse" />
        <span className="text-[18px] font-semibold tracking-[-0.02em] text-fg tabular-nums">12,480</span>
        <span className="text-caption text-fg-muted">passages</span>
      </div>
      <p className="mt-0.5 text-[10.5px] text-fg-subtle">searchable, from every source</p>
      <div className="relative mt-2.5 min-h-0 flex-1">
        {rows.map((r, rank) => (
          <div
            key={r.id}
            className={cn("absolute inset-x-0 flex h-[26px] animate-in items-center duration-300 fade-in gap-1.5 rounded-md px-1.5", r.age < 400 ? "bg-brand-subtle ring-1 ring-brand-border" : "bg-subtle")}
            style={{
              translate: `0 ${rank * ROW_H}px`,
              opacity: rank >= ROWS ? 0 : 1,
              transition: "translate 380ms cubic-bezier(.44,0,.56,1), opacity 300ms, background-color 400ms",
            }}
          >
            <LogoTile connector={r.doc.connector} size={14} className="border-0 bg-transparent" />
            <span className="min-w-0 truncate text-[10.5px] text-fg">{r.text}</span>
          </div>
        ))}
      </div>
    </Surface>
  );
}
