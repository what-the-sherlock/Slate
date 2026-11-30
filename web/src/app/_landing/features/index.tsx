"use client";

import { AccessArt, ACCESS_TOTAL } from "./access-art";
import { FeatureCard } from "./card";
import { CitedArt, CITED_TOTAL } from "./cited-art";
import { ConnectArt, CONNECT_TOTAL } from "./connect-art";
import { FiltersArt, FILTERS_TOTAL } from "./filters-art";
import { SearchArt, SEARCH_TOTAL } from "./search-art";

/**
 * The feature bento (docs/UI_DESIGN.md §4.0), after Ramp's: one heading, then cards that read
 * as a story in order: get it in (Connect) → find it (Hybrid search) → narrow it (Filters) →
 * answer it (Cited answers) → trust it (Permissions). It ends on trust, which hands over to the
 * closing call to action. Every card shares one surface; only the illustration changes.
 */
export function Features() {
  return (
    <section id="features" aria-labelledby="features-heading" className="mx-auto mt-[clamp(72px,12vh,128px)] w-full max-w-[1240px] scroll-mt-16 text-left">
      <h2 id="features-heading" className="max-w-[760px] text-[clamp(28px,3.6vw,40px)] leading-[1.12] font-semibold tracking-[-0.025em] text-fg">
        From scattered to sure.
        <span className="text-fg-subtle"> Bring every source into one place, find the exact passage, and get an answer you can check.</span>
      </h2>

      <div className="mt-10 grid grid-cols-1 gap-4 md:grid-cols-2 lg:mt-14 lg:gap-6">
        <FeatureCard
          size="lg"
          title="Connect your tools"
          benefit="and Slate reads every page, thread and inbox."
          description="Documents from Google Drive, Slack, Gmail, GitHub and Notion are split into passages and added to one searchable index."
          total={CONNECT_TOTAL}
          art={(ms) => <ConnectArt ms={ms} />}
        />
        <FeatureCard
          size="lg"
          title="Hybrid search"
          benefit="finds the exact passage, not just the page."
          description="A query runs as a keyword search and a meaning search at once; the results merge into one ranking, and the passage both found comes first."
          total={SEARCH_TOTAL}
          art={(ms) => <SearchArt ms={ms} />}
        />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-2 lg:mt-6 lg:grid-cols-3 lg:gap-6">
        <FeatureCard
          size="sm"
          title="Filters"
          benefit="for when you know where to look."
          description="Filtering by source, date and sender narrows seven results down to the one thread you wanted."
          total={FILTERS_TOTAL}
          art={(ms) => <FiltersArt ms={ms} />}
        />
        <FeatureCard
          size="sm"
          title="Cited answers"
          benefit="you can check in one click."
          description="Every sentence of an answer carries a numbered citation that opens the exact passage it came from."
          total={CITED_TOTAL}
          art={(ms) => <CitedArt ms={ms} />}
        />
        <FeatureCard
          size="sm"
          className="md:col-span-2 lg:col-span-1"
          title="Permission-aware"
          benefit="by design."
          description="The same question asked by two people uses different sources: a Finance file is used for Ben and skipped for Ada, because access is checked inside the search query."
          total={ACCESS_TOTAL}
          art={(ms) => <AccessArt ms={ms} />}
        />
      </div>
    </section>
  );
}
