"use client";

import { ArrowRight, Check, Plus } from "lucide-react";
import { useLayoutEffect, useRef } from "react";
import { connectorName, LogoTile } from "@/components/brand";
import { cn } from "@/lib/utils";
import { reached, T, tileState, type TileState } from "./timeline";

/** Tile order: Drive first (the pointer clicks it), the rest connect in a cascade after it. */
export const CARD_TOOLS = ["google_drive", "slack", "gmail", "github", "upload"] as const;

/** How many tools are connected at `ms` (all of them in the finished frame). */
export function connectedCount(ms: number): number {
  return CARD_TOOLS.filter((_, i) => tileState(ms, i) === "connected").length;
}

/**
 * Beat 1 · Connect, as the product's own onboarding card: the pointer connects Google Drive,
 * the other tools connect in a cascade, Continue is clicked, and the card folds into the
 * sidebar's Sources list (or, on the narrow layout, the "sources connected" chip) while the
 * sidebar rows appear. The fold is FLIP-style: measure where the target is, then animate a
 * transform to it. The measurement is written straight to style (a DOM fact, as pointer.tsx).
 */
export function ConnectCard({ ms, wide }: { ms: number; wide: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const folding = reached(ms, T.foldStart);
  const count = connectedCount(ms);
  const ready = reached(ms, T.continueReady);
  const pressed = ms >= T.continueClick && ms < T.continueClick + 150;

  useLayoutEffect(() => {
    const card = ref.current;
    if (!card) return;
    if (!folding) {
      card.style.translate = "";
      return;
    }
    const canvas = card.closest("[data-demo-canvas]");
    const target = canvas?.querySelector(`[data-demo-target="${wide ? "sources-list" : "slot-chip"}"]`);
    if (!target) return;
    const scale = card.getBoundingClientRect().width / card.offsetWidth || 1;
    const c = card.getBoundingClientRect();
    const t = target.getBoundingClientRect();
    // Centre to centre, in unscaled canvas pixels.
    const dx = (t.left + t.width / 2 - (c.left + c.width / 2)) / scale;
    const dy = (t.top + t.height / 2 - (c.top + c.height / 2)) / scale;
    card.style.translate = `${dx}px ${dy}px`;
  }, [folding, wide]);

  return (
    <div
      ref={ref}
      className={cn(
        "mx-auto mt-6 w-full max-w-[440px] origin-center animate-in rounded-2xl border border-border bg-bg p-5 shadow-[0_12px_40px_-16px_rgb(16_24_90/0.35)] duration-500 ease-out fade-in slide-in-from-bottom-2",
        folding && "pointer-events-none",
      )}
      style={{
        scale: folding ? 0.22 : 1,
        opacity: folding ? 0 : 1,
        transition: `translate ${T.foldEnd - T.foldStart}ms cubic-bezier(.44,0,.56,1), scale ${T.foldEnd - T.foldStart}ms cubic-bezier(.44,0,.56,1), opacity ${T.foldEnd - T.foldStart}ms cubic-bezier(.7,0,.84,0)`,
      }}
    >
      <p className="text-[17px] font-semibold tracking-[-0.01em] text-fg">Connect your tools</p>
      <p className="mt-1 text-body text-fg-muted">Slate only reads what each account can already see.</p>

      <div className="mt-4 grid grid-cols-3 gap-2">
        {CARD_TOOLS.map((c, i) => (
          <Tile key={c} connector={c} state={tileState(ms, i)} target={i === 0 ? "tile-drive" : undefined} pressed={i === 0 && ms >= T.driveClick && ms < T.driveClick + 150} />
        ))}
        <div className="flex flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-border-strong/70 text-caption text-fg-subtle">
          <Plus className="size-4" />
          More
        </div>
      </div>

      <div className="mt-4 flex items-center justify-between">
        <span className="text-caption text-fg-muted">
          <span key={count} className="inline-block animate-in font-medium text-fg tabular-nums duration-200 fade-in slide-in-from-bottom-1">
            {count}
          </span>{" "}
          of {CARD_TOOLS.length} connected
        </span>
        <span
          data-demo-target="continue"
          className={cn(
            "inline-flex h-8 items-center gap-1.5 rounded-lg px-3.5 text-body font-medium transition-[background-color,color,transform,box-shadow] duration-300",
            ready ? "bg-brand text-white shadow-[0_6px_16px_-8px_rgb(48_80_240/0.9)]" : "bg-muted text-fg-subtle",
            pressed && "scale-[0.96]",
          )}
        >
          Continue
          <ArrowRight className="size-3.5" />
        </span>
      </div>
    </div>
  );
}

function Tile({ connector, state, target, pressed }: { connector: string; state: TileState; target?: string; pressed: boolean }) {
  return (
    <div
      data-demo-target={target}
      className={cn(
        "flex flex-col items-center gap-1.5 rounded-xl border px-2 pt-3 pb-2.5 transition-[border-color,background-color,transform] duration-200",
        state === "hover" ? "border-brand-border bg-brand-subtle/50" : state === "connected" ? "border-success-border" : "border-border",
        pressed && "scale-[0.97]",
      )}
    >
      <LogoTile connector={connector} size={28} className="rounded-lg" />
      <span className="text-caption font-medium text-fg">{connectorName(connector)}</span>
      <span className="flex h-5 items-center">
        {state === "connected" ? (
          <span className="sl-pop inline-flex items-center gap-1 rounded-full bg-success-subtle px-2 text-[10.5px] font-medium text-success">
            <Check className="size-2.5" strokeWidth={3} />
            Connected
          </span>
        ) : state === "connecting" ? (
          <span className="inline-flex items-center gap-1 text-[10.5px] text-fg-muted">
            <span className="size-2.5 animate-spin rounded-full border border-border-strong border-t-brand" />
            Connecting
          </span>
        ) : (
          <span className={cn("rounded-full px-2 text-[10.5px] font-medium ring-1 transition-colors", state === "hover" ? "bg-brand text-white ring-brand" : "text-fg-muted ring-border")}>
            Connect
          </span>
        )}
      </span>
    </div>
  );
}
