import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductDemo } from "./demo/product-demo";
import { TOKENS } from "./demo/script";
import { beatOf, BEATS, POINTER, pointerAt, rowAt, shownCount, T, tileState, TOTAL } from "./demo/timeline";
import { CARD_TOOLS, connectedCount } from "./demo/connect-scene";
import { INTEGRATIONS, IntegrationsMarquee } from "./integrations-marquee";
import { Features } from "./features";
import { CONNECT_FREEZE, CONNECT_TOTAL, DOCS, journey, recentPassages, stageOf } from "./features/connect-art";
import { BEATS as SEARCH_BEATS, SEARCH_FREEZE, SEARCH_TOTAL } from "./features/search-art";
import { Landing } from "./landing";
import { ASK_TOTAL, Closing, QUESTIONS, questionAt } from "./closing";

// Under reduced motion the clock is frozen at -1: the demo shows its finished frame.
beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("reduce"),
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("timeline", () => {
  it("plays its beats in order, inside the loop", () => {
    const beats = Object.entries(T)
      .filter(([k]) => !["connectEvery", "spinFor", "rowEvery", "syncFor", "perChar", "stepEvery", "perToken"].includes(k))
      .map(([, v]) => v);
    expect([...beats].sort((a, b) => a - b)).toEqual(beats);
    expect(beats.at(-1)!).toBeLessThan(TOTAL);
  });

  it("finishes streaming the answer before the chips and the verify beat", () => {
    expect(T.streamStart + TOKENS.length * T.perToken).toBeLessThanOrEqual(T.chipsIn);
    expect(T.thinkStart + 200 + 3 * T.stepEvery).toBeLessThan(T.thoughtDone);
  });

  it("names its chapters in order and maps every moment to one", () => {
    const starts = BEATS.map((b) => b.start);
    expect([...starts].sort((a, b) => a - b)).toEqual(starts);
    expect(beatOf(0)).toBe(0);
    expect(beatOf(T.cardOpen)).toBe(3);
    expect(beatOf(T.toastIn)).toBe(4);
    expect(beatOf(-1)).toBe(BEATS.length - 1);
  });

  it("keeps pointer keyframes in time order and hides the pointer in the finished frame", () => {
    const at = POINTER.map((k) => k.at);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
    expect(pointerAt(T.menuPick - 50).target).toBe("menu-drive");
    expect(pointerAt(-1).target).toBeNull();
  });

  it("counts things in, one at a time", () => {
    expect(shownCount(0, 100, 50, 4)).toBe(0);
    expect(shownCount(100, 100, 50, 4)).toBe(1);
    expect(shownCount(10_000, 100, 50, 4)).toBe(4);
    expect(shownCount(-1, 100, 50, 4)).toBe(4);
  });
});

describe("ProductDemo", () => {
  it("shows the finished story when motion is reduced", () => {
    render(<ProductDemo />);
    expect(screen.getByText("Thought for 3 seconds")).toBeInTheDocument();
    expect(document.body.textContent).toContain("refund window, down from 30 days, starting 1 March");
    expect(screen.getByText("Only sources you can open were used.")).toBeInTheDocument();
    expect(screen.getByText("Finance / Q3 refunds.xlsx")).toBeInTheDocument();
    expect(screen.getByText("5 connected")).toBeInTheDocument();
    // No onboarding card: every source is already a synced row.
    expect(screen.queryByText("Connect your tools")).toBeNull();
    expect(screen.queryByText("No sources yet")).toBeNull();
  });

  it("connects every tool before Continue lights up, then folds before the rows finish syncing", () => {
    expect(connectedCount(T.continueReady)).toBe(CARD_TOOLS.length);
    expect(connectedCount(T.driveClick - 1)).toBe(0);
    expect(tileState(T.driveClick + 50, 0)).toBe("connecting");
    expect(tileState(T.driveClick + 50, 1)).toBe("idle");
    expect(rowAt(CARD_TOOLS.length - 1) + T.syncFor).toBeLessThanOrEqual(T.composerFocus);
    expect(T.foldEnd).toBeLessThanOrEqual(T.welcomeIn);
  });

  it("keeps the illustration away from assistive tech and describes it instead", () => {
    render(<ProductDemo />);
    expect(screen.getByText("Thought for 3 seconds").closest('[aria-hidden="true"]')).not.toBeNull();
    expect(screen.getByText(/an animated walkthrough/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Verify" })).toBeInTheDocument();
  });
});

describe("IntegrationsMarquee", () => {
  it("lists only the connectors Slate supports, once for assistive tech", () => {
    expect(INTEGRATIONS).toEqual(["upload", "github", "discord", "gmail", "notion", "linear", "google_calendar", "google_drive", "slack"]);
    render(<IntegrationsMarquee />);
    for (const name of ["Files", "GitHub", "Discord", "Gmail", "Notion", "Linear", "Google Calendar", "Google Drive", "Slack"]) {
      expect(screen.getAllByText(name)).toHaveLength(1);
    }
  });

  it("never pauses", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }));
    const { container } = render(<IntegrationsMarquee />);
    const strip = container.querySelector(".sl-marquee")!;
    fireEvent.mouseEnter(strip);
    expect(strip).not.toHaveAttribute("data-paused");
    // The copies that make the loop seamless are hidden from screen readers.
    expect(container.querySelectorAll('ul[aria-hidden="true"]')).toHaveLength(3);
  });
});

