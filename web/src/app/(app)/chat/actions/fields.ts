/**
 * What each action kind shows and lets the user edit (ADR-0046). One table per kind, so a
 * new kind is a new case here, not a new card. Values are the server's payload; edits are
 * sent as typed `changes` and validated again on the server.
 */
import { stringList, type ActionOut } from "@/lib/api/actions";

export interface Field {
  key: string;
  label: string;
  display: string;
  editValue: string;
  editable: boolean;
  multiline?: boolean;
  inline?: boolean;
  missing?: boolean;
  hint?: string;
  input?: "datetime-local" | "date" | "select";
  options?: { value: string; label: string }[];
  before?: string;
  parse: (raw: string) => unknown;
}

const INVITES: Record<string, string> = {
  none: "Not sent",
  all: "Sent to every guest",
  externalOnly: "Sent to guests outside your organisation",
};
const PRIORITY = ["No priority", "Urgent", "High", "Medium", "Low"];

const text = (v: unknown) => (typeof v === "string" ? v : v == null ? "" : String(v));
const list = (raw: string) =>
  raw
    .split(/[,\n]/)
    .map((x) => x.trim())
    .filter(Boolean);

function field(key: string, label: string, value: unknown, opts: Partial<Field> = {}): Field {
  return { key, label, display: text(value), editValue: text(value), editable: true, parse: (raw) => raw, ...opts };
}

function time(key: "start" | "end", label: string, p: Record<string, unknown>): Field {
  return field(key, label, when(p[key], p.time_zone), {
    inline: true,
    input: "datetime-local",
    editValue: toLocalInput(p[key], p.time_zone),
    hint: text(p.time_zone),
    parse: (raw) => fromLocalInput(raw, p.time_zone),
  });
}

function invites(p: Record<string, unknown>): Field {
  return field("send_updates", "Notify guests", INVITES[text(p.send_updates)] ?? "Not sent", {
    inline: true,
    input: "select",
    editValue: text(p.send_updates) || "none",
    options: INVITE_OPTIONS,
  });
}

function when(iso: unknown, zone: unknown): string {
  if (typeof iso !== "string") return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const tz = typeof zone === "string" ? zone : undefined;
  try {
    return d.toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz });
  } catch {
    return d.toLocaleString();
  }
}

const INVITE_OPTIONS = Object.entries(INVITES).map(([value, label]) => ({ value, label }));

