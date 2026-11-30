"""Agent actions (ADR-0046): proposals that a person approves and the server executes once.

The model can only *propose*. A proposal is a typed payload of one ``ActionKind``, stored
with status ``proposed``. Only the user's own approval, bound to the payload's hash and
version, moves it on, and only the server talks to the provider.

This module holds the pure parts:

* ``ActionKind`` and one strict Pydantic payload per kind (``extra="forbid"``, capped
  lengths). An invalid payload never becomes a row.
* ``RiskTier``: ``prepare`` (no external effect), ``write`` (reversible, the user's own
  account), ``notify`` (others get something, e.g. invites), ``send`` (irreversible).
* The state machine (``transition``): the only way a status changes.
* ``payload_hash``: SHA-256 of canonical JSON, so approval binds to exact content.
* ``grounding_flags``: facts in a draft (dates, times, amounts, addresses, names) found in
  neither the evidence nor the user's words, shown on the card, never silently removed.
* ``unknown_addresses``: recipients that came from nowhere the user can vouch for.

Pure: no I/O.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from core.domain.errors import Conflict, ValidationFailed
from core.domain.ids import UserId, WorkspaceId

PROPOSAL_TTL = timedelta(hours=24)
MAX_TITLE = 255
MAX_BODY = 20_000
MAX_RECIPIENTS = 50
MAX_LABELS = 20
MAX_PLAN_STEPS = 5


class ActionKind(StrEnum):
    TEXT_PREPARE = "text.prepare"
    LINEAR_ISSUE_CREATE = "linear.issue.create"
    LINEAR_ISSUE_UPDATE = "linear.issue.update"
    GMAIL_DRAFT_CREATE = "gmail.draft.create"
    GMAIL_DRAFT_SEND = "gmail.draft.send"
    CALENDAR_EVENT_CREATE = "calendar.event.create"
    DISCORD_MESSAGE_SEND = "discord.message.send"
    LINEAR_COMMENT_CREATE = "linear.comment.create"
    CALENDAR_EVENT_UPDATE = "calendar.event.update"
    CALENDAR_EVENT_CANCEL = "calendar.event.cancel"


class RiskTier(StrEnum):
    PREPARE = "prepare"
    WRITE = "write"
    NOTIFY = "notify"
    SEND = "send"


class Status(StrEnum):
    PROPOSED = "proposed"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"
    REJECTED = "rejected"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


TERMINAL = frozenset({Status.SUCCEEDED, Status.REJECTED, Status.EXPIRED, Status.SUPERSEDED})
PENDING = frozenset({Status.PROPOSED, Status.FAILED, Status.UNKNOWN})


class Event(StrEnum):
    PROPOSE = "propose"  # recorded on creation; not a transition
    EDIT = "edit"
    CLAIM = "claim"  # approval: proposed -> executing (compare-and-set in SQL)
    REJECT = "reject"
    EXPIRE = "expire"
    SUPERSEDE = "supersede"
    PREFLIGHT_FAILED = "preflight_failed"  # executing -> proposed, marked stale
    SUCCEED = "succeed"
    FAIL = "fail"
    LOSE = "lose"  # the reply never came: executing -> unknown
    VERIFIED_FOUND = "verified_found"
    VERIFIED_MISSING = "verified_missing"
    RETRY = "retry"


_TRANSITIONS: dict[tuple[Status, Event], Status] = {
    (Status.PROPOSED, Event.EDIT): Status.PROPOSED,
    (Status.PROPOSED, Event.CLAIM): Status.EXECUTING,
    (Status.PROPOSED, Event.REJECT): Status.REJECTED,
    (Status.PROPOSED, Event.EXPIRE): Status.EXPIRED,
    (Status.PROPOSED, Event.SUPERSEDE): Status.SUPERSEDED,
    (Status.EXECUTING, Event.PREFLIGHT_FAILED): Status.PROPOSED,
    (Status.EXECUTING, Event.SUCCEED): Status.SUCCEEDED,
    (Status.EXECUTING, Event.FAIL): Status.FAILED,
    (Status.EXECUTING, Event.LOSE): Status.UNKNOWN,
    (Status.UNKNOWN, Event.VERIFIED_FOUND): Status.SUCCEEDED,
    (Status.UNKNOWN, Event.VERIFIED_MISSING): Status.FAILED,
    (Status.FAILED, Event.RETRY): Status.EXECUTING,
    (Status.FAILED, Event.EDIT): Status.PROPOSED,  # fix the field the provider refused
    (Status.FAILED, Event.REJECT): Status.REJECTED,
}


def transition(status: Status, event: Event) -> Status:
    """The next status, or Conflict: nothing else may change an action's status."""
    nxt = _TRANSITIONS.get((status, event))
    if nxt is None:
        raise Conflict(f"An action that is {status.value} can't be {_PAST[event]}.")
    return nxt