describe("Landing", () => {
  it("leads with one headline and a way in", () => {
    render(<Landing />);
    expect(screen.getByRole("heading", { level: 1, name: "Every answer, traced to its source." })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /sign in/i })[0]).toHaveAttribute("href", "/sign-in");
  });

  it("offers two ways in: start free, or scroll to how it works", () => {
    render(<Landing />);
    expect(screen.getAllByRole("link", { name: /start free/i })[0]).toHaveAttribute("href", "/sign-up");
    expect(screen.getByRole("link", { name: /see how it works/i })).toHaveAttribute("href", "#features");
    expect(document.getElementById("features")).not.toBeNull();
  });

  it("never nests a paragraph inside a paragraph (hydration-safe markup)", () => {
    render(<Landing />);
    expect(document.querySelector("p p")).toBeNull();
  });

  it("doesn't link to the source repository", () => {
    render(<Landing />);
    for (const link of screen.getAllByRole("link")) expect(link.getAttribute("href")).not.toContain("github.com");
  });
});

describe("Features", () => {
  it("tells the story in order, with each illustration described for screen readers", () => {
    render(<Features />);
    const titles = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(titles.map((t) => t?.split(" ")[0])).toEqual(["Connect", "Hybrid", "Filters", "Cited", "Permission-aware"]);
    for (const card of document.querySelectorAll("article")) {
      expect(card.querySelector('[aria-hidden="true"]')).not.toBeNull();
      expect(card.querySelector(".sr-only")?.textContent).toBeTruthy();
    }
  });

  it("shows each card's finished frame when motion is reduced", () => {
    render(<Features />);
    expect(screen.getByText("result")).toBeInTheDocument(); // filters narrowed to one
    expect(screen.getByText("Passage 3 of 41")).toBeInTheDocument(); // the passage lifted out of the page
    expect(screen.getByText("No access")).toBeInTheDocument(); // Ada can't open the Finance sheet
    expect(screen.getByText("12,480")).toBeInTheDocument(); // the index total
  });

  it("runs the ingest conveyor as a seamless loop with every stage busy", () => {
    for (const ms of [0, 1234, 5000, 7999]) {
      DOCS.forEach((_, i) => expect(journey(ms, i)).toBeCloseTo(journey(ms + CONNECT_TOTAL, i), 6));
    }
    const stages = DOCS.map((_, i) => stageOf(CONNECT_FREEZE, i));
    for (const s of ["fetch", "split"] as const) expect(stages).toContain(s);
    // The index lists the newest passages first, six at a time (a seventh is fading out),
    // and something has just landed.
    const rows = recentPassages(CONNECT_FREEZE);
    expect(rows[0]!.age).toBeLessThan(1_000);
    expect(rows).toHaveLength(7);
    for (let i = 1; i < rows.length; i++) expect(rows[i]!.age).toBeGreaterThanOrEqual(rows[i - 1]!.age);
  });

  it("plays the search beats in order, inside the loop", () => {
    const beats = Object.entries(SEARCH_BEATS).filter(([k]) => k !== "perChar").map(([, v]) => v);
    expect([...beats].sort((a, b) => a - b)).toEqual(beats);
    expect(beats.at(-1)!).toBeLessThan(SEARCH_TOTAL);
    expect(SEARCH_FREEZE).toBeGreaterThan(SEARCH_BEATS.lift);
  });
});

describe("Closing", () => {
  it("makes the ask box one link to sign-up, with sign-in beside it", () => {
    render(<Closing />);
    expect(screen.getByRole("link", { name: "Start free" })).toHaveAttribute("href", "/sign-up");
    expect(screen.getAllByRole("link", { name: /sign in/i })[0]).toHaveAttribute("href", "/sign-in");
  });

  it("keeps the footer to three on-site links, no Status, and hides the giant wordmark", () => {
    render(<Closing />);
    const footerLinks = within(screen.getByRole("navigation", { name: "Footer" })).getAllByRole("link");
    expect(footerLinks.map((l) => l.textContent)).toEqual(["Privacy", "Sign in", "Create account"]);
    expect(screen.queryByText("Status")).toBeNull();
    for (const link of screen.getAllByRole("link")) expect(link.getAttribute("href")).toMatch(/^\//);
    expect(screen.getAllByText("Slate").some((el) => el.getAttribute("aria-hidden") === "true")).toBe(true);
  });

  it("shows the first question whole and still when motion is reduced", () => {
    render(<Closing />);
    expect(screen.getByText(QUESTIONS[0])).toBeInTheDocument();
  });

  it("types each question, erases it, then moves on, in a loop", () => {
    expect(questionAt(0).text).toBe("");
    expect(questionAt(35 * 5).text).toBe(QUESTIONS[0].slice(0, 5));
    expect(questionAt(QUESTIONS[0].length * 35 + 100).text).toBe(QUESTIONS[0]);
    for (const ms of [0, 2_000, 7_777]) expect(questionAt(ms)).toEqual(questionAt(ms + ASK_TOTAL));
    // Somewhere in the loop the box is empty between two questions.
    const seen = new Set(Array.from({ length: ASK_TOTAL / 50 }, (_, i) => questionAt(i * 50).text));
    expect(seen.has("")).toBe(true);
    for (const q of QUESTIONS) expect(seen.has(q)).toBe(true);
  });
});
