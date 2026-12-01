"use client";

import {
  ArrowUpRight,
  Check,
  ChevronDown,
  CircleAlert,
  Clock,
  Copy,
  KeyRound,
  Pencil,
  RefreshCw,
  ShieldAlert,
  TriangleAlert,
  X,
} from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { toast } from "sonner";
import { ConnectorIcon } from "@/components/brand";
import { Pill, type PillVariant } from "@/components/status-pill";
import { Button } from "@/components/ui/button";
import {
  KIND_CONNECTOR,
  KIND_LABEL,
  approveLabel,
  cardState,
  doneLabel,
  grantCapability,
  stringList,
  useActionDetail,
  useApproveAction,
  useApproveAndSend,
  useConfirmSend,
  useEditAction,
  useRejectAction,
  useRetryAction,
  type ActionOut,
  type CardState,
} from "@/lib/api/actions";
import { errorMessage } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import { fieldsFor, type Field } from "./fields";

export const UNDO_SECONDS = 10;

const PILL: Record<CardState, { variant: PillVariant; label: string }> = {
  pending: { variant: "accent", label: "Needs approval" },
  blocked: { variant: "warning", label: "Needs details" },
  "needs-capability": { variant: "warning", label: "Needs permission" },
  "needs-connection": { variant: "warning", label: "Not connected" },
  executing: { variant: "accent", label: "Working" },
  succeeded: { variant: "success", label: "Done" },
  failed: { variant: "danger", label: "Failed" },
  unknown: { variant: "warning", label: "Checking" },
  stale: { variant: "warning", label: "Out of date" },
  expired: { variant: "neutral", label: "Expired" },
  rejected: { variant: "neutral", label: "Cancelled" },
  superseded: { variant: "neutral", label: "Replaced" },
};

/**
 * One proposed action (ADR-0046, UI_DESIGN §4.11). Shows exactly what will happen, lets the
 * user edit it, and runs it only on their click: the approval carries the version and hash
 * on screen, so an edit made elsewhere is refused instead of executed. Success text comes
 * from the verified result. Sending (risk "send") takes two steps and a 10 s Undo.
 */
