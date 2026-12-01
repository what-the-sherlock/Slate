"use client";

import { ChevronRight, ListChecks } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  actionKeys,
  cardState,
  stringList,
  useAnswerQuestion,
  useApprovePlan,
  useSessionActions,
  type ActionOut,
  type QuestionOut,
} from "@/lib/api/actions";
import { errorMessage } from "@/lib/api/client";
import type { StepEvent, Turn } from "@/lib/chat";
import { cn } from "@/lib/utils";
import { ActionCard } from "./action-card";
import { ChoiceCard, type ChoiceAnswer } from "./choice-card";

/**
 * What an agent turn did and prepared (ADR-0046, UI_DESIGN §4.11): a collapsible step trail,
 * the agent's open question, and one card per proposed action. Cards come from the server
 * (a reload shows the same thing); the live stream only says when to refetch.
 */
export function AgentPanel({
  turn,
  sessionId,
  isLast,
  threadBusy,
  onAnswer,
  onRevise,
}: {
  turn: Turn;
  sessionId: string | null;
  isLast: boolean;
  threadBusy: boolean;
  onAnswer: (answer: ChoiceAnswer) => void;
  onRevise?: (prompt: string) => void;
}) {
  const qc = useQueryClient();
  const data = useSessionActions(sessionId);
  const answer = useAnswerQuestion();
  const liveIds = turn.actionIds ?? [];
  const liveQuestions = turn.questionIds ?? [];

  // A new proposal or question arrived on the stream, or the turn finished: refetch.
  useEffect(() => {
    if (sessionId) void qc.invalidateQueries({ queryKey: actionKeys.session(sessionId) });
  }, [qc, sessionId, liveIds.length, liveQuestions.length, turn.stage]);

  const plans = (data.data?.plans ?? []).filter((p) => p.message_id === turn.messageId);
  const planIds = new Set(plans.map((p) => p.id));
  const actions = (data.data?.actions ?? [])
    .filter((a) => planIds.has(a.plan_id) || liveIds.includes(a.id))
    .sort((a, b) => a.ordinal - b.ordinal);
  const questions = (data.data?.questions ?? []).filter((q) => planIds.has(q.plan_id) || liveQuestions.includes(q.id));
  const waiting = liveIds.filter((id) => !actions.some((a) => a.id === id));

  function submit(a: ChoiceAnswer) {
    answer.mutate(
      { id: a.question.id, choiceIds: a.choiceIds, custom: a.custom },
      { onSuccess: () => onAnswer(a), onError: (e) => toast.error(errorMessage(e)) },
    );
  }

  function skip(q: QuestionOut) {
    answer.mutate(
      { id: q.id, choiceIds: [], custom: null },
      { onSuccess: () => onAnswer({ question: q, choiceIds: [], custom: null, text: "Skip that; use your best judgement and tell me what you assumed." }) },
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {turn.steps?.length ? <StepTrail steps={turn.steps} running={turn.stage !== "done" && turn.stage !== "error" && turn.stage !== "stopped"} /> : null}
      {questions.length && isLast ? (
        <ChoiceCard questions={questions} disabled={threadBusy} busy={answer.isPending} onAnswer={submit} onSkip={skip} />
      ) : null}
      {actions.length > 1 ? <PlanBar actions={actions} /> : null}
      <div className="flex flex-col gap-2.5">
        {actions.map((a, i) => (
          <div key={a.id} className="sl-stagger" style={{ animationDelay: `${Math.min(i, 7) * 30}ms` }}>
            <ActionCard action={a} compact={actions.length > 2} onRevise={onRevise} sent={actions.some((x) => x.kind === "gmail.draft.send" && x.payload?.draft_action_id === a.id && x.status !== "rejected")} />
          </div>
        ))}
        {waiting.map((id) => (
          <div key={id} className="h-28 animate-pulse rounded-xl border border-border bg-subtle motion-reduce:animate-none" aria-label="Loading the prepared action" />
        ))}
      </div>
    </div>
  );
}

/** "Searched email · Read 1 thread · Looked up Linear (3 steps)", expandable. */
export function StepTrail({ steps, running }: { steps: StepEvent[]; running: boolean }) {
  const [open, setOpen] = useState(false);
  const names = [...new Set(steps.map((s) => s.summary.split(":")[0]))];
  return (
    <div className="text-caption text-fg-muted">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="inline-flex max-w-full items-center gap-1.5 rounded-md py-0.5 pr-1 hover:text-fg"
      >
        <ChevronRight className={cn("size-3.5 shrink-0 transition-transform duration-[var(--sl-dur-fast)]", open && "rotate-90")} />
        <span className={cn("truncate", running && "sl-shimmer")}>
          {names.slice(0, 3).join(" · ")}
          {names.length > 3 ? ` · +${names.length - 3}` : ""}
        </span>
        <span className="shrink-0 text-fg-subtle">({steps.length} {steps.length === 1 ? "step" : "steps"})</span>
      </button>
      {open ? (
        <ol className="mt-1 ml-1.5 flex flex-col gap-1 border-l border-border pl-3">
          {steps.map((s, i) => (
            <li key={i} className="sl-stagger" style={{ animationDelay: `${Math.min(i, 7) * 30}ms` }}>
              {s.summary}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

/** Approve all: each step by its own version and hash, in order; stops at a failure. */
function PlanBar({ actions }: { actions: ActionOut[] }) {
  const approve = useApprovePlan();
  const ready = actions.filter((a) => cardState(a) === "pending" && a.risk !== "send" && a.kind !== "gmail.draft.create" && !(a.kind === "calendar.event.create" && stringList(a.payload?.attendees).length));
  const done = actions.filter((a) => a.status === "succeeded").length;
  const planId = actions[0]?.plan_id;
  if (!planId) return null;
  return (
    <div className="flex items-center gap-3 rounded-lg border border-border bg-subtle px-3 py-2">
      <ListChecks className="size-4 text-fg-muted" aria-hidden="true" />
      <span className="text-caption text-fg-muted tabular-nums">
        {done} of {actions.length} done
      </span>
      {ready.length > 1 ? (
        <Button
          size="sm"
          className="ml-auto"
          loading={approve.isPending}
          onClick={() =>
            approve.mutate(
              { planId, steps: ready },
              {
                onSuccess: (after) => {
                  const failed = after.find((a) => a.status === "failed" || a.status === "unknown");
                  if (failed) toast.error("A step didn't go through. The steps after it are still waiting.");
                },
                onError: (e) => toast.error(errorMessage(e)),
              },
            )
          }
        >
          Approve all ({ready.length})
        </Button>
      ) : null}
    </div>
  );
}
