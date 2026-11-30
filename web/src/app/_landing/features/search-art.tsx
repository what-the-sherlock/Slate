import { Check, Search } from "lucide-react";
import { ConnectorIcon } from "@/components/brand";
import { cn } from "@/lib/utils";
import { Surface } from "./card";

export const SEARCH_TOTAL = 9_000;
/** The moment shown under reduced motion: the passage lifted out of the dimmed page. */
export const SEARCH_FREEZE = 6_000;

const QUERY = "annual plan refund window";

export const BEATS = {
  typeStart: 100,
  perChar: 28,
  scanStart: 900,
  scanEnd: 2_100,
  meaning: 2_300,
  both: 3_500,
  lift: 4_400,
  sweep: 5_100,
  fadeOut: 8_300,
} as const;

/** A run of text; `kw` runs are keyword hits (they share the query's words). */
type Run = { text: string; kw?: boolean };
/** A sentence; `meaning` sentences say what the query means in other words. */
type Sentence = { runs: Run[]; meaning?: boolean };

/** The page: four short paragraphs. Paragraph 2 has keyword and meaning hits, so it's the answer. */
const PAGE: Sentence[][] = [
  [
    { runs: [{ text: "Refunds apply to every Acme subscription. Monthly " }, { text: "plans", kw: true }, { text: " can be cancelled at any time." }] },
    { runs: [{ text: "The current month is not refunded." }] },
  ],
  [{ runs: [{ text: "Anyone who paid for a full year and changes their mind early is owed their money back." }], meaning: true }],
  [
    { runs: [{ text: "Annual plans", kw: true }, { text: " have a 14-day " }, { text: "refund window", kw: true }, { text: ", starting on the purchase date." }] },
    { runs: [{ text: "Customers who pay yearly get their money back within two weeks." }], meaning: true },
  ],
  [{ runs: [{ text: "Partial " }, { text: "refunds", kw: true }, { text: " are not offered after the " }, { text: "window", kw: true }, { text: " closes; credit may apply to the next " }, { text: "plan", kw: true }, { text: "." }] }],
];
export const ANSWER = 2;

/** Has the scan beam passed paragraph `p` yet? */
function scanned(ms: number, p: number): boolean {
  const at = BEATS.scanStart + ((p + 0.6) / PAGE.length) * (BEATS.scanEnd - BEATS.scanStart);
  return ms >= at;
}

/**
 * Hybrid search: "finds the exact passage, not just the page". A beam scans a document page:
 * keyword hits light up as words, then meaning hits as whole sentences in a softer tint. The
 * paragraph that has both is ringed while the rest of the page dims, then it lifts out of the
 * page as the result, labelled with where it came from. Keyword + meaning, ranked together,
 * pick out a passage, which is the point.
 */