_PAST: dict[Event, str] = {
    Event.PROPOSE: "proposed again",
    Event.EDIT: "edited",
    Event.CLAIM: "approved",
    Event.REJECT: "cancelled",
    Event.EXPIRE: "expired",
    Event.SUPERSEDE: "replaced",
    Event.PREFLIGHT_FAILED: "re-checked",
    Event.SUCCEED: "completed",
    Event.FAIL: "failed",
    Event.LOSE: "lost",
    Event.VERIFIED_FOUND: "confirmed",
    Event.VERIFIED_MISSING: "confirmed",
    Event.RETRY: "retried",
}


# ---------------------------------------------------------------- payloads

_Strict = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)
Title = Annotated[str, Field(min_length=1, max_length=MAX_TITLE)]
Body = Annotated[str, Field(max_length=MAX_BODY)]
_EMAIL_RE = r"^[^@\s<>\"]+@[^@\s<>\"]+\.[^@\s<>\"]+$"
Email = Annotated[str, Field(min_length=3, max_length=320, pattern=_EMAIL_RE)]
ShortId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_\-:.]+$")]
Label = Annotated[str, Field(max_length=120)]


class TextPrepare(BaseModel):
    """A document, report, agenda or message to copy: no external effect."""

    model_config = _Strict
    title: Title
    body: Body = Field(min_length=1)


class LinearIssueCreate(BaseModel):
    model_config = _Strict
    team_id: ShortId
    team_name: Label = ""
    title: Title
    description: Body = ""
    assignee_id: ShortId | None = None
    assignee_name: Label = ""
    priority: int = Field(default=0, ge=0, le=4)  # Linear: 0 none, 1 urgent ... 4 low
    label_ids: list[ShortId] = Field(default_factory=list[str], max_length=MAX_LABELS)
    label_names: list[Label] = Field(default_factory=list[str], max_length=MAX_LABELS)
    project_id: ShortId | None = None
    project_name: Label = ""
    due_date: date | None = None


class LinearIssueUpdate(BaseModel):
    model_config = _Strict
    issue_id: ShortId
    identifier: Label = ""
    state_id: ShortId | None = None
    state_name: Label = ""
    priority: int | None = Field(default=None, ge=0, le=4)
    assignee_id: ShortId | None = None
    assignee_name: Label = ""
    due_date: date | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> LinearIssueUpdate:
        if not (self.state_id or self.priority is not None or self.assignee_id or self.due_date):
            raise ValueError("an update must change something")
        return self


class LinearCommentCreate(BaseModel):
    model_config = _Strict
    issue_id: ShortId
    identifier: Label = ""
    body: Body = Field(min_length=1)


class GmailDraftCreate(BaseModel):
    model_config = _Strict
    thread_id: ShortId | None = None  # Gmail's thread id: the reply lands in that thread
    to: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    cc: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    bcc: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    subject: Title
    body: Body = Field(min_length=1)
    in_reply_to: Annotated[str, Field(max_length=998)] | None = None
    references: list[Annotated[str, Field(max_length=998)]] = Field(
        default_factory=list[str], max_length=50
    )

    @field_validator("subject", "in_reply_to")
    @classmethod
    def _one_line(cls, v: str | None) -> str | None:
        if v is not None and ("\r" in v or "\n" in v):
            raise ValueError("must be one line")  # header injection
        return v


