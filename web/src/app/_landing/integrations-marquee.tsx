"use client";

import { connectorName, LogoTile } from "@/components/brand";
import { SYNCABLE } from "@/lib/connectors";
import { usePrefersReducedMotion } from "@/lib/motion";
import { cn } from "@/lib/utils";

/**
 * Only connectors Slate really supports: uploads plus every syncable connector (lib/connectors).
 * IMAP shares Gmail's mark, so it's folded into Gmail rather than shown twice.
 */
export const INTEGRATIONS: readonly string[] = ["upload", ...SYNCABLE.filter((c) => c !== "imap")];

/** Copies of the list on the track: enough to be wider than any screen, halved for the −50% loop. */
const COPIES = 4;

/**
 * The integrations strip under the hero (docs/UI_DESIGN.md §4.0). An endless marquee that never
 * pauses, not even on hover (owner's choice); its edges fade through a mask. Each logo bobs
 * gently, out of phase with its neighbours. Reduced motion: a still, wrapping row.
 */
export function IntegrationsMarquee() {
  const reduced = usePrefersReducedMotion();
  return (
    <section aria-labelledby="integrations" className="mt-[clamp(48px,8vh,88px)] w-full">
      <h2 id="integrations" className="text-center text-body text-fg-muted">
        Works with the tools your team already uses
      </h2>
      {reduced ? (
        <ul className="mx-auto mt-6 flex max-w-[900px] flex-wrap justify-center gap-x-8 gap-y-4">
          {INTEGRATIONS.map((c) => (
            <Item key={c} connector={c} index={0} />
          ))}
        </ul>
      ) : (
        <div className="sl-marquee sl-marquee-wide mt-6 overflow-hidden py-2">
          <div className="sl-marquee-track" style={{ animationDuration: "45s" }}>
            {Array.from({ length: COPIES }, (_, copy) => (
              <ul key={copy} aria-hidden={copy > 0 ? true : undefined} className="flex shrink-0">
                {INTEGRATIONS.map((c, i) => (
                  <Item key={c} connector={c} index={i} />
                ))}
              </ul>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

function Item({ connector, index }: { connector: string; index: number }) {
  return (
    <li className="group flex shrink-0 items-center gap-2.5 px-6">
      <span className="sl-float" style={{ animationDelay: `${-index * 0.55}s` }}>
        <LogoTile connector={connector} size={36} className={cn("rounded-lg shadow-xs transition-[translate,box-shadow] duration-200 group-hover:-translate-y-0.5 group-hover:shadow-md")} />
      </span>
      <span className="text-body whitespace-nowrap text-fg-muted transition-colors duration-200 group-hover:text-fg">{connectorName(connector)}</span>
    </li>
  );
}
