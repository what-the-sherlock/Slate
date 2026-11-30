import { Check } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/*
 * The hero surfaces shared by the auth pages and the landing page (UI_DESIGN §4.1, §4.0):
 * the blue gradient + grain panel, the white floating surface, field pieces and the trust row.
 */

/**
 * Gradient + grain (tokens in styles/tokens.css). White text never sits below the mid stop
 * (white on mid 5.05:1). Overlay grain is ~2.5x weaker on dark blue than on light, so a second
 * layer of the same tile fades out top to bottom to make the texture read evenly.
 */
export function GrainPanel({
  className,
  children,
}: {
  className?: string;
  children?: ReactNode;
}) {
  return (
    <div className={cn("relative overflow-hidden", className)}>
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            "radial-gradient(90% 60% at 15% 0%, rgb(255 255 255 / 0.08) 0%, transparent 55%), linear-gradient(180deg, var(--sl-hero-deep) 0%, var(--sl-hero-mid) 55%, var(--sl-hero-light) 100%)",
        }}
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[url(/brand/noise.png)] bg-size-[160px_160px] bg-repeat opacity-(--sl-grain-base) mix-blend-overlay"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-[url(/brand/noise.png)] bg-size-[160px_160px] bg-position-[80px_80px] bg-repeat opacity-(--sl-grain-boost) mix-blend-overlay [mask-image:linear-gradient(180deg,#000_0%,transparent_75%)]"
      />
      {children}
    </div>
  );
}

/** White check-mark reassurances under the form. */
export function TrustRow({ items }: { items: string[] }) {
  return (
    <ul className="flex flex-wrap items-center justify-center gap-x-6 gap-y-2">
      {items.map((t) => (
        <li key={t} className="flex items-center gap-1.5 text-body text-white">
          <Check className="size-3.5" strokeWidth={2.5} aria-hidden="true" />
          {t}
        </li>
      ))}
    </ul>
  );
}

/** The white floating surface shared by the sign-in bar and the setup card. */
export const heroSurface =
  "bg-bg shadow-[0_1px_2px_rgb(16_24_90/0.1),0_20px_48px_-20px_rgb(16_24_90/0.55)] ring-1 ring-white/80";

/** Field pieces used inside the setup card. */
export const fieldShell =
  "flex items-center gap-2.5 rounded-md border border-(--sl-border-input) bg-bg px-3 transition-[border-color,box-shadow] focus-within:border-brand focus-within:shadow-[0_0_0_3px_var(--sl-accent-subtle)] has-[[aria-invalid=true]]:border-danger";
export const fieldIcon = "size-4 shrink-0 text-fg-subtle";
export const fieldInput =
  "h-[38px] min-w-0 flex-1 bg-transparent text-base text-fg outline-none placeholder:text-fg-subtle focus-visible:outline-none sm:text-caption";
export const fieldLabel = "text-caption font-medium text-fg";
