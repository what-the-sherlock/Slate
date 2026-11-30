import { ArrowDown, ArrowRight } from "lucide-react";
import Link from "next/link";
import { Logo } from "@/components/brand";
import { delay, REVEAL } from "@/lib/reveal";
import { cn } from "@/lib/utils";
import { ProductDemo } from "./demo/product-demo";
import { Features } from "./features";
import { IntegrationsMarquee } from "./integrations-marquee";
import { Closing } from "./closing";

/**
 * The public landing page's hero (docs/UI_DESIGN.md §4.0, ADR-0045), after Glean's: centred
 * copy and the two calls to action on the white page, then the product walkthrough framed by the
 * gradient + grain card, the integrations strip, the feature bento, and the closing block (the
 * last call to action and the footer in one gradient panel). The copy answers what it is (headline) and what it does (subtext).
 */
export function Landing() {
  return (
    <div className="min-h-svh bg-bg">
      <header className="flex h-14 items-center justify-between px-5 sm:h-16 lg:px-10">
        <Logo size={28} />
        <nav className="flex items-center gap-1" aria-label="Site">
          <Link href="/privacy" className="inline-flex h-8 items-center rounded-md px-3 text-body text-fg-muted transition-colors hover:bg-muted hover:text-fg">
            Privacy
          </Link>
          <Link
            href="/sign-in"
            className="ml-1 inline-flex h-8 items-center rounded-full bg-fg px-4 text-body font-medium text-white transition-[background-color,transform] hover:bg-fg/85 active:scale-[0.98]"
          >
            Sign in
          </Link>
        </nav>
      </header>

      <main id="main" className="flex flex-col items-center px-3 pt-[clamp(40px,8vh,96px)] pb-3 text-center sm:px-5 sm:pb-5">
        <p className={cn("font-mono text-[12px] tracking-tight text-fg-muted sm:text-[13px]", REVEAL)}>Permission-aware AI search for your team&apos;s knowledge</p>
        <h1
          className={cn("mt-4 max-w-[900px] text-[clamp(36px,6vw,68px)] leading-[1.02] font-semibold tracking-[-0.035em] text-balance text-fg", REVEAL)}
          style={delay(60)}
        >
          Every answer, traced to its source.
        </h1>
        <p className={cn("mt-5 max-w-[600px] text-[16px] leading-relaxed text-pretty text-fg-muted sm:text-[17px]", REVEAL)} style={delay(140)}>
          Slate connects your docs, GitHub, Slack, Gmail and Drive, then answers questions in plain language, citing the exact passage behind every claim. It only
          ever reads what you&apos;re allowed to see.
        </p>
        <div className={cn("mt-8 flex flex-wrap items-center justify-center gap-3", REVEAL)} style={delay(220)}>
          <Link
            href="/sign-up"
            className="group inline-flex h-11 items-center gap-2 rounded-full bg-fg px-5 text-ui font-semibold text-white shadow-[0_8px_20px_-12px_rgb(16_24_90/0.7)] transition-[background-color,transform] hover:bg-fg/85 active:scale-[0.98]"
          >
            Start free
            <ArrowRight className="size-4 transition-transform duration-200 group-hover:translate-x-0.5 motion-reduce:transition-none" strokeWidth={2.25} aria-hidden="true" />
          </Link>
          <a
            href="#features"
            className="group inline-flex h-11 items-center gap-2 rounded-full bg-muted px-5 text-ui font-medium text-fg transition-[background-color,transform] hover:bg-border active:scale-[0.98]"
          >
            See how it works
            <ArrowDown className="size-4 transition-transform duration-200 group-hover:translate-y-0.5 motion-reduce:transition-none" aria-hidden="true" />
          </a>
        </div>

        <section
          aria-label="Product walkthrough"
          className="mt-[clamp(36px,6vh,64px)] w-full animate-in duration-700 ease-out fade-in fill-mode-both slide-in-from-bottom-8 motion-reduce:animate-none"
          style={delay(320)}
        >
          <ProductDemo />
        </section>

        <IntegrationsMarquee />
        <Features />
        <Closing />
      </main>
    </div>
  );
}
