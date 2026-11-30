"use client";

/**
 * Agent actions (ADR-0046): queries and mutations for proposals, plans and questions.
 *
 * The server is the single source of truth. SSE `proposal` / `question` events only tell
 * the client to refetch; cards always render the stored version, so they survive a reload
 * and approval always sends the exact version and hash the user is looking at.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { saveReturn, savePending } from "@/lib/integrations";
import { api, unwrap } from "./client";
import type { components } from "./schema";

export type ActionOut = components["schemas"]["ActionOut"];
export type ActionEventOut = components["schemas"]["ActionEventOut"];
export type QuestionOut = components["schemas"]["QuestionOut"];
export type PlanOut = components["schemas"]["PlanOut"];
export type SessionActions = components["schemas"]["SessionActionsOut"];
export type ActionStatus = ActionOut["status"];

export const actionKeys = {
  all: ["actions"] as const,
  session: (id: string | null) => ["actions", "session", id] as const,
  pending: ["actions", "pending"] as const,
  detail: (id: string) => ["actions", "detail", id] as const,
};

/** A chat's plans, actions and questions. Refetched when the stream says something new. */
export function useSessionActions(sessionId: string | null) {
  return useQuery({
    queryKey: actionKeys.session(sessionId),
    enabled: !!sessionId,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/chat/sessions/{session_id}/actions", { params: { path: { session_id: sessionId! } } })),
    staleTime: 30_000,
  });
}

/** The approvals inbox. Fetched on focus only: no polling (Neon compute budget). */
export function usePendingActions(enabled = true) {
  return useQuery({
    queryKey: actionKeys.pending,
    enabled,
    queryFn: async () => unwrap(await api.GET("/api/v1/actions", { params: { query: { limit: 50 } } })),
    staleTime: 60_000,
    refetchOnWindowFocus: true,
  });
}

export function useActionDetail(id: string, enabled: boolean) {
  return useQuery({
    queryKey: actionKeys.detail(id),
    enabled,
    queryFn: async () => unwrap(await api.GET("/api/v1/actions/{action_id}", { params: { path: { action_id: id } } })),
  });
}

/** Put the server's copy of an action into every cached list that holds it. */
function useStore() {
  const qc = useQueryClient();
  return (saved: ActionOut | ActionOut[]) => {
    const list = Array.isArray(saved) ? saved : [saved];
    const byId = new Map(list.map((a) => [a.id, a]));
    qc.setQueriesData<SessionActions>({ queryKey: ["actions", "session"] }, (old) =>
      old ? { ...old, actions: old.actions.map((a) => byId.get(a.id) ?? a) } : old,
    );
    void qc.invalidateQueries({ queryKey: actionKeys.pending });
    for (const a of list) void qc.invalidateQueries({ queryKey: actionKeys.detail(a.id) });
  };
}

export function useEditAction() {
  const store = useStore();
  return useMutation({
    mutationFn: async ({ id, version, changes }: { id: string; version: number; changes: Record<string, unknown> }) =>
      unwrap(await api.PATCH("/api/v1/actions/{action_id}", { params: { path: { action_id: id } }, body: { version, changes } })),
    onSuccess: store,
  });
}

export function useApproveAction() {
  const store = useStore();
  return useMutation({
    mutationFn: async (a: Pick<ActionOut, "id" | "version" | "payload_hash"> & { confirmation?: string }) =>
      unwrap(
        await api.POST("/api/v1/actions/{action_id}/approve", {
          params: { path: { action_id: a.id } },
          body: { version: a.version, payload_hash: a.payload_hash, ...(a.confirmation ? { confirmation: a.confirmation } : {}) },
        }),
      ),
    onSuccess: store,
  });
}

/** The second step of sending: the server issues a token it won't accept before the wait. */
export function useConfirmSend() {
  return useMutation({
    mutationFn: async (a: Pick<ActionOut, "id" | "version" | "payload_hash">) =>
      unwrap(
        await api.POST("/api/v1/actions/{action_id}/confirm", {
          params: { path: { action_id: a.id } },
          body: { version: a.version, payload_hash: a.payload_hash },
        }),
      ),
  });
}

export function useRejectAction() {
  const store = useStore();
  return useMutation({
    mutationFn: async (id: string) => unwrap(await api.POST("/api/v1/actions/{action_id}/reject", { params: { path: { action_id: id } } })),
    onSuccess: store,
  });
}

/** Sending a saved draft is its own action, started only by the user (ADR-0046 §9.2). */
export function usePrepareSend() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (draftId: string) =>
      unwrap(await api.POST("/api/v1/actions/{action_id}/send", { params: { path: { action_id: draftId } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: actionKeys.all }),
  });
}

export function useRetryAction() {
  const store = useStore();
  return useMutation({
    mutationFn: async (id: string) => unwrap(await api.POST("/api/v1/actions/{action_id}/retry", { params: { path: { action_id: id } } })),
    onSuccess: store,
  });
}

