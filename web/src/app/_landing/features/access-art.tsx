import { Database, Lock } from "lucide-react";
import { ConnectorIcon } from "@/components/brand";
import { cn } from "@/lib/utils";
import { Surface } from "./card";

export const ACCESS_TOTAL = 8_000;

const PEOPLE = [
  { initials: "AD", name: "Ada", team: "Support" },
  { initials: "BN", name: "Ben", team: "Finance" },
] as const;

const SOURCES = [
  { connector: "google_drive", title: "Refund Policy v3", finance: false },
  { connector: "slack", title: "#support thread", finance: false },
  { connector: "googlesheets", title: "Q3 refunds.xlsx", finance: true },
] as const;

/**
 * Permissions: "by design". The same question, asked by two people. A sliding switch flips
 * between them every four seconds, and the sources change with it: Finance's sheet is there for
 * Ben, and locked and skipped for Ada. The check happens inside the search query (ACLs in SQL),
 * which the caption says plainly. Finished frame: Ada's view, with the lock.
 */
export function AccessArt({ ms }: { ms: number }) {
  const who = ms >= 0 && ms % ACCESS_TOTAL >= ACCESS_TOTAL / 2 ? 1 : 0;
  const person = PEOPLE[who]!;
  const used = SOURCES.filter((s) => !s.finance || who === 1).length;

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="relative grid h-9 shrink-0 grid-cols-2 rounded-full bg-bg p-1 ring-1 ring-border">
        <span
          className="absolute inset-y-1 left-1 w-[calc(50%-4px)] rounded-full bg-fg transition-transform duration-500 ease-[cubic-bezier(.34,1.3,.64,1)]"
          style={{ transform: who ? "translateX(100%)" : "none" }}
        />
        {PEOPLE.map((p, i) => (
          <span key={p.name} className={cn("relative z-10 flex items-center justify-center gap-1.5 text-caption transition-colors duration-300", who === i ? "text-white" : "text-fg-muted")}>
            <span className={cn("inline-flex size-5 items-center justify-center rounded-full text-[9px] font-semibold", who === i ? "bg-white/20" : "bg-muted")}>{p.initials}</span>
            {p.name} · {p.team}
          </span>
        ))}
      </div>

      <p className="ml-auto max-w-[90%] rounded-2xl rounded-br-md bg-muted px-3 py-2 text-caption text-fg">What changed in refunds this quarter?</p>

      <Surface key={who} className="flex animate-in flex-col overflow-hidden duration-300 fade-in">
        <p className="flex h-9 items-center justify-between border-b border-border px-3.5 text-caption text-fg-muted">
          <span>
            Sources for <span className="font-medium text-fg">{person.name}</span>
          </span>
          <span className="tabular-nums">
            {used} used{used < SOURCES.length ? " · 1 skipped" : ""}
          </span>
        </p>
        <ul className="flex flex-col p-1.5">
          {SOURCES.map((s, i) => {
            const locked = s.finance && who === 0;
            return (
              <li
                key={s.title}
                className={cn("flex h-8 animate-in items-center gap-2 rounded-md px-2 duration-300 fade-in slide-in-from-bottom-1 fill-mode-both", locked && "opacity-60")}
                style={{ animationDelay: `${i * 70}ms` }}
              >
                {locked ? <Lock className="sl-wiggle size-3.5 shrink-0 text-fg-muted" /> : <ConnectorIcon connector={s.connector} className="size-3.5 shrink-0" />}
                <span className={cn("min-w-0 flex-1 truncate text-caption", locked ? "text-fg-muted line-through decoration-fg-subtle/60" : "text-fg")}>{s.title}</span>
                {locked ? (
                  <span className="text-[10.5px] text-fg-subtle">No access</span>
                ) : s.finance ? (
                  <span className="rounded-full bg-success-subtle px-1.5 text-[10.5px] font-medium text-success">Finance</span>
                ) : null}
              </li>
            );
          })}
        </ul>
      </Surface>

      <p className="mt-auto flex items-center gap-1.5 text-caption text-fg-muted">
        <Database className="size-3.5 text-fg-subtle" />
        Checked inside the search query, not after.
      </p>
    </div>
  );
}
