"use client";

import { ListChecks } from "lucide-react";
import { EmptyState } from "@/components/empty-state";
import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { usePendingActions } from "@/lib/api/actions";
import { ActionCard } from "../chat/actions/action-card";

/**
 * The approvals inbox (ADR-0046, X1): every proposal still waiting on you, and anything
 * that failed or is being confirmed, newest first. Pending work outlives the chat that
 * prepared it; this is the one place to find it.
 */
export function ActionsView() {
  const pending = usePendingActions();
  const items = pending.data ?? [];
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-6 py-8">
      <PageHeader
        title="Approvals"
        description="Actions Slate prepared for you. Nothing is created, saved or sent until you approve it."
      />
      {pending.isPending ? (
        <div className="flex flex-col gap-3" aria-label="Loading approvals">
          {[0, 1].map((i) => (
            <div key={i} className="h-40 animate-pulse rounded-xl border border-border bg-subtle motion-reduce:animate-none" />
          ))}
        </div>
      ) : pending.isError ? (
        <div className="flex items-center justify-between rounded-lg border border-danger-border bg-danger-subtle px-4 py-3 text-ui text-danger">
          Approvals couldn&apos;t load.
          <Button size="sm" variant="secondary" onClick={() => void pending.refetch()}>
            Try again
          </Button>
        </div>
      ) : items.length === 0 ? (
        <EmptyState icon={ListChecks} title="Nothing waiting">
          Ask Slate in a chat to draft, create or schedule something. What it prepares appears here until you decide.
        </EmptyState>
      ) : (
        <ul className="flex flex-col gap-3">
          {items.map((a, i) => (
            <li key={a.id} className="sl-stagger" style={{ animationDelay: `${Math.min(i, 7) * 30}ms` }}>
              <ActionCard action={a} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