class GmailDraftSend(BaseModel):
    """Send a draft Slate saved. Built by the server from the succeeded draft action, only
    when the user asks (never proposed by the model); the fields restate who gets it."""

    model_config = _Strict
    draft_action_id: UUID
    draft_id: ShortId
    message_id: Annotated[str, Field(max_length=998)]
    to: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    cc: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    bcc: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    subject: Title


@dataclass(frozen=True, slots=True)
class ThreadHeaders:
    """An email thread's live headers (ADR-0046 §8.6): what a reply needs, read at prepare
    time and again before saving. Addresses come from headers, never from body text."""

    thread_id: str
    subject: str
    last_message_id: str
    references: tuple[str, ...]
    reply_to: tuple[str, ...]  # whom a reply goes to (Reply-To or From of the last inbound)
    cc: tuple[str, ...]  # others on the last message, minus the user
    participants: tuple[str, ...]
    message_count: int


GMAIL_THREAD_PREFIX = "https://mail.google.com/mail/u/0/#all/"


def thread_id_from_uri(uri: str | None) -> str | None:
    """The Gmail thread id in an indexed thread's link (``.../#all/<id>``), if it is one:
    structured data stored at sync, never anything the model wrote."""
    if not uri or not uri.startswith(GMAIL_THREAD_PREFIX):
        return None
    tid = uri.removeprefix(GMAIL_THREAD_PREFIX)
    return tid if tid.isalnum() and len(tid) <= 64 else None


def message_id_for(action_id: UUID) -> str:
    """The Message-ID Slate gives a draft it saves: how a lost write, and later the sent
    email, are found again (``rfc822msgid:``)."""
    return f"<slate-{action_id}@actions.slate.invalid>"


def reply_subject(subject: str) -> str:
    clean = " ".join(subject.split())[: MAX_TITLE - 4] or "(no subject)"
    return clean if clean.lower().startswith("re:") else f"Re: {clean}"


class CalendarEventCreate(BaseModel):
    model_config = _Strict
    title: Title
    start: datetime
    end: datetime
    time_zone: Annotated[str, Field(min_length=1, max_length=64)]
    attendees: list[Email] = Field(default_factory=list[str], max_length=MAX_RECIPIENTS)
    location: Label = ""
    description: Body = ""
    meet: bool = False
    send_updates: Literal["none", "all", "externalOnly"] = "none"

    @model_validator(mode="after")
    def _ordered(self) -> CalendarEventCreate:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("start and end need a time zone offset")
        if self.end <= self.start:
            raise ValueError("the event must end after it starts")
        if self.end - self.start > timedelta(days=14):
            raise ValueError("the event is longer than 14 days")
        return self


SendUpdates = Literal["none", "all", "externalOnly"]


class CalendarEventUpdate(BaseModel):
    """A new title or time for one event (one instance of a recurring one)."""

    model_config = _Strict
    event_id: ShortId
    title: Annotated[str, Field(max_length=MAX_TITLE)] = ""
    start: datetime | None = None
    end: datetime | None = None
    time_zone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC"
    guests: int = Field(default=0, ge=0)
    send_updates: SendUpdates = "none"

    @model_validator(mode="after")
    def _valid(self) -> CalendarEventUpdate:
        if (self.start is None) != (self.end is None):
            raise ValueError("give both start and end")
        if self.start is None and not self.title:
            raise ValueError("an update must change something")
        if self.start is not None and self.end is not None:
            if self.start.tzinfo is None or self.end.tzinfo is None:
                raise ValueError("start and end need a time zone offset")
            if not timedelta(0) < self.end - self.start <= timedelta(days=14):
                raise ValueError("the event must end after it starts, within 14 days")
        return self


class CalendarEventCancel(BaseModel):
    model_config = _Strict
    event_id: ShortId
    title: Label = ""
    guests: int = Field(default=0, ge=0)
    send_updates: SendUpdates = "none"


class DiscordMessageSend(BaseModel):
    model_config = _Strict
    source_id: UUID
    channel_id: Annotated[str, Field(pattern=r"^\d{17,20}$")]
    channel_name: Label = ""
    content: Annotated[str, Field(min_length=1, max_length=1900)]  # room for the footer