/** An instant as the event zone's wall clock, for a datetime-local input. */
export function toLocalInput(iso: unknown, zone: unknown): string {
  if (typeof iso !== "string" || Number.isNaN(Date.parse(iso))) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: typeof zone === "string" ? zone : "UTC", hourCycle: "h23",
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).formatToParts(new Date(iso)); // prettier-ignore
  const p = Object.fromEntries(parts.map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

/** Back to an instant: the offset that zone has at that wall-clock time (DST included). */
export function fromLocalInput(local: string, zone: unknown): string | null {
  const guess = Date.parse(`${local}:00Z`);
  if (Number.isNaN(guess)) return null;
  let t = guess;
  for (let i = 0; i < 2; i++) t += guess - Date.parse(`${toLocalInput(new Date(t).toISOString(), zone)}:00Z`);
  return new Date(t).toISOString();
}

export function fieldsFor(a: ActionOut): Field[] {
  const before = (a.flags.before ?? {}) as Record<string, unknown>;
  return kindFields(a).map((f) => (f.key in before ? { ...f, before: text(before[f.key]) } : f));
}

function kindFields(a: ActionOut): Field[] {
  const p = a.payload ?? {};
  const missing = new Set(a.missing);
  switch (a.kind) {
    case "text.prepare":
      return [field("title", "Title", p.title), field("body", "Content", p.body, { multiline: true })];
    case "linear.issue.create": {
      const priority = typeof p.priority === "number" ? p.priority : 0;
      return [
        field("title", "Title", p.title),
        field("description", "Description", p.description, { multiline: true }),
        field("team_id", "Team", p.team_name || p.team_id, { inline: true, editable: false }),
        field("assignee_id", "Assignee", p.assignee_name || p.assignee_id || "Unassigned", { inline: true, editable: false }),
        field("priority", "Priority", PRIORITY[priority] ?? "No priority", {
          inline: true,
          editValue: String(priority),
          input: "select",
          options: PRIORITY.map((label, i) => ({ value: String(i), label })),
          parse: (raw) => Number.parseInt(raw, 10) || 0,
        }),
        ...(stringList(p.label_names).length ? [field("label_ids", "Labels", stringList(p.label_names).join(", "), { inline: true, editable: false })] : []),
        ...(p.project_name ? [field("project_id", "Project", p.project_name, { inline: true, editable: false })] : []),
        field("due_date", "Due", p.due_date ?? "", { inline: true, input: "date", parse: (raw) => raw.trim() || null }),
      ];
    }
    case "linear.issue.update":
      return [
        field("identifier", "Issue", p.identifier || p.issue_id, { inline: true, editable: false }),
        ...(p.state_id ? [field("state_id", "Status", p.state_name || p.state_id, { inline: true, editable: false })] : []),
        ...(p.assignee_id ? [field("assignee_id", "Assignee", p.assignee_name || p.assignee_id, { inline: true, editable: false })] : []),
        ...(typeof p.priority === "number"
          ? [field("priority", "Priority", PRIORITY[p.priority] ?? "", { inline: true, editValue: String(p.priority), input: "select", options: PRIORITY.map((label, i) => ({ value: String(i), label })), parse: (raw) => Number.parseInt(raw, 10) || 0 })]
          : []),
        ...(p.due_date ? [field("due_date", "Due", p.due_date, { inline: true, input: "date" })] : []),
      ];
    case "linear.comment.create":
      return [field("identifier", "Issue", p.identifier, { inline: true, editable: false }), field("body", "Comment", p.body, { multiline: true })];
    case "calendar.event.update":
    case "calendar.event.cancel":
      return [
        ...(p.title ? [field("title", "Title", p.title, { editable: a.kind === "calendar.event.update" })] : []),
        ...(p.start ? [time("start", "Starts", p), time("end", "Ends", p)] : []),
        ...(typeof p.guests === "number" && p.guests > 0 ? [field("guests", "Guests", String(p.guests), { inline: true, editable: false }), invites(p)] : []),
      ];
    case "gmail.draft.create":
      return [
        field("to", "To", stringList(p.to).join(", "), { inline: true, missing: missing.has("to"), hint: "Comma-separated", parse: list }),
        field("cc", "Cc", stringList(p.cc).join(", "), { inline: true, hint: "Comma-separated", parse: list }),
        ...(stringList(p.bcc).length ? [field("bcc", "Bcc", stringList(p.bcc).join(", "), { inline: true, parse: list })] : []),
        field("subject", "Subject", p.subject, { inline: true }),
        field("body", "Message", p.body, { multiline: true }),
      ];
    case "gmail.draft.send":
      return [
        field("to", "To", stringList(p.to).join(", "), { inline: true, editable: false }),
        ...(stringList(p.cc).length ? [field("cc", "Cc", stringList(p.cc).join(", "), { inline: true, editable: false })] : []),
        field("subject", "Subject", p.subject, { inline: true, editable: false }),
        field("draft_id", "Draft", "The draft saved in your Gmail, unchanged", { editable: false }),
      ];
    case "calendar.event.create":
      return [
        field("title", "Title", p.title),
        time("start", "Starts", p),
        time("end", "Ends", p),
        field("attendees", "Guests", stringList(p.attendees).join(", ") || "Just you", { inline: true, editValue: stringList(p.attendees).join(", "), parse: list }),
        ...(p.location ? [field("location", "Where", p.location, { inline: true })] : []),
        invites(p),
        field("meet", "Video", p.meet ? "Google Meet link" : "None", { inline: true, editable: false }),
        field("description", "Agenda", p.description, { multiline: true }),
      ];
    case "discord.message.send":
      return [
        field("channel_id", "Channel", `#${text(p.channel_name || p.channel_id)}`, { inline: true, editable: false }),
        field("content", "Message", p.content, { multiline: true, hint: "Posted by the Slate bot, on your behalf" }),
      ];
    default:
      return Object.entries(p).map(([k, v]) => field(k, k, typeof v === "object" ? JSON.stringify(v) : v, { editable: false }));
  }
}