export function ActionCard({ action, compact = false, sent = false, onDone, onRevise }: { action: ActionOut; compact?: boolean; /** A send of this draft already exists. */ sent?: boolean; onDone?: (a: ActionOut) => void; onRevise?: (prompt: string) => void }) {
  const state = cardState(action);
  const approve = useApproveAction();
  const edit = useEditAction();
  const reject = useRejectAction();
  const retry = useRetryAction();
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [countdown, setCountdown] = useState<number | null>(null);
  const confirmation = useRef<string | undefined>(undefined);
  const confirmSend = useConfirmSend();
  const send = useApproveAndSend();
  const draft = action.kind === "gmail.draft.create";
  const invites = action.kind === "calendar.event.create" && stringList(action.payload?.attendees).length > 0;
  const [showTimeline, setShowTimeline] = useState(false);
  const busy = approve.isPending || retry.isPending || send.isPending || edit.isPending || state === "executing";
  const live = useRef<HTMLDivElement>(null);
  const connector = KIND_CONNECTOR[action.kind] ?? null;
  const pill = PILL[state];
  const closed = state === "rejected" || state === "superseded" || state === "expired";

  useEffect(() => {
    if (countdown === null) return;
    const t = setTimeout(() => {
      if (countdown <= 1) {
        setCountdown(null);
        run(); // the Undo window passed: only now does the request leave the browser
      } else {
        setCountdown(countdown - 1);
      }
    }, 1000);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run() reads the current action
  }, [countdown]);

  function run() {
    if (draft) {
      send.mutate({ ...action, confirmation: confirmation.current ?? "" }, {
        onSuccess: ({ send: s }) => {
          if (s?.status === "succeeded") toast.success(doneLabel(s));
          else if (s) toast.error("Saved as a draft, but not sent.");
        },
        onError: (e) => toast.error(errorMessage(e)),
      });
      return;
    }
    if (action.status === "failed") {
      retry.mutate({ id: action.id, confirmation: confirmation.current }, { onError: (e) => toast.error(errorMessage(e)) });
      return;
    }
    approve.mutate({ ...action, confirmation: confirmation.current }, {
      onSuccess: (done) => {
        onDone?.(done);
        if (done.status === "succeeded") toast.success(doneLabel(done));
      },
      onError: (e) => toast.error(errorMessage(e)),
    });
  }

  /** Create with or without telling the guests: the choice is part of what is approved. */
  function createEvent(notify: boolean) {
    edit.mutate({ id: action.id, version: action.version, changes: { send_updates: notify ? "all" : "none" } }, {
      onSuccess: (saved) => approve.mutate(saved, {
        onSuccess: (done) => { if (done.status === "succeeded") toast.success(doneLabel(done)); },
        onError: (e) => toast.error(errorMessage(e)),
      }),
      onError: (e) => toast.error(errorMessage(e)),
    });
  }

  function onPrimary() {
    if (action.risk === "send" || draft || invites) {
      setConfirming(true);
      return;
    }
    run();
  }

  function onKey(e: KeyboardEvent<HTMLElement>) {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && state === "pending" && !editing && !draft && !invites && action.risk !== "send") {
      e.preventDefault();
      run();
    }
  }

  if (closed && compact) {
    return (
      <div className="flex h-9 items-center gap-2 rounded-lg border border-border bg-subtle px-3 text-caption text-fg-subtle">
        {connector ? <ConnectorIcon connector={connector} className="size-3.5" /> : null}
        <span className="truncate">{titleOf(action)}</span>
        <span className="ml-auto">{pill.label}</span>
      </div>
    );
  }

  return (
    <article
      aria-label={`${KIND_LABEL[action.kind] ?? "Action"}: ${titleOf(action)}`}
      onKeyDown={onKey}
      className={cn(
        "sl-card-morph w-full overflow-hidden rounded-xl border bg-bg shadow-xs transition-colors duration-[var(--sl-dur-base)]",
        state === "succeeded" ? "border-success-border" : state === "failed" ? "border-danger-border" : "border-border",
        closed && "opacity-70",
      )}
    >
      <div ref={live} aria-live="polite" className="sr-only">
        {state === "succeeded" ? doneLabel(action) : state === "failed" ? `Failed: ${action.error ?? ""}` : ""}
      </div>
      <header className="flex items-center gap-2 border-b border-border px-4 py-2.5">
        {connector ? <ConnectorIcon connector={connector} className="size-4" /> : <Copy className="size-4 text-fg-subtle" aria-hidden="true" />}
        <span className="text-caption font-medium text-fg-muted">{KIND_LABEL[action.kind] ?? action.kind}</span>
        {action.risk === "send" || action.risk === "notify" ? (
          <span className="text-caption text-fg-subtle">· {action.risk === "send" ? "can't be undone" : "notifies people"}</span>
        ) : null}
        <span className="ml-auto">
          <Pill variant={pill.variant} icon={state === "succeeded" ? <Check className="size-3" /> : undefined}>
            {pill.label}
          </Pill>
        </span>
      </header>

      {state === "succeeded" ? (
        <Succeeded action={action} onSend={draft && !sent ? () => setConfirming(true) : undefined} />
      ) : (
        <div className="flex flex-col gap-3 px-4 py-3">
          <Banner action={action} state={state} />
          {editing ? (
            <Editor action={action} saving={edit.isPending} onCancel={() => setEditing(false)} onSave={(changes) =>
              edit.mutate({ id: action.id, version: action.version, changes }, {
                onSuccess: () => setEditing(false),
                onError: (e) => toast.error(errorMessage(e)),
              })} />
          ) : (
            <Preview action={action} />
          )}
          <Evidence action={action} />
        </div>
      )}

      {confirming && countdown === null ? (
        <SendConfirm action={action} onCancel={() => setConfirming(false)} busy={confirmSend.isPending || edit.isPending} onConfirm={() => invites ? (setConfirming(false), createEvent(true)) : confirmSend.mutate(action, {
          onSuccess: (c) => {
            confirmation.current = c.confirmation;
            setConfirming(false);
            setCountdown(c.wait_s + 1); // the server refuses it any earlier
          },
          onError: (e) => toast.error(errorMessage(e)),
        })} />
      ) : null}
      {countdown !== null ? <Undo seconds={countdown} onUndo={() => setCountdown(null)} /> : null}

      {!editing && !confirming && countdown === null ? (
        <footer className="flex flex-wrap items-center gap-2 border-t border-border bg-subtle px-4 py-2.5">
          <Actions
            action={action}
            state={state}
            busy={busy}
            onPrimary={onPrimary}
            onEdit={() => setEditing(true)}
            onReject={() => reject.mutate(action.id, { onError: (e) => toast.error(errorMessage(e)) })}
            onRetry={() => action.risk === "send" ? setConfirming(true) : retry.mutate({ id: action.id }, { onError: (e) => toast.error(errorMessage(e)) })}
            onSecondary={draft ? () => approve.mutate(action, {
              onSuccess: (d) => { if (d.status === "succeeded") toast.success(doneLabel(d)); },
              onError: (e) => toast.error(errorMessage(e)),
            }) : invites ? () => createEvent(false) : undefined}
          />
          {onRevise && (state === "pending" || state === "stale") && action.risk !== "send" ? (
            <Button size="sm" variant="ghost" onClick={() => onRevise(`Change the ${(KIND_LABEL[action.kind] ?? "proposal").toLowerCase()} "${titleOf(action)}": `)}>
              Ask Slate to change it
            </Button>
          ) : null}
          <button
            type="button"
            onClick={() => setShowTimeline((s) => !s)}
            aria-expanded={showTimeline}
            className="ml-auto inline-flex items-center gap-1 text-caption text-fg-subtle hover:text-fg"
          >
            History <ChevronDown className={cn("size-3 transition-transform", showTimeline && "rotate-180")} />
          </button>
        </footer>
      ) : null}
      {showTimeline ? <Timeline id={action.id} /> : null}
    </article>
  );
}

