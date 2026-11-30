"use client";

import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useId, useState, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import type { QuestionOut } from "@/lib/api/actions";
import { cn } from "@/lib/utils";

export interface ChoiceAnswer {
  question: QuestionOut;
  choiceIds: string[];
  custom: string | null;
  /** What the user picked, in words: sent as their chat message so the agent continues. */
  text: string;
}

/**
 * The agent's clarifying question (ADR-0046 §9.4, UI_DESIGN §4.11): a few clear options, a
 * free answer when allowed, Skip and Continue. Keyboard: 1–9 pick, Enter continues, Esc
 * skips. Several open questions page with ↑/↓ (1/3).
 */
export function ChoiceCard({
  questions,
  disabled,
  busy,
  onAnswer,
  onSkip,
}: {
  questions: QuestionOut[];
  disabled?: boolean;
  busy?: boolean;
  onAnswer: (answer: ChoiceAnswer) => void;
  onSkip: (question: QuestionOut) => void;
}) {
  // Expired questions are refused by the server; answered ones are history.
  const open = questions.filter((q) => !q.answered_at);
  const [index, setIndex] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const at = Math.min(index, open.length - 1);
  const q = open[at];
  if (!q || dismissed) return null;
  return (
    <ChoiceBody
      key={q.id}
      q={q}
      at={at}
      count={open.length}
      disabled={disabled}
      busy={busy}
      onAnswer={onAnswer}
      onSkip={onSkip}
      onDismiss={() => setDismissed(true)}
      onPage={(d) => setIndex(at + d)}
    />
  );
}

function ChoiceBody({
  q,
  at,
  count,
  disabled,
  busy,
  onAnswer,
  onSkip,
  onDismiss,
  onPage,
}: {
  q: QuestionOut;
  at: number;
  count: number;
  disabled?: boolean;
  busy?: boolean;
  onAnswer: (answer: ChoiceAnswer) => void;
  onSkip: (question: QuestionOut) => void;
  onDismiss: () => void;
  onPage: (delta: number) => void;
}) {
  const [choice, setChoice] = useState<string>("");
  const [custom, setCustom] = useState("");
  const titleId = useId();
  const chosen = q.options.find((o) => o.id === choice);
  const text = custom.trim() || (chosen ? (chosen.detail ? `${chosen.label} (${chosen.detail})` : chosen.label) : "");
  const canContinue = !!text && !disabled && !busy;

  function submit() {
    if (!canContinue) return;
    onAnswer({ question: q, choiceIds: custom.trim() || !chosen ? [] : [chosen.id], custom: custom.trim() || null, text });
  }

  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    const typing = (e.target as HTMLElement).tagName === "INPUT";
    if (e.key === "Escape") {
      e.preventDefault();
      onSkip(q);
    } else if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    } else if (!typing && /^[1-9]$/.test(e.key)) {
      const option = q.options[Number(e.key) - 1];
      if (option) {
        e.preventDefault();
        setChoice(option.id);
        setCustom("");
      }
    }
  }

  return (
    <div
      role="group"
      aria-labelledby={titleId}
      onKeyDown={onKey}
      className="w-full max-w-[440px] rounded-xl border border-border bg-bg p-4 shadow-md animate-in fade-in slide-in-from-bottom-1 duration-200 motion-reduce:animate-none"
    >
      <div className="flex items-start justify-between gap-3">
        <h3 id={titleId} className="text-dialog font-semibold text-fg">
          {q.prompt}
        </h3>
        <button
          type="button"
          aria-label="Dismiss question"
          onClick={onDismiss}
          className="-mr-1 -mt-0.5 grid size-7 shrink-0 place-items-center rounded-md text-fg-subtle transition-colors hover:bg-muted hover:text-fg"
        >
          <X className="size-4" />
        </button>
      </div>

      <RadioGroup
        value={custom.trim() ? "" : choice}
        onValueChange={(v) => {
          setChoice(v);
          setCustom("");
        }}
        className="mt-3 gap-0.5"
        aria-labelledby={titleId}
        disabled={disabled || busy}
      >
        {q.options.map((o, i) => (
          <label
            key={o.id}
            className={cn(
              "flex min-h-9 cursor-pointer items-center gap-3 rounded-md px-2 py-1.5 text-ui text-fg-body transition-colors duration-[var(--sl-dur-fast)] hover:bg-subtle",
              choice === o.id && !custom.trim() && "bg-subtle",
            )}
          >
            <RadioGroupItem value={o.id} aria-describedby={o.detail ? `${o.id}-d` : undefined} />
            <span className="min-w-0 flex-1">
              <span className="block truncate">{o.label}</span>
              {o.detail ? (
                <span id={`${o.id}-d`} className="block truncate text-caption text-fg-subtle">
                  {o.detail}
                </span>
              ) : null}
            </span>
            <kbd className="hidden font-mono text-data text-fg-subtle sm:inline">{i + 1}</kbd>
          </label>
        ))}
      </RadioGroup>

      {q.allow_custom ? (
        <input
          type="text"
          value={custom}
          onChange={(e) => setCustom(e.target.value.slice(0, 500))}
          placeholder="Something else…"
          aria-label="Something else"
          disabled={disabled || busy}
          className="mt-1 h-9 w-full rounded-md bg-transparent px-2 text-ui text-fg placeholder:text-fg-subtle focus-visible:bg-subtle focus-visible:outline-none"
        />
      ) : null}

      <div className="mt-4 flex items-center justify-between gap-2">
        {count > 1 ? (
          <div className="flex items-center gap-1 text-caption tabular-nums text-fg-subtle">
            <button type="button" aria-label="Previous question" disabled={at === 0} onClick={() => onPage(-1)} className="grid size-6 place-items-center rounded hover:bg-muted disabled:opacity-40">
              <ChevronUp className="size-3.5" />
            </button>
            {at + 1}/{count}
            <button type="button" aria-label="Next question" disabled={at >= count - 1} onClick={() => onPage(1)} className="grid size-6 place-items-center rounded hover:bg-muted disabled:opacity-40">
              <ChevronDown className="size-3.5" />
            </button>
          </div>
        ) : (
          <span />
        )}
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" onClick={() => onSkip(q)} disabled={disabled || busy}>
            Skip
          </Button>
          <Button size="sm" onClick={submit} disabled={!canContinue} loading={busy}>
            Continue
          </Button>
        </div>
      </div>
    </div>
  );
}