export function useApprovePlan() {
  const store = useStore();
  return useMutation({
    mutationFn: async ({ planId, steps }: { planId: string; steps: ActionOut[] }) =>
      unwrap(
        await api.POST("/api/v1/plans/{plan_id}/approve", {
          params: { path: { plan_id: planId } },
          body: { steps: steps.map((s) => ({ action_id: s.id, version: s.version, payload_hash: s.payload_hash })) },
        }),
      ),
    onSuccess: store,
  });
}

export function useCancelPlan() {
  const store = useStore();
  return useMutation({
    mutationFn: async (planId: string) => unwrap(await api.POST("/api/v1/plans/{plan_id}/cancel", { params: { path: { plan_id: planId } } })),
    onSuccess: store,
  });
}

export function useAnswerQuestion() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, choiceIds, custom }: { id: string; choiceIds: string[]; custom: string | null }) =>
      unwrap(await api.POST("/api/v1/questions/{question_id}/answer", { params: { path: { question_id: id } }, body: { choice_ids: choiceIds, custom } })),
    onSuccess: (q) =>
      qc.setQueriesData<SessionActions>({ queryKey: ["actions", "session"] }, (old) =>
        old ? { ...old, questions: old.questions.map((x) => (x.id === q.id ? q : x)) } : old,
      ),
  });
}

/** Incremental consent (ADR-0046 §8.8): the provider's sign-in URL for one write
 * permission. The callback brings the user back to ``returnTo`` (the chat with the card). */
export async function grantCapability(provider: string, capability: string, returnTo?: string): Promise<string> {
  const r = unwrap(
    await api.POST("/api/v1/integrations/{provider_id}/authorize", {
      params: { path: { provider_id: provider }, query: { capability } },
    }),
  );
  savePending(provider);
  if (returnTo) saveReturn(returnTo);
  return r.authorize_url;
}

// ---------------------------------------------------------------- pure helpers

export const KIND_LABEL: Record<string, string> = {
  "text.prepare": "Document",
  "linear.issue.create": "Linear issue",
  "linear.issue.update": "Linear update",
  "gmail.draft.create": "Email draft",
  "gmail.draft.send": "Send email",
  "calendar.event.create": "Calendar event",
  "discord.message.send": "Discord message",
  "linear.comment.create": "Linear comment",
  "calendar.event.update": "Calendar change",
  "calendar.event.cancel": "Calendar cancellation",
};

export const KIND_CONNECTOR: Record<string, string | null> = {
  "text.prepare": null,
  "linear.issue.create": "linear",
  "linear.issue.update": "linear",
  "gmail.draft.create": "gmail",
  "gmail.draft.send": "gmail",
  "calendar.event.create": "google_calendar",
  "discord.message.send": "discord",
  "linear.comment.create": "linear",
  "calendar.event.update": "google_calendar",
  "calendar.event.cancel": "google_calendar",
};

/** The verb on the primary button: what will actually happen. */
export function approveLabel(a: Pick<ActionOut, "kind">): string {
  switch (a.kind) {
    case "text.prepare":
      return "Mark as done";
    case "linear.issue.create":
      return "Create issue";
    case "linear.issue.update":
      return "Update issue";
    case "gmail.draft.create":
      return "Save draft";
    case "gmail.draft.send":
      return "Send";
    case "calendar.event.create":
      return "Create event";
    case "discord.message.send":
      return "Post message";
    case "linear.comment.create":
      return "Add comment";
    case "calendar.event.update":
      return "Update event";
    case "calendar.event.cancel":
      return "Cancel event";
    default:
      return "Approve";
  }
}

/** The one-line outcome after success, from the verified result (never model text). */
export function doneLabel(a: ActionOut): string {
  const r = a.result ?? {};
  const summary = typeof r.summary === "string" && r.summary ? r.summary : null;
  if (summary) return summary;
  return `${KIND_LABEL[a.kind] ?? "Action"} done`;
}

export type CardState =
  | "pending"
  | "blocked"
  | "needs-capability"
  | "needs-connection"
  | "executing"
  | "succeeded"
  | "failed"
  | "unknown"
  | "stale"
  | "expired"
  | "rejected"
  | "superseded";

/** Which designed state a card is in (UI_DESIGN §4.11). */
export function cardState(a: ActionOut, now: number = Date.now()): CardState {
  switch (a.status) {
    case "executing":
    case "succeeded":
    case "failed":
    case "unknown":
    case "rejected":
    case "superseded":
      return a.status;
    case "expired":
      return "expired";
  }
  if (new Date(a.expires_at).getTime() <= now) return "expired";
  if (a.stale) return "stale";
  if (a.flags.needs_capability) return "needs-capability";
  if (a.flags.needs_connection) return "needs-connection";
  if (a.blocked) return "blocked";
  return "pending";
}

export function stringList(raw: unknown): string[] {
  return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : [];
}