Payload = (
    TextPrepare
    | LinearIssueCreate
    | LinearIssueUpdate
    | GmailDraftCreate
    | GmailDraftSend
    | CalendarEventCreate
    | DiscordMessageSend
    | LinearCommentCreate
    | CalendarEventUpdate
    | CalendarEventCancel
)

PAYLOADS: dict[ActionKind, type[BaseModel]] = {
    ActionKind.TEXT_PREPARE: TextPrepare,
    ActionKind.LINEAR_ISSUE_CREATE: LinearIssueCreate,
    ActionKind.LINEAR_ISSUE_UPDATE: LinearIssueUpdate,
    ActionKind.GMAIL_DRAFT_CREATE: GmailDraftCreate,
    ActionKind.GMAIL_DRAFT_SEND: GmailDraftSend,
    ActionKind.CALENDAR_EVENT_CREATE: CalendarEventCreate,
    ActionKind.DISCORD_MESSAGE_SEND: DiscordMessageSend,
    ActionKind.LINEAR_COMMENT_CREATE: LinearCommentCreate,
    ActionKind.CALENDAR_EVENT_UPDATE: CalendarEventUpdate,
    ActionKind.CALENDAR_EVENT_CANCEL: CalendarEventCancel,
}

# What a user may edit on a card. Ids, threading headers and recipients' provenance are the
# server's: changing them would turn a reviewed proposal into a different action.
EDITABLE: dict[ActionKind, frozenset[str]] = {
    ActionKind.TEXT_PREPARE: frozenset({"title", "body"}),
    ActionKind.LINEAR_ISSUE_CREATE: frozenset({"title", "description", "priority", "due_date",
                                               "assignee_id"}),
    ActionKind.LINEAR_ISSUE_UPDATE: frozenset({"priority", "due_date"}),
    ActionKind.LINEAR_COMMENT_CREATE: frozenset({"body"}),
    ActionKind.GMAIL_DRAFT_CREATE: frozenset({"to", "cc", "bcc", "subject", "body"}),
    ActionKind.GMAIL_DRAFT_SEND: frozenset(),
    ActionKind.CALENDAR_EVENT_CREATE: frozenset({"title", "start", "end", "attendees", "location",
                                                 "description", "meet", "send_updates"}),
    ActionKind.CALENDAR_EVENT_UPDATE: frozenset({"title", "start", "end", "send_updates"}),
    ActionKind.CALENDAR_EVENT_CANCEL: frozenset({"send_updates"}),
    ActionKind.DISCORD_MESSAGE_SEND: frozenset({"content"}),
}  # fmt: skip

# The provider (integration id) each kind writes to, and the capability it needs.
PROVIDER: dict[ActionKind, str | None] = {
    ActionKind.TEXT_PREPARE: None,
    ActionKind.LINEAR_ISSUE_CREATE: "linear",
    ActionKind.LINEAR_ISSUE_UPDATE: "linear",
    ActionKind.GMAIL_DRAFT_CREATE: "gmail",
    ActionKind.GMAIL_DRAFT_SEND: "gmail",
    ActionKind.CALENDAR_EVENT_CREATE: "google_calendar",
    ActionKind.DISCORD_MESSAGE_SEND: "discord",
    ActionKind.LINEAR_COMMENT_CREATE: "linear",
    ActionKind.CALENDAR_EVENT_UPDATE: "google_calendar",
    ActionKind.CALENDAR_EVENT_CANCEL: "google_calendar",
}
CAPABILITY: dict[ActionKind, str | None] = {
    ActionKind.TEXT_PREPARE: None,
    ActionKind.LINEAR_ISSUE_CREATE: "issue.create",
    ActionKind.LINEAR_ISSUE_UPDATE: "issue.update",
    ActionKind.GMAIL_DRAFT_CREATE: "draft",
    ActionKind.GMAIL_DRAFT_SEND: "draft",
    ActionKind.CALENDAR_EVENT_CREATE: "event",
    ActionKind.DISCORD_MESSAGE_SEND: "post",
    ActionKind.LINEAR_COMMENT_CREATE: "issue.create",  # its scopes include comments:create
    ActionKind.CALENDAR_EVENT_UPDATE: "event",
    ActionKind.CALENDAR_EVENT_CANCEL: "event",
}


