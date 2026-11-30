import { Calendar, Check, Layers, User } from "lucide-react";
import { ConnectorIcon } from "@/components/brand";
import { cn } from "@/lib/utils";
import { on, Surface } from "./card";

export const FILTERS_TOTAL = 7_000;

type Row = { connector: string; title: string; who: string; when: string; recent: boolean };

const ROWS: Row[] = [
  { connector: "slack", title: "#support · refund window", who: "Maya", when: "3d", recent: true },
  { connector: "slack", title: "#billing · annual plans", who: "Leo", when: "1w", recent: true },
  { connector: "gmail", title: "Re: refund request", who: "Maya", when: "2d", recent: true },
  { connector: "slack", title: "#support · old policy", who: "Maya", when: "4mo", recent: false },
  { connector: "google_drive", title: "Refund Policy v3", who: "Priya", when: "1mo", recent: false },
  { connector: "slack", title: "#general · pricing", who: "Priya", when: "6mo", recent: false },
  { connector: "github", title: "docs/billing.md", who: "Leo", when: "2mo", recent: false },
];

const CHIPS = [
  { icon: Layers, label: "Slack", test: (r: Row) => r.connector === "slack" },
  { icon: Calendar, label: "Last 30 days", test: (r: Row) => r.recent },
  { icon: User, label: "From Maya", test: (r: Row) => r.who === "Maya" },
] as const;

const CHIP_START = 1_100;
const CHIP_EVERY = 1_500;

/**
 * Filters: "for when you know where to look". Source, date and sender chips switch on one at a
 * time; rows that don't match fold away and the count ticks down to the one thread you wanted.
 */
export function FiltersArt({ ms }: { ms: number }) {
  const active = CHIPS.filter((_, i) => on(ms, CHIP_START + i * CHIP_EVERY)).length;
  const visible = ROWS.map((r) => CHIPS.slice(0, active).every((c) => c.test(r)));
  const count = visible.filter(Boolean).length;
  const done = active === CHIPS.length;
  const fading = ms >= FILTERS_TOTAL - 450;

  return (
    <div className={cn("flex h-full flex-col gap-3 transition-opacity duration-300", fading && "opacity-0")}>
      <div className="flex flex-wrap gap-1.5">
        {CHIPS.map((c, i) => {
          const isOn = i < active;
          const Icon = c.icon;
          return (
            <span
              key={c.label}
              className={cn(
                "inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-caption ring-1 transition-[background-color,color,box-shadow,transform] duration-300",
                isOn ? "bg-fg text-white ring-fg" : "bg-bg text-fg-muted ring-border",
                ms >= 0 && ms >= CHIP_START + i * CHIP_EVERY && ms < CHIP_START + i * CHIP_EVERY + 160 && "scale-95",
              )}
            >
              {isOn ? <Check className="size-3" strokeWidth={2.5} /> : <Icon className="size-3" />}
              {c.label}
            </span>
          );
        })}
      </div>

      <Surface className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <p className="flex h-9 shrink-0 items-center border-b border-border px-3 text-caption text-fg-muted">
          <span key={count} className="mr-1 inline-block animate-in font-semibold text-fg tabular-nums duration-200 fade-in slide-in-from-bottom-1">
            {count}
          </span>
          {count === 1 ? "result" : "results"}
        </p>
        <ul className="flex flex-col px-1.5 py-1">
          {ROWS.map((r, i) => (
            <li
              key={r.title}
              className={cn(
                "grid transition-[grid-template-rows,opacity] duration-500 ease-[cubic-bezier(.44,0,.56,1)]",
                visible[i] ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
              )}
            >
              <div className="overflow-hidden">
                <div
                  className={cn(
                    "my-0.5 flex h-8 items-center gap-2 rounded-md px-1.5 transition-colors duration-300",
                    done && visible[i] && "bg-brand-subtle ring-1 ring-brand-border",
                  )}
                >
                  <ConnectorIcon connector={r.connector} className="size-3.5 shrink-0" />
                  <span className="min-w-0 flex-1 truncate text-caption text-fg">{r.title}</span>
                  <span className="text-[11px] text-fg-subtle">{r.who}</span>
                  <span className="w-7 text-right text-[11px] text-fg-subtle tabular-nums">{r.when}</span>
                </div>
              </div>
            </li>
          ))}
        </ul>
      </Surface>
    </div>
  );
}
