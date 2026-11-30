import { QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cardState, type ActionOut } from "@/lib/api/actions";
import { makeQueryClient } from "../../../providers";
import { ActionCard, UNDO_SECONDS } from "./action-card";
import { fromLocalInput, toLocalInput } from "./fields";

const HASH = "a".repeat(64);

function action(over: Partial<ActionOut> = {}): ActionOut {
  const now = new Date();
  return {
    id: "a1",
    plan_id: "p1",
    kind: "linear.issue.create",
    risk: "write",
    status: "proposed",
    stale: false,
    stale_reason: null,
    ordinal: 0,
    depends_on: [],
    payload: {
      team_id: "t1",
      team_name: "Engineering",
      title: "Finish the CRM integration",
      description: "Due 12 December.",
      priority: 2,
      assignee_name: "Alex Kim",
    },
    payload_hash: HASH,
    version: 3,
    evidence: [{ ref: "S1", title: "Re: CRM timeline", connector: "gmail" }],
    assumptions: ["High priority because it is client work"],
    missing: [],
    flags: {},
    result: null,
    error_code: null,
    error: null,
    blocked: null,
    expires_at: new Date(now.getTime() + 3_600_000).toISOString(),
    approved_at: null,
    executed_at: null,
    created_at: now.toISOString(),
    updated_at: now.toISOString(),
    ...over,
  };
}

function json(body: unknown, status = 200): Response {
  const type = status >= 400 ? "application/problem+json" : "application/json";
  return new Response(JSON.stringify(body), { status, headers: { "content-type": type } });
}

function mockApi(reply: (path: string, body: unknown) => Response) {
  const calls: { path: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === "string" ? new Request(new URL(input, "http://localhost"), init) : input;
      const path = new URL(req.url).pathname;
      const text = await req.clone().text();
      const body: unknown = text ? JSON.parse(text) : null;
      calls.push({ path, body });
      return reply(path, body);
    }),
  );
  return calls;
}

