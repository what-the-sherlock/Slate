/**
 * What the demo says: the sources, the answer and its citations. Synthetic, illustrative content
 * (a made-up company); it mirrors the real chat UI (app/(app)/chat) but never calls the API.
 */
export type DemoSource = { connector: string; name: string; docs: number };

export const SOURCES: readonly DemoSource[] = [
  { connector: "github", name: "acme/docs", docs: 412 },
  { connector: "gmail", name: "Support inbox", docs: 1_820 },
  { connector: "slack", name: "#support", docs: 2_390 },
  { connector: "googledrive", name: "Policies", docs: 86 },
  { connector: "upload", name: "Handbook.pdf", docs: 1 },
];

export type Citation = {
  n: number;
  connector: string;
  title: string;
  meta: string;
  before: string;
  quote: string;
  after: string;
};

export const CITATIONS: readonly Citation[] = [
  {
    n: 1,
    connector: "googledrive",
    title: "Refund Policy v3",
    meta: "Annual plans › Refund window",
    before: "Effective 1 March, ",
    quote: "annual subscriptions may be refunded within 14 days",
    after: " of purchase (previously 30).",
  },
  {
    n: 2,
    connector: "slack",
    title: "#support",
    meta: "Maya R. · 26 Feb",
    before: "Heads up team: ",
    quote: "from 1 March, annual plans get a 14-day refund window",
    after: ". Pinning the new policy here.",
  },
  {
    n: 3,
    connector: "gmail",
    title: "Re: refund macro R-12",
    meta: "Support Ops · 27 Feb",
    before: "",
    quote: "Updated macro R-12 to quote the 14-day window",
    after: " for annual plans.",
  },
];

/** A source that matched the question but this user can't open: never searched, never shown. */
export const LOCKED = { connector: "googlesheets", title: "Finance / Q3 refunds.xlsx" };

/**
 * The answer, as tokens: words, **bold** words, and [n] citation markers. Punctuation that
 * follows a marker is its own token so it sits tight against the badge.
 */
const ANSWER =
  "Annual plans now get a **14-day** refund window, down from 30 days, starting 1 March [1] . Support was told in **#support** on 26 February [2] , and the refund macro was updated the next day [3] .";

export type Token = { kind: "word"; text: string } | { kind: "bold"; text: string } | { kind: "cite"; n: number } | { kind: "punct"; text: string };

export const TOKENS: readonly Token[] = ANSWER.split(" ").map((t): Token => {
  const cite = /^\[(\d)\]$/.exec(t);
  if (cite) return { kind: "cite", n: Number(cite[1]) };
  if (t.startsWith("**")) return { kind: "bold", text: t.slice(2, -2) };
  if (/^[.,]$/.test(t)) return { kind: "punct", text: t };
  return { kind: "word", text: t };
});

export const STEPS: readonly { label: string; aside?: string; lock?: boolean }[] = [
  { label: "Searching 5 sources" },
  { label: "Checking who can see it", lock: true },
  { label: "Ranking passages", aside: "31 found" },
  { label: "Writing the answer" },
];