def parse_payload(kind: ActionKind | str, raw: Mapping[str, object]) -> Payload:
    """Validate a payload for its kind; ValidationFailed names the fields, not the values."""
    try:
        k = ActionKind(kind)
    except ValueError as e:
        raise ValidationFailed(f"Unknown action kind {str(kind)[:40]!r}.") from e
    try:
        return PAYLOADS[k].model_validate(dict(raw))  # type: ignore[return-value]
    except ValidationError as e:
        fields = sorted({".".join(str(p) for p in err["loc"]) or "payload" for err in e.errors()})
        raise ValidationFailed(f"Invalid {k.value} fields: {', '.join(fields)}.") from e


def required_missing(payload: Payload) -> list[str]:
    """Fields the payload is valid without but can't be executed without. An action with
    any missing field can't be approved (ADR-0046 §9.4 rule 1)."""
    if isinstance(payload, GmailDraftCreate) and not payload.to:
        return ["to"]
    return []


def risk_of(kind: ActionKind, payload: Payload) -> RiskTier:
    if kind is ActionKind.TEXT_PREPARE:
        return RiskTier.PREPARE
    if kind in (ActionKind.GMAIL_DRAFT_SEND, ActionKind.DISCORD_MESSAGE_SEND):
        return RiskTier.SEND
    if (
        isinstance(payload, CalendarEventCreate)
        and payload.attendees
        and (payload.send_updates != "none")
    ):
        return RiskTier.NOTIFY
    if isinstance(payload, CalendarEventUpdate | CalendarEventCancel) and (
        payload.guests and payload.send_updates != "none"
    ):
        cancel = isinstance(payload, CalendarEventCancel)
        return RiskTier.SEND if cancel else RiskTier.NOTIFY
    return RiskTier.WRITE


def payload_json(payload: BaseModel) -> dict[str, object]:
    return payload.model_dump(mode="json")


def payload_hash(payload: BaseModel) -> bytes:
    """SHA-256 over canonical JSON: approval binds to exactly this content."""
    canonical = json.dumps(payload_json(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).digest()


def apply_changes(kind: ActionKind, payload: Payload, changes: Mapping[str, object]) -> Payload:
    """A user edit: the changed fields over the current payload, re-validated whole."""
    refused = sorted(set(changes) - EDITABLE[kind])
    if refused:
        raise ValidationFailed(f"These can't be edited: {', '.join(refused)[:120]}.")
    merged = {**payload_json(payload), **changes}
    return parse_payload(kind, merged)


# ---------------------------------------------------------------- grounding

_MONTHS = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_DAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_FACT_PATTERNS = (
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})\b", re.I),
    re.compile(rf"\b(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?\b", re.I),
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),
    re.compile(rf"\b(?:{_DAYS})\b", re.I),
    re.compile(r"\b\d{1,2}(?::\d{2})?\s?(?:am|pm)\b", re.I),
    re.compile(r"\b\d{1,2}:\d{2}\b"),
    re.compile(r"[$£€]\s?\d[\d,]*(?:\.\d+)?(?:\s?[kmb])?\b", re.I),
    re.compile(r"\b\d[\d,]*(?:\.\d+)?\s?%"),
    re.compile(r"\b\d+\s+(?:days?|weeks?|months?|hours?)\b", re.I),
    re.compile(r"\b[^@\s<>\"]+@[^@\s<>\"]+\.\w+\b"),
)
_NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}(?:\s[A-Z][a-z]{2,})*\b")
_NOT_NAMES = frozenset(
    {
        "The",
        "This",
        "That",
        "These",
        "Those",
        "Thanks",
        "Thank",
        "Best",
        "Regards",
        "Hi",
        "Hello",
        "Dear",
        "Kind",
        "Cheers",
        "Please",
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
        "Today",
        "Tomorrow",
        "Yesterday",
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
        "Slate",
        "Also",
        "And",
        "But",
        "For",
        "With",
        "From",
        "Let",
        "Looking",
        "Sounds",
        "Great",
        "Sure",
        "Yes",
        "Our",
        "Your",
        "We",
    }
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).casefold()


