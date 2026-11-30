import { ConnectorIcon } from "@/components/brand";
import { cn } from "@/lib/utils";
import { Surface } from "./card";

export const CITED_TOTAL = 9_000;

const SOURCES = [
  { n: 1, connector: "google_drive", title: "Refund Policy v3", quote: "annual subscriptions may be refunded within 14 days" },
  { n: 2, connector: "slack", title: "#support · Maya R.", quote: "from 1 March, annual plans get a 14-day refund window" },
  { n: 3, connector: "gmail", title: "Re: macro R-12", quote: "Updated macro R-12 to quote the 14-day window" },
] as const;

const SENTENCES = ["Annual plans now have a 14-day refund window.", "Support was told on 26 February.", "The refund macro quotes it too."];

const FIRST = 600;
const EACH = 2_700;

/** Which citation is open: 1, 2 or 3 in turn (2 in the finished frame); 0 before the first. */
function activeAt(ms: number): number {
  if (ms < 0) return 2;
  if (ms < FIRST) return 0;
  return Math.min(3, Math.floor((ms - FIRST) / EACH) + 1);
}

/**
 * Cited answers: "you can check in one click". Every sentence ends in a numbered badge; in turn,
 * each badge lights up and the passage it points to rises under the answer with the quoted words
 * highlighted. Badge and card share a number and colour, so the link reads at a glance.
 */
export function CitedArt({ ms }: { ms: number }) {
  const active = activeAt(ms);
  const fading = ms >= CITED_TOTAL - 450;
  const source = SOURCES[active - 1];

  return (
    <div className={cn("flex h-full flex-col gap-3 transition-opacity duration-300", fading && "opacity-0")}>
      <Surface className="p-4">
        <div className="text-body leading-[22px] text-fg-body">
          {SENTENCES.map((s, i) => (
            <span key={s} className={cn("transition-colors duration-300", active === i + 1 ? "text-fg" : active ? "text-fg-subtle" : "")}>
              {s}
              <span
                className={cn(
                  "relative -top-px mx-1 inline-flex h-4 min-w-4 items-center justify-center rounded-xs px-1 align-middle text-[11px] leading-none font-semibold text-white tabular-nums transition-[background-color,box-shadow,transform] duration-300",
                  active === i + 1 ? "scale-110 bg-brand-strong shadow-[0_0_0_3px_var(--sl-accent-subtle)]" : "bg-brand",
                )}
              >
                {i + 1}
              </span>{" "}
            </span>
          ))}
        </div>
      </Surface>

      {/* A short stem joins the answer to the passage, like a hover card's anchor. */}
      <div className="flex justify-center">
        <span className={cn("h-4 w-px bg-brand-border transition-opacity duration-300", source ? "opacity-100" : "opacity-0")} />
      </div>

      {source ? (
        <Surface key={source.n} className="animate-in overflow-hidden duration-300 ease-out fade-in slide-in-from-bottom-3">
          <div className="flex items-center gap-2 border-b border-border px-3.5 py-2.5">
            <span className="inline-flex size-[18px] items-center justify-center rounded-xs bg-brand text-[10.5px] font-semibold text-white">{source.n}</span>
            <ConnectorIcon connector={source.connector} className="size-3.5" />
            <span className="text-caption font-medium text-fg">{source.title}</span>
          </div>
          <blockquote className="m-3.5 border-l-2 border-brand bg-brand-subtle px-2.5 py-2 text-caption leading-[18px] text-fg-body">
            …<mark className="sl-sweep rounded-xs bg-transparent text-fg [animation-delay:200ms]">{source.quote}</mark>…
          </blockquote>
        </Surface>
      ) : null}
    </div>
  );
}
