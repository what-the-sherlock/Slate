import { Check, Database, Lock, MessageSquare, Plus, Search } from "lucide-react";
import { LogoMark, LogoTile } from "@/components/brand";
import { cn } from "@/lib/utils";
import { SOURCES } from "./script";
import { between, reached, rowAt, T } from "./timeline";

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

/**
 * Beat 1 · Connect: the app's sidebar. Sources is empty until the onboarding card folds into it
 * (connect-scene.tsx); then the rows appear one after another and sync.
 */
export function Sidebar({ ms }: { ms: number }) {
  const synced = SOURCES.filter((_, i) => reached(ms, rowAt(i) + T.syncFor)).length;
  const allSynced = rowAt(SOURCES.length - 1) + T.syncFor;
  return (
    <aside className="flex h-full w-[232px] shrink-0 flex-col border-r border-border bg-subtle px-3 py-3.5">
      <div className="flex items-center gap-2 px-1.5">
        <span
          className={cn(
            "inline-flex size-6 items-center justify-center rounded-md bg-brand text-white transition-shadow duration-500",
            between(ms, allSynced, allSynced + 700) ? "shadow-[0_0_0_6px_var(--sl-accent-subtle)]" : "shadow-none",
          )}
        >
          <LogoMark className="size-3.5" />
        </span>
        <span className="text-ui font-semibold text-fg">Acme</span>
        <span className="ml-auto inline-flex items-center gap-1 rounded-full bg-bg px-1.5 py-0.5 text-[10.5px] text-fg-muted ring-1 ring-border">
          <Lock className="size-2.5" />
          Private
        </span>
      </div>

      <div className="mt-4 flex h-8 items-center gap-2 rounded-md bg-bg px-2.5 text-body font-medium text-fg shadow-xs ring-1 ring-border">
        <Plus className="size-3.5 text-fg-muted" />
        New chat
      </div>

      <nav className="mt-3 flex flex-col gap-0.5 text-body">
        <NavItem icon={MessageSquare} label="Chat" active />
        <NavItem icon={Search} label="Search" />
        <NavItem icon={Database} label="Sources" />
      </nav>

      <div className="mt-5 flex items-center justify-between px-1.5">
        <span className="text-[11px] font-medium tracking-wide text-fg-subtle uppercase">Sources</span>
        <span key={synced} className="animate-in text-[11px] text-fg-subtle tabular-nums duration-200 fade-in slide-in-from-bottom-1">
          {synced} connected
        </span>
      </div>
      {/* The onboarding card folds into this list (connect-scene.tsx measures it). */}
      <ul data-demo-target="sources-list" className="mt-1.5 flex min-h-[168px] flex-col gap-0.5">
        {reached(ms, T.rowsIn) ? (
          SOURCES.map((s, i) => <SourceRow key={s.name} ms={ms} index={i} connector={s.connector} name={s.name} docs={s.docs} />)
        ) : (
          <li className="mx-1.5 mt-1 rounded-md border border-dashed border-border-strong/70 px-2.5 py-3 text-caption text-fg-subtle">No sources yet</li>
        )}
      </ul>

      <div className="mt-auto flex items-center gap-2 px-1.5">
        <span className="inline-flex size-6 items-center justify-center rounded-full bg-brand-subtle text-[10px] font-semibold text-brand">AL</span>
        <span className="text-body text-fg">Ada Lovelace</span>
      </div>
    </aside>
  );
}

function NavItem({ icon: Icon, label, active = false }: { icon: typeof Search; label: string; active?: boolean }) {
  return (
    <span className={cn("flex h-7 items-center gap-2 rounded-md px-2 text-fg-muted", active && "bg-muted font-medium text-fg")}>
      <Icon className="size-3.5" />
      {label}
    </span>
  );
}

function SourceRow({ ms, index, connector, name, docs }: { ms: number; index: number; connector: string; name: string; docs: number }) {
  const land = rowAt(index);
  if (!reached(ms, land)) return <li className="h-8" />;
  const done = reached(ms, land + T.syncFor);
  // The count eases up while it syncs, so the number itself shows the work happening.
  const p = ms < 0 ? 1 : Math.min(1, (ms - land) / T.syncFor);
  const count = Math.round(docs * (1 - Math.pow(1 - p, 3)));
  return (
    <li className="relative flex h-8 items-center gap-2 overflow-hidden rounded-md px-1.5">
      <span className="sl-pop inline-flex">
        <LogoTile connector={connector} size={20} />
      </span>
      <span className="min-w-0 flex-1 animate-in truncate text-body text-fg duration-300 fade-in slide-in-from-left-1">{name}</span>
      <span className="text-[11px] text-fg-subtle tabular-nums">{compact.format(count)}</span>
      {done ? <Check className="size-3 animate-in text-success zoom-in-50" strokeWidth={2.5} /> : <span className="size-3 animate-spin rounded-full border border-border-strong border-t-brand" />}
      {/* Sync progress: a hairline that fills, then fades once synced. */}
      <span
        aria-hidden="true"
        className={cn("absolute bottom-0.5 left-8 h-0.5 rounded-full bg-brand transition-[width,opacity] duration-100 ease-linear", done && "opacity-0 duration-300")}
        style={{ width: `calc((100% - 40px) * ${p})` }}
      />
    </li>
  );
}