def grounding_flags(draft: str, grounds: Iterable[str]) -> list[str]:
    """Facts in ``draft`` that appear in none of ``grounds`` (evidence passages, the user's
    words, the chat). Dates, weekdays, times, amounts, percentages, durations, addresses and
    capitalised names after the first word of a sentence. Deterministic and conservative:
    it flags for a person to check, it never edits."""
    haystack = _norm(" \n ".join(grounds))
    found: list[str] = []
    seen: set[str] = set()
    for pattern in _FACT_PATTERNS:
        for m in pattern.finditer(draft):
            _keep(m.group(0), haystack, found, seen)
    for line in draft.splitlines():
        for m in _NAME.finditer(line):
            words = [w for w in m.group(0).split() if w not in _NOT_NAMES]
            if words:
                _keep(" ".join(words), haystack, found, seen)
    return found[:20]


def _keep(fact: str, haystack: str, found: list[str], seen: set[str]) -> None:
    key = _norm(fact).strip()
    if key and key not in seen and key not in haystack:
        seen.add(key)
        found.append(fact.strip())


def unknown_addresses(addresses: Iterable[str], trusted: Iterable[str]) -> list[str]:
    """Recipients not in ``trusted`` (the user's words, the thread's own headers, the user's
    choice). The card shows them flagged and unticked: a target from document text could be
    an injection (ADR-0046 §5)."""
    ok = {a.casefold() for a in trusted}
    return [a for a in addresses if a.casefold() not in ok]


# ---------------------------------------------------------------- records


@dataclass(frozen=True, slots=True)
class Action:
    id: UUID
    plan_id: UUID
    workspace_id: WorkspaceId
    user_id: UserId
    kind: ActionKind
    risk: RiskTier
    status: Status
    stale: bool
    stale_reason: str | None
    ordinal: int
    depends_on: tuple[UUID, ...]
    payload: dict[str, object] | None
    payload_hash: bytes
    version: int
    evidence: list[dict[str, object]]
    assumptions: list[str]
    missing: list[str]
    flags: dict[str, object]
    connection_id: UUID | None
    preconditions: dict[str, object]
    idempotency_key: str
    result: dict[str, object] | None
    error_code: str | None
    error: str | None
    attempts: int
    expires_at: datetime
    approved_hash: bytes | None
    approved_version: int | None
    approved_at: datetime | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def typed_payload(self) -> Payload:
        if self.payload is None:
            raise ValidationFailed("This action's content was cleared after 30 days.")
        return parse_payload(self.kind, self.payload)

    def approvable(self, now: datetime) -> str | None:
        """Why this action can't be approved now, or None."""
        if self.status is not Status.PROPOSED:
            return f"It is {self.status.value}."
        if self.expires_at <= now:
            return "It expired. Prepare it again."
        if self.stale:
            return self.stale_reason or "Something changed since it was prepared."
        if self.missing:
            return "Fill in: " + ", ".join(self.missing) + "."
        return None


@dataclass(frozen=True, slots=True)
class ActionEvent:
    id: int
    action_id: UUID
    event: Event
    from_status: Status | None
    to_status: Status
    detail: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Plan:
    id: UUID
    workspace_id: WorkspaceId
    user_id: UserId
    session_id: UUID | None
    message_id: UUID | None
    title: str
    status: Literal["open", "done", "cancelled"]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ChoiceOption:
    id: str
    label: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Question:
    id: UUID
    plan_id: UUID
    prompt: str
    options: tuple[ChoiceOption, ...]
    allow_custom: bool
    answer: dict[str, object] | None
    answered_at: datetime | None
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """What a provider reports after a write, already verified by a re-read."""

    external_id: str
    url: str | None = None
    summary: str = ""

    def as_json(self) -> dict[str, object]:
        return {"external_id": self.external_id, "url": self.url, "summary": self.summary}


@dataclass(frozen=True, slots=True)
class Preflight:
    """A live re-check before writing. ``stale`` means: don't write, show ``reason``."""

    ok: bool
    reason: str | None = None

    @staticmethod
    def passed() -> Preflight:
        return Preflight(ok=True)

    @staticmethod
    def stale(reason: str) -> Preflight:
        return Preflight(ok=False, reason=reason)