function titleOf(a: ActionOut): string {
  const p = a.payload ?? {};
  const t = p.title ?? p.subject ?? p.identifier ?? p.channel_name;
  return typeof t === "string" && t ? t : KIND_LABEL[a.kind] ?? "Action";
}

// ---------------------------------------------------------------- body

function Preview({ action }: { action: ActionOut }) {
  if (!action.payload) return <p className="text-ui text-fg-subtle">This action&apos;s content was cleared after 30 days.</p>;
  const flagged = stringList(action.flags.unsupported);
  return (
    <dl className="flex flex-col gap-2">
      {fieldsFor(action).map((f) => (
        <div key={f.key} className={cn("grid gap-0.5", f.inline && "grid-cols-[96px_1fr] items-baseline gap-2")}>
          <dt className="text-caption text-fg-subtle">{f.label}</dt>
          <dd className={cn("min-w-0 text-ui text-fg-body", f.multiline && "whitespace-pre-wrap", f.missing && "text-warning")}>
            {f.before !== undefined ? (
              <span className="text-fg-subtle">
                <span className="sr-only">was </span>
                <s>{f.before}</s> <span aria-hidden="true">→ </span>
                <span className="sr-only">now </span>
              </span>
            ) : null}
            {f.missing ? "Needed" : <Highlighted text={f.display} flags={flagged} />}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Facts found in no source get the warm mark (never a citation colour) and a title. */
function Highlighted({ text, flags }: { text: string; flags: string[] }) {
  if (!flags.length || !text) return <>{text || "—"}</>;
  const pattern = new RegExp(`(${flags.map((f) => f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
  return (
    <>
      {text.split(pattern).map((part, i) =>
        flags.includes(part) ? (
          <mark key={i} title="Not found in your sources: check it" className="rounded-xs bg-mark px-0.5 text-fg">
            {part}
          </mark>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}

function Editor({ action, saving, onCancel, onSave }: { action: ActionOut; saving: boolean; onCancel: () => void; onSave: (changes: Record<string, unknown>) => void }) {
  const fields = fieldsFor(action).filter((f) => f.editable);
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.key, f.editValue])));
  const first = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  useEffect(() => first.current?.focus(), []);
  const changed = fields.filter((f) => values[f.key] !== f.editValue);
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(Object.fromEntries(changed.map((f) => [f.key, f.parse(values[f.key] ?? "")])));
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") onCancel();
      }}
    >
      {fields.map((f, i) => (
        <label key={f.key} className="grid gap-1">
          <span className="text-caption text-fg-subtle">{f.label}</span>
          {f.multiline ? (
            <textarea
              ref={i === 0 ? first : undefined}
              value={values[f.key]}
              rows={Math.min(12, Math.max(3, (values[f.key] ?? "").split("\n").length + 1))}
              onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              className="w-full resize-y rounded-md border border-border-input bg-bg px-2.5 py-2 text-ui text-fg focus-visible:outline-2 focus-visible:outline-brand"
            />
          ) : f.options ? (
            <select
              value={values[f.key]}
              onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              className="h-9 w-full rounded-md border border-border-input bg-bg px-2 text-ui text-fg focus-visible:outline-2 focus-visible:outline-brand"
            >
              {f.options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          ) : (
            <input
              type={f.input === "date" || f.input === "datetime-local" ? f.input : "text"}
              ref={i === 0 ? first : undefined}
              value={values[f.key]}
              onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              className="h-9 w-full rounded-md border border-border-input bg-bg px-2.5 text-ui text-fg focus-visible:outline-2 focus-visible:outline-brand"
            />
          )}
          {f.hint ? <span className="text-caption text-fg-subtle">{f.hint}</span> : null}
        </label>
      ))}
      <div className="flex justify-end gap-2">
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={!changed.length} loading={saving}>
          Save changes
        </Button>
      </div>
    </form>
  );
}

function Evidence({ action }: { action: ActionOut }) {
  const evidence = action.evidence.filter((e) => typeof e.title === "string");
  const assumptions = action.assumptions;
  if (!evidence.length && !assumptions.length) return null;
  return (
    <div className="flex flex-col gap-1.5 border-t border-border pt-2.5">
      {evidence.length ? (
        <p className="flex flex-wrap items-center gap-1.5 text-caption text-fg-subtle">
          Based on
          {evidence.slice(0, 4).map((e, i) => (
            <span key={i} className="inline-flex max-w-[220px] items-center gap-1 rounded-sm border border-border px-1.5 py-0.5 text-fg-muted">
              {typeof e.connector === "string" ? <ConnectorIcon connector={e.connector} className="size-3" /> : null}
              <span className="truncate">{String(e.title)}</span>
            </span>
          ))}
          {evidence.length > 4 ? <span>+{evidence.length - 4}</span> : null}
        </p>
      ) : null}
      {assumptions.length ? (
        <ul className="flex flex-col gap-0.5 text-caption text-fg-muted">
          {assumptions.map((a, i) => (
            <li key={i}>Assumed: {a}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function Banner({ action, state }: { action: ActionOut; state: CardState }) {
  const suggested = stringList(action.flags.suggested_recipients);
  const unsupported = stringList(action.flags.unsupported);
  const items: ReactNode[] = [];
  if (state === "needs-capability") items.push(<CapabilityPrompt key="cap" action={action} />);
  if (state === "needs-connection")
    items.push(
      <Note key="conn" tone="warning" icon={<KeyRound />}>
        Connect {KIND_LABEL[action.kind]?.split(" ")[0] ?? "this app"} in{" "}
        <a href="/integrations" className="underline">Integrations</a> first.
      </Note>,
    );
  if (state === "stale") items.push(<Note key="stale" tone="warning" icon={<TriangleAlert />}>{action.stale_reason ?? "Something changed since this was prepared."} Edit it or prepare it again.</Note>);
  if (state === "blocked" && action.blocked) items.push(<Note key="b" tone="warning" icon={<CircleAlert />}>{action.blocked}</Note>);
  if (state === "failed") items.push(<Note key="f" tone="danger" icon={<CircleAlert />}>{action.error ?? "It didn't go through."} Nothing else was changed.</Note>);
  if (state === "unknown") items.push(<Note key="u" tone="warning" icon={<Clock />}>Slate couldn&apos;t confirm the result yet. It&apos;s checking, and won&apos;t run it twice.</Note>);
  if (state === "expired") items.push(<Note key="e" tone="neutral" icon={<Clock />}>This proposal expired. Ask again to prepare a fresh one.</Note>);
  if (unsupported.length && state === "pending") items.push(<Note key="g" tone="warning" icon={<ShieldAlert />}>Highlighted details weren&apos;t found in your sources. Check them before approving.</Note>);
  if (suggested.length) items.push(<SuggestedRecipients key="r" action={action} addresses={suggested} />);
  return items.length ? <div className="flex flex-col gap-2">{items}</div> : null;
}

function Note({ tone, icon, children }: { tone: "warning" | "danger" | "neutral"; icon: ReactNode; children: ReactNode }) {
  return (
    <div
      className={cn(
        "flex items-start gap-2 rounded-md border px-3 py-2 text-caption [&_svg]:mt-0.5 [&_svg]:size-3.5 [&_svg]:shrink-0",
        tone === "warning" && "border-warning-border bg-warning-subtle text-warning",
        tone === "danger" && "border-danger-border bg-danger-subtle text-danger",
        tone === "neutral" && "border-border bg-subtle text-fg-muted",
      )}
    >
      {icon}
      <span>{children}</span>
    </div>
  );
}

function CapabilityPrompt({ action }: { action: ActionOut }) {
  const need = action.flags.needs_capability as { provider?: string; capability?: string } | undefined;
  const [going, setGoing] = useState(false);
  if (!need?.provider || !need.capability) return null;
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-md border border-border bg-subtle px-3 py-2.5">
      <KeyRound className="size-4 text-fg-muted" aria-hidden="true" />
      <p className="min-w-0 flex-1 text-caption text-fg-muted">
        Slate can read {KIND_LABEL[action.kind]?.split(" ")[0]} but hasn&apos;t been allowed to make this change. Your proposal waits here.
      </p>
      <Button
        size="sm"
        loading={going}
        onClick={async () => {
          setGoing(true);
          try {
            const here = window.location.pathname + window.location.search;
            window.location.assign(await grantCapability(need.provider!, need.capability!, here));
          } catch (e) {
            setGoing(false);
            toast.error(errorMessage(e));
          }
        }}
      >
        Allow
      </Button>
    </div>
  );
}

function SuggestedRecipients({ action, addresses }: { action: ActionOut; addresses: string[] }) {
  const edit = useEditAction();
  const field = action.kind === "calendar.event.create" ? "attendees" : "cc";
  const current = stringList(action.payload?.[field]);
  return (
    <div className="rounded-md border border-warning-border bg-warning-subtle px-3 py-2 text-caption text-warning">
      <p className="flex items-center gap-1.5 font-medium">
        <ShieldAlert className="size-3.5" aria-hidden="true" /> Found in message text, not added
      </p>
      <p className="mt-0.5 text-fg-muted">Add one only if you meant to include them.</p>
      <ul className="mt-1.5 flex flex-wrap gap-1.5">
        {addresses.map((a) => (
          <li key={a}>
            <button
              type="button"
              disabled={edit.isPending}
              onClick={() => edit.mutate({ id: action.id, version: action.version, changes: { [field]: [...current, a] } }, { onError: (e) => toast.error(errorMessage(e)) })}
              className="inline-flex h-6 items-center gap-1 rounded-full border border-border bg-bg px-2 text-fg-muted hover:border-border-strong hover:text-fg"
            >
              + {a}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- controls

function Actions({ action, state, busy, onPrimary, onSecondary, onEdit, onReject, onRetry }: {
  onSecondary?: () => void;
  action: ActionOut; state: CardState; busy: boolean; onPrimary: () => void; onEdit: () => void; onReject: () => void; onRetry: () => void;
}) {
  if (state === "rejected" || state === "superseded" || state === "expired") return null;
  if (state === "unknown") {
    return <span className="inline-flex items-center gap-1.5 text-caption text-fg-muted"><RefreshCw className="size-3 animate-spin motion-reduce:animate-none" /> Confirming with the provider</span>;
  }
  if (state === "succeeded") return null;
  if (state === "failed") {
    return (
      <>
        <Button size="sm" onClick={onRetry} loading={busy}><RefreshCw /> {action.risk === "send" ? "Try sending again" : "Try again"}</Button>
        <Button size="sm" variant="ghost" onClick={onEdit}><Pencil /> Edit</Button>
        <Button size="sm" variant="ghost" onClick={onReject}><X /> Discard</Button>
      </>
    );
  }
  const can = state === "pending";
  return (
    <>
      <Button size="sm" onClick={onPrimary} disabled={!can || busy} loading={busy} title={can ? undefined : action.blocked ?? undefined}>
        {action.kind === "calendar.event.create" && onSecondary ? "Create and invite" : approveLabel(action)}
      </Button>
      {onSecondary ? (
        <Button size="sm" variant="secondary" onClick={onSecondary} disabled={!can || busy}>
          {action.kind === "gmail.draft.create" ? "Keep as draft" : "Create without inviting"}
        </Button>
      ) : null}
      {fieldsFor(action).some((f) => f.editable) ? (
        <Button size="sm" variant="ghost" onClick={onEdit} disabled={busy || !action.payload}><Pencil /> Edit</Button>
      ) : null}
      <Button size="sm" variant="ghost" onClick={onReject} disabled={busy}><X /> Discard</Button>
    </>
  );
}

/** The second confirmation: who gets it, what, and that it can't be taken back. */
function SendConfirm({ action, busy, onCancel, onConfirm }: { action: ActionOut; busy: boolean; onCancel: () => void; onConfirm: () => void }) {
  const p = action.payload ?? {};
  const email = action.kind.startsWith("gmail.");
  const event = action.kind === "calendar.event.create";
  const to = event ? stringList(p.attendees) : stringList(p.to);
  const cc = [...stringList(p.cc), ...stringList(p.bcc)];
  return (
    <div role="alertdialog" aria-label="Confirm" className="flex flex-col gap-2 border-t border-border bg-warning-subtle px-4 py-3 animate-in fade-in duration-150 motion-reduce:animate-none">
      <p className="text-ui font-semibold text-fg">{email ? "Send this email?" : event ? "Create it and invite these people?" : `${approveLabel(action)}?`}</p>
      {to.length ? (
        <p className="text-caption break-words text-fg-body">
          To {to.join(", ")}
          {cc.length ? `, cc ${cc.join(", ")}` : ""}
          {" · "}&ldquo;{titleOf(action)}&rdquo;
        </p>
      ) : null}
      <p className="text-caption text-fg-muted">{email ? "It can't be unsent. You get 10 seconds to undo." : "They'll be told straight away."}</p>
      <div className="flex gap-2">
        <Button size="sm" variant="danger" loading={busy} onClick={onConfirm}>
          {email ? "Yes, send it" : event ? "Yes, invite them" : "Yes"}
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel} autoFocus>
          Go back
        </Button>
      </div>
    </div>
  );
}

function Undo({ seconds, onUndo }: { seconds: number; onUndo: () => void }) {
  return (
    <div className="relative flex items-center gap-3 overflow-hidden border-t border-border bg-subtle px-4 py-2.5">
      <span role="status" className="text-ui text-fg-body tabular-nums">Sending in {seconds} s</span>
      <Button size="sm" variant="secondary" onClick={onUndo} autoFocus>Undo</Button>
      <span aria-hidden="true" className="sl-undo-bar absolute bottom-0 left-0 h-0.5 bg-brand" style={{ animationDuration: `${UNDO_SECONDS}s` }} />
    </div>
  );
}

function Succeeded({ action, onSend }: { action: ActionOut; onSend?: () => void }) {
  const url = typeof action.result?.url === "string" ? action.result.url : null;
  const external = typeof action.result?.external_id === "string" ? action.result.external_id : null;
  return (
    <div className="flex items-center gap-3 px-4 py-3">
      <span className="grid size-7 place-items-center rounded-full bg-success-subtle text-success">
        <svg viewBox="0 0 16 16" className="size-4" aria-hidden="true">
          <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="sl-check-draw" />
        </svg>
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-ui font-medium text-fg">{titleOf(action)}</p>
        <p className="text-caption text-fg-muted">
          {doneLabel(action)}
          {external && action.kind !== "text.prepare" && !doneLabel(action).includes(external) ? ` · ${external}` : ""}
        </p>
      </div>
      {onSend ? (
        <Button size="sm" onClick={onSend}>
          Send
        </Button>
      ) : null}
      {url ? (
        <Button size="sm" variant="secondary" asChild>
          <a href={url} target="_blank" rel="noreferrer noopener">Open <ArrowUpRight /></a>
        </Button>
      ) : action.kind === "text.prepare" && action.payload ? (
        <Button size="sm" variant="secondary" onClick={() => void navigator.clipboard.writeText(String(action.payload?.body ?? "")).then(() => toast.success("Copied"))}>
          <Copy /> Copy
        </Button>
      ) : null}
    </div>
  );
}

const EVENT_LABEL: Record<string, string> = {
  propose: "Prepared",
  edit: "Edited",
  claim: "Approved",
  reject: "Cancelled",
  expire: "Expired",
  supersede: "Replaced",
  preflight_failed: "Re-checked: out of date",
  succeed: "Done and verified",
  fail: "Failed",
  lose: "No reply from the provider",
  verified_found: "Confirmed done",
  verified_missing: "Confirmed not done",
  retry: "Retried",
};

function Timeline({ id }: { id: string }) {
  const detail = useActionDetail(id, true);
  if (detail.isPending) return <div className="h-16 animate-pulse border-t border-border bg-subtle" />;
  if (detail.isError) return <p className="border-t border-border px-4 py-2 text-caption text-danger">The history couldn&apos;t load.</p>;
  return (
    <ol className="flex flex-col gap-1 border-t border-border px-4 py-2.5">
      {detail.data.events.map((e, i) => (
        <li key={i} className="flex items-center gap-2 text-caption text-fg-muted">
          <span className="size-1.5 rounded-full bg-border-strong" aria-hidden="true" />
          <span className="text-fg-body">{EVENT_LABEL[e.event] ?? e.event}</span>
          <time className="ml-auto tabular-nums text-fg-subtle" dateTime={e.created_at}>
            {new Date(e.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </time>
        </li>
      ))}
    </ol>
  );
}

export type { Field };