export function SearchArt({ ms }: { ms: number }) {
  const now = ms < 0 ? SEARCH_FREEZE : ms;
  const typed = QUERY.slice(0, Math.max(0, Math.floor((now - BEATS.typeStart) / BEATS.perChar)));
  const typing = ms >= 0 && typed.length < QUERY.length;
  const beam = (now - BEATS.scanStart) / (BEATS.scanEnd - BEATS.scanStart);
  const meaning = now >= BEATS.meaning;
  const both = now >= BEATS.both;
  const lifted = now >= BEATS.lift;
  const fading = now >= BEATS.fadeOut;

  return (
    <div className={cn("flex h-full flex-col gap-3 transition-opacity duration-500", fading && "opacity-0")}>
      <Surface className="flex h-11 shrink-0 items-center gap-2 px-3.5">
        <Search className="size-4 text-fg-subtle" />
        <span className="text-body text-fg">{typed}</span>
        {typing ? <span className="sl-caret bg-brand!" /> : null}
        <span className="ml-auto rounded-md bg-muted px-1.5 font-mono text-[10.5px] text-fg-subtle">↵</span>
      </Surface>

      <Surface className="relative flex min-h-0 flex-1 flex-col">
        <div className="flex h-9 shrink-0 items-center gap-2 border-b border-border px-3.5">
          <ConnectorIcon connector="google_drive" className="size-3.5" />
          <span className="text-caption font-medium text-fg">Refund Policy v3</span>
          <span className="ml-auto text-[10.5px] text-fg-subtle">page 2 of 6</span>
        </div>

        <div className="relative min-h-0 flex-1 overflow-hidden px-3.5 py-3">
          {/* The scan beam, sweeping down once. */}
          {beam > -0.1 && beam < 1.1 ? (
            <div
              className="pointer-events-none absolute inset-x-0 h-12 bg-[linear-gradient(180deg,transparent,var(--sl-accent-subtle)_55%,transparent)] opacity-80"
              style={{ top: `calc(${Math.min(1, Math.max(0, beam)) * 100}% - 24px)` }}
            />
          ) : null}

          <div className="relative flex flex-col gap-2.5">
            {PAGE.map((para, p) => {
              const isAnswer = p === ANSWER;
              const up = isAnswer && lifted;
              return (
                <div
                  key={p}
                  className={cn(
                    "relative rounded-lg text-[12px] leading-[18px] text-fg-muted transition-[opacity,translate,scale,box-shadow,background-color] duration-500",
                    both && !isAnswer && "opacity-35",
                    isAnswer && both && "-mx-1.5 bg-bg px-1.5 py-1 shadow-[0_0_0_1.5px_var(--sl-accent),0_0_0_5px_var(--sl-accent-subtle)]",
                    up && "z-10 shadow-[0_0_0_1.5px_var(--sl-accent),0_0_0_5px_var(--sl-accent-subtle),0_18px_36px_-14px_rgb(16_24_90/0.45)]",
                  )}
                  style={{ translate: up ? "0 -6px" : "0 0", scale: up ? "1.02" : "1", transitionTimingFunction: "cubic-bezier(.34,1.4,.64,1)" }}
                >
                  {up ? (
                    <div className="mb-1 flex flex-wrap items-center gap-1">
                      <Pill strong>#1</Pill>
                      <Pill>Passage 3 of 41</Pill>
                      <Pill check>keyword</Pill>
                      <Pill check>meaning</Pill>
                    </div>
                  ) : null}
                  {para.map((s, si) => (
                    <span
                      key={si}
                      className={cn(
                        "rounded-xs transition-[background-color,color] duration-500 box-decoration-clone",
                        s.meaning && meaning && "bg-[color-mix(in_oklab,var(--sl-accent-subtle)_85%,white)] text-fg-body",
                        up && s.meaning && "sl-sweep text-fg",
                      )}
                    >
                      {s.runs.map((r, ri) =>
                        r.kw ? (
                          <mark
                            key={ri}
                            className={cn(
                              "rounded-xs px-px transition-[background-color,color] duration-300",
                              scanned(now, p) ? "bg-mark text-fg" : "bg-transparent text-inherit",
                            )}
                          >
                            {r.text}
                          </mark>
                        ) : (
                          <span key={ri}>{r.text}</span>
                        ),
                      )}{" "}
                    </span>
                  ))}
                </div>
              );
            })}
          </div>
        </div>

        <div className="flex h-8 shrink-0 items-center gap-3 border-t border-border px-3.5 text-[10.5px] text-fg-subtle">
          <span className="flex items-center gap-1">
            <span className="h-2.5 w-3 rounded-[2px] bg-mark" /> keyword
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2.5 w-3 rounded-[2px] bg-[var(--sl-accent-subtle)]" /> meaning
          </span>
          <span className="flex items-center gap-1">
            <span className="h-2.5 w-3 rounded-[2px] ring-[1.5px] ring-brand" /> both: the answer
          </span>
        </div>
      </Surface>
    </div>
  );
}

function Pill({ children, strong = false, check = false }: { children: string; strong?: boolean; check?: boolean }) {
  return (
    <span
      className={cn(
        "sl-pop inline-flex h-[18px] items-center gap-0.5 rounded-full px-1.5 text-[10px] font-medium",
        strong ? "bg-brand text-white" : "bg-brand-subtle text-brand-strong",
      )}
    >
      {check ? <Check className="size-2.5" strokeWidth={3} /> : null}
      {children}
    </span>
  );
}