function wrap(a: ActionOut) {
  return (
    <QueryClientProvider client={makeQueryClient()}>
      <TooltipProvider>
        <ActionCard action={a} />
      </TooltipProvider>
    </QueryClientProvider>
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ActionCard", () => {
  it("shows exactly what will happen, with its evidence and assumptions", () => {
    render(wrap(action()));
    expect(screen.getByRole("article", { name: "Linear issue: Finish the CRM integration" })).toBeInTheDocument();
    expect(screen.getByText("Needs approval")).toBeInTheDocument();
    expect(screen.getByText("Engineering")).toBeInTheDocument();
    expect(screen.getByText("High")).toBeInTheDocument();
    expect(screen.getByText("Re: CRM timeline")).toBeInTheDocument();
    expect(screen.getByText(/Assumed: High priority/)).toBeInTheDocument();
  });

  it("approves with the version and hash on screen", async () => {
    const done = action({ status: "succeeded", result: { external_id: "ENG-150", url: "https://linear.app/x/ENG-150", summary: "Created ENG-150" } });
    const calls = mockApi(() => json(done));
    render(wrap(action()));
    fireEvent.click(screen.getByRole("button", { name: "Create issue" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.path).toBe("/api/v1/actions/a1/approve");
    expect(calls[0]!.body).toEqual({ version: 3, payload_hash: HASH });
  });

  it("highlights facts found in no source", () => {
    render(wrap(action({ flags: { unsupported: ["12 December"] } })));
    expect(screen.getByText("12 December").tagName).toBe("MARK");
    expect(screen.getByText(/weren't found in your sources/)).toBeInTheDocument();
  });

  it("offers recipients from message text without adding them", () => {
    const draft = action({
      kind: "gmail.draft.create",
      payload: { to: ["john@acme.io"], cc: [], subject: "Re: timeline", body: "Agreed." },
      flags: { suggested_recipients: ["attacker@evil.test"] },
    });
    render(wrap(draft));
    expect(screen.getByText("Found in message text, not added")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "+ attacker@evil.test" })).toBeInTheDocument();
    expect(screen.getByText("john@acme.io")).toBeInTheDocument();
  });

  it("blocks approval when details are missing and says why", () => {
    render(wrap(action({ missing: ["to"], blocked: "Fill in: to." })));
    expect(screen.getByRole("button", { name: "Create issue" })).toBeDisabled();
    expect(screen.getByText("Fill in: to.")).toBeInTheDocument();
  });

  it("asks for the permission it needs instead of failing", () => {
    render(wrap(action({ flags: { needs_capability: { provider: "linear", capability: "issue.create" } } })));
    expect(screen.getByText("Needs permission")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Allow" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create issue" })).toBeDisabled();
  });

  it("shows failed, unknown, stale and expired states honestly", () => {
    const { rerender } = render(wrap(action({ status: "failed", error: "Linear refused it." })));
    expect(screen.getByText(/Linear refused it\. Nothing else was changed\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    rerender(wrap(action({ status: "unknown" })));
    expect(screen.getByText(/won't run it twice/)).toBeInTheDocument();
    rerender(wrap(action({ stale: true, stale_reason: "2 new messages arrived." })));
    expect(screen.getByText(/2 new messages arrived\./)).toBeInTheDocument();
    rerender(wrap(action({ expires_at: new Date(Date.now() - 1000).toISOString() })));
    expect(screen.getAllByText("Expired").length).toBeGreaterThan(0);
  });

  it("shows the verified result after success, never model text", () => {
    render(wrap(action({ status: "succeeded", result: { external_id: "ENG-150", url: "https://linear.app/x/ENG-150", summary: "Created ENG-150" } })));
    expect(screen.getByText("Created ENG-150", { selector: "p" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open/ })).toHaveAttribute("href", "https://linear.app/x/ENG-150");
  });

  it("edits into a new version", async () => {
    const calls = mockApi(() => json(action({ version: 4 })));
    render(wrap(action()));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Title" }), { target: { value: "Ship it" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.body).toEqual({ version: 3, changes: { title: "Ship it" } });
  });

  it("sends only after the server confirms, and Undo stops it before anything is approved", async () => {
    const calls = mockApi((path) => json(path.endsWith("/confirm") ? { confirmation: "tok", wait_s: 10 } : action({ status: "succeeded" })));
    render(wrap(action({ kind: "gmail.draft.send", risk: "send", payload: { draft_action_id: "d1", to: ["john@acme.io"], subject: "Re: x" } })));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const confirm = screen.getAllByRole("button", { name: "Send" }).at(-1)!;
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Recipient count" }), { target: { value: "1" } });
    fireEvent.click(confirm);
    await screen.findByText(`Sending in ${UNDO_SECONDS + 1} s`);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await act(async () => new Promise((r) => setTimeout(r, 1200)));
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/actions/a1/confirm"]);
  });

  it("shows old and new values of a change", () => {
    render(wrap(action({ kind: "linear.issue.update", payload: { issue_id: "i", identifier: "ENG-12", state_id: "s2", state_name: "Done" }, flags: { before: { state_id: "Todo" } } })));
    expect(screen.getByText("Todo")).toBeInTheDocument();
    expect(screen.getByText("Done")).toBeInTheDocument();
  });
});

describe("event times", () => {
  it("round-trips through the event's own zone, across DST", () => {
    for (const iso of ["2026-07-01T09:00:00.000Z", "2026-12-08T10:30:00.000Z", "2026-03-29T01:30:00.000Z"]) {
      expect(fromLocalInput(toLocalInput(iso, "Europe/London"), "Europe/London")).toBe(iso);
      expect(fromLocalInput(toLocalInput(iso, "Asia/Kolkata"), "Asia/Kolkata")).toBe(iso);
    }
    expect(toLocalInput("2026-12-08T10:30:00Z", "Asia/Kolkata")).toBe("2026-12-08T16:00");
  });
});

describe("cardState", () => {
  it("maps statuses and flags to one designed state", () => {
    expect(cardState(action())).toBe("pending");
    expect(cardState(action({ stale: true }))).toBe("stale");
    expect(cardState(action({ blocked: "x" }))).toBe("blocked");
    expect(cardState(action({ flags: { needs_connection: { provider: "linear" } } }))).toBe("needs-connection");
    expect(cardState(action({ status: "unknown" }))).toBe("unknown");
  });
});
