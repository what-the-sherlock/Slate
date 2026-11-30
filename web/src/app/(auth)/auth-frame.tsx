import { cn } from "@/lib/utils";
import Link from "next/link";
import type { ReactNode } from "react";
import { Logo, LogoTile } from "@/components/brand";
import { GrainPanel } from "@/components/hero-surface";
import { delay, REVEAL } from "@/lib/reveal";

/**
 * The sign-in / setup frame (docs/UI_DESIGN.md §4.1, ADR-0017), after Seekworthy's onboarding
 * hero. It always fits one screen: the root is exactly the viewport tall, spacing scales with
 * viewport height (clamp), spare height is split 2:3 above and below the hero, and the subtitle hides
 * below 680 px tall. The product story lives on the landing page (app/_landing), not here.
 */
export function AuthFrame({
  headline,
  subtitle,
  aside,
  children,
}: {
  headline: ReactNode;
  subtitle: ReactNode;
  /** Right side of the top bar. Defaults to the GitHub link. */
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex h-svh flex-col overflow-hidden bg-bg">
      <header className="flex h-14 shrink-0 items-center justify-between px-5 sm:h-16 lg:px-10">
        <Logo size={28} />
        <div className="flex items-center gap-1">
          <Link
            href="/privacy"
            className="inline-flex h-8 items-center rounded-md px-3 text-body text-fg-muted transition-colors hover:bg-muted hover:text-fg"
          >
            Privacy
          </Link>
          {aside ?? (
            <a
              href="https://github.com/what-the-sherlock/Slate"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex h-8 items-center gap-2 rounded-md px-3 text-body text-fg-muted transition-colors hover:bg-muted hover:text-fg"
            >
              <LogoTile connector="github" size={18} />
              <span className="hidden sm:inline">Source on GitHub</span>
              <span aria-hidden="true">↗</span>
            </a>
          )}
        </div>
      </header>

      <GrainPanel className="mx-3 mb-3 flex min-h-0 flex-1 flex-col items-center rounded-[24px] px-4 pt-[clamp(16px,4vh,48px)] sm:mx-5 sm:mb-5 sm:rounded-[28px]">
        <div className="min-h-0 flex-[2]" />
        <main
          id="main"
          className="relative flex w-full shrink-0 flex-col items-center text-center"
        >
          <h1
            className={cn(
              "text-[clamp(28px,4.6vh,50px)] leading-[1.05] font-semibold tracking-[-0.03em] text-balance text-white",
              "[text-shadow:0_2px_24px_rgb(16_24_90/0.25)]",
              REVEAL,
            )}
          >
            {headline}
          </h1>
          <p
            className={cn(
              "mt-[clamp(8px,1.6vh,16px)] max-w-[520px] text-[15px] leading-relaxed text-pretty text-white sm:text-[16px] [@media(max-height:680px)]:hidden",
              REVEAL,
            )}
            style={delay(80)}
          >
            {subtitle}
          </p>
          <div
            className={cn(
              "mt-[clamp(16px,3.2vh,36px)] w-full max-w-[600px]",
              REVEAL,
            )}
            style={delay(160)}
          >
            {children}
          </div>
        </main>
        <div className="min-h-4 flex-[3]" />
      </GrainPanel>
    </div>
  );
}

// Shared with the landing page (components/hero-surface.tsx); re-exported for the auth forms.
export { fieldIcon, fieldInput, fieldLabel, fieldShell, heroSurface, TrustRow } from "@/components/hero-surface";
