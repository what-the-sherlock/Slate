"""Google Calendar free/busy and event creation for agent actions (ADR-0046).

* ``CalendarFreeBusy`` is the agent's ``calendar_freebusy`` tool (scope
  ``calendar.readonly``, which Slate already has): busy times for the user and named
  attendees, and up to three free slots in working hours, in the user's zone. Other
  people's calendars are visible only where Google shares them; the result says which.
* ``CalendarExecutor`` creates an event **once** (scope ``calendar.events``): Google takes
  the event id from us (the action's id as hex), so a resend answers 409 and is looked
  up instead of duplicated. Invitations go out only if the user chose to notify
  (``sendUpdates``). Before creating, the slot is checked again on the user's calendar.

Only www.googleapis.com is called. Logs carry statuses, never titles or addresses.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.adapters.oauth.api import ProviderApi
from core.adapters.oauth.jsonutil import obj, objs, text
from core.domain.actions import Action, ActionKind, CalendarEventCreate, ExecutionResult, Preflight
from core.domain.agent import ToolOutcome, ToolSpec
from core.domain.auth import Identity
from core.domain.errors import (
    AppError,
    ConnectorError,
    NeedsCapability,
    OutcomeUnknown,
    ValidationFailed,
)
from core.ports.actions import ActionAccess

BASE = "https://www.googleapis.com/calendar/v3"
HOSTS = frozenset({"www.googleapis.com"})
MAX_SLOTS = 3
WORK_START, WORK_END = time(9), time(18)
STEP = timedelta(minutes=30)
Interval = tuple[datetime, datetime]


def _s(raw: object) -> str:
    return text(raw) or ""


def event_id_for(action: Action) -> str:
    """Google event ids are base32hex (0-9, a-v): a UUID's hex digits always fit."""
    return action.id.hex


def free_slots(
    busy: Sequence[Interval], start: datetime, end: datetime, duration: timedelta, zone: ZoneInfo,
    *, limit: int = MAX_SLOTS,
) -> list[Interval]:  # fmt: skip
    """Pure: the first ``limit`` free slots of ``duration`` between ``start`` and ``end``,
    weekdays 09:00-18:00 local, on half-hour steps, at most one per day so the choices are
    spread out."""
    spans = sorted(busy)
    out: list[Interval] = []
    cursor = _round_up(start.astimezone(zone))
    days_used: set[object] = set()
    while cursor + duration <= end and len(out) < limit:
        local = cursor.astimezone(zone)
        day_start = datetime.combine(local.date(), WORK_START, tzinfo=zone)
        day_end = datetime.combine(local.date(), WORK_END, tzinfo=zone)
        if local.weekday() >= 5 or local + duration > day_end or local.date() in days_used:
            cursor = datetime.combine(local.date() + timedelta(days=1), WORK_START, tzinfo=zone)
            continue
        if local < day_start:
            cursor = day_start
            continue
        slot = (cursor, cursor + duration)
        clash = next((b for b in spans if b[0] < slot[1] and b[1] > slot[0]), None)
        if clash is None:
            out.append(slot)
            days_used.add(local.date())
            cursor = datetime.combine(local.date() + timedelta(days=1), WORK_START, tzinfo=zone)
        else:
            cursor = _round_up(clash[1])
    return out


def _round_up(t: datetime) -> datetime:
    extra = (t.minute % 30) * 60 + t.second
    return (
        t
        if extra == 0 and t.microsecond == 0
        else (t.replace(second=0, microsecond=0) + timedelta(minutes=30 - t.minute % 30))
    )


class _FreeBusyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attendees: list[str] = Field(default_factory=list[str], max_length=20)
    after: datetime
    before: datetime
    duration_minutes: int = Field(ge=15, le=480)
    time_zone: str = Field(max_length=64)


SPEC = ToolSpec(
    "calendar_freebusy",
    "Find free times for a meeting: the user's calendar plus attendees' where Google shares "
    "them. Returns up to three free slots (working hours, one per day) and who couldn't be "
    "checked.",
    {
        "type": "object",
        "properties": {
            "attendees": {"type": "array", "items": {"type": "string"}},
            "after": {"type": "string", "description": "ISO date-time with offset"},
            "before": {"type": "string", "description": "ISO date-time with offset"},
            "duration_minutes": {"type": "integer"},
            "time_zone": {"type": "string", "description": "IANA zone, e.g. Europe/London"},
        },
        "required": ["attendees", "after", "before", "duration_minutes", "time_zone"],
        "additionalProperties": False,
    },
)


class CalendarFreeBusy:
    provider = "google_calendar"

    def __init__(self, access: ActionAccess, client: httpx.AsyncClient | None = None) -> None:
        self._access = access
        self._api = ProviderApi("Google Calendar", HOSTS, client)

    @property
    def spec(self) -> ToolSpec:
        return SPEC

    async def run(self, identity: Identity, arguments: str) -> ToolOutcome:
        try:
            raw = obj(json.loads(arguments or "{}"))
            a = _FreeBusyArgs.model_validate(raw)
            zone = ZoneInfo(a.time_zone)
        except (ValueError, ValidationError, ZoneInfoNotFoundError) as e:
            raise ValidationFailed("Invalid arguments for calendar_freebusy.") from e
        if a.before <= a.after or a.before - a.after > timedelta(days=21):
            raise ValidationFailed("Look within the next three weeks.")
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, "google_calendar", "read"
        )
        token = await self._access.access_token(cid)
        people = [p.lower() for p in a.attendees if "@" in p]
        body = {
            "timeMin": a.after.isoformat(), "timeMax": a.before.isoformat(),
            "timeZone": a.time_zone, "items": [{"id": "primary"}, *({"id": p} for p in people)],
        }  # fmt: skip
        reply = obj(await self._api.post(token, f"{BASE}/freeBusy", json=body))
        busy: list[Interval] = []
        unknown: list[str] = []
        for cal_id, cal in obj(reply.get("calendars")).items():
            if objs(obj(cal).get("errors")):
                unknown.append(cal_id)
                continue
            for b in objs(obj(cal).get("busy")):
                busy.append((datetime.fromisoformat(_s(b.get("start"))),
                             datetime.fromisoformat(_s(b.get("end")))))  # fmt: skip
        slots = free_slots(busy, a.after, a.before, timedelta(minutes=a.duration_minutes), zone)
        result = {
            "slots": [{"start": s.isoformat(), "end": e.isoformat()} for s, e in slots],
            "could_not_check": unknown,
            "time_zone": a.time_zone,
        }
        # Vouches for no address: the model chose the attendees.
        return ToolOutcome(result, f"free slots: {len(slots)}")


class CalendarExecutor:
    kinds = frozenset({ActionKind.CALENDAR_EVENT_CREATE})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._api = ProviderApi("Google Calendar", HOSTS, client)

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        p = _payload(action)
        assert token is not None  # reason: calendar actions always resolve a connection
        body = {"timeMin": p.start.isoformat(), "timeMax": p.end.isoformat(),
                "items": [{"id": "primary"}]}  # fmt: skip
        reply = obj(await self._api.post(token, f"{BASE}/freeBusy", json=body))
        busy = objs(obj(obj(reply.get("calendars")).get("primary")).get("busy"))
        if busy:
            return Preflight.stale("You're no longer free then. Pick another time.")
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        p = _payload(action)
        assert token is not None
        event: dict[str, Any] = {
            "id": event_id_for(action),  # ours: a resend can't make a second event
            "summary": p.title,
            "description": p.description,
            "start": {"dateTime": p.start.isoformat(), "timeZone": p.time_zone},
            "end": {"dateTime": p.end.isoformat(), "timeZone": p.time_zone},
            "attendees": [{"email": a} for a in p.attendees],
        }
        if p.location:
            event["location"] = p.location
        if p.meet:
            meet = {"requestId": str(action.id), "conferenceSolutionKey": {"type": "hangoutsMeet"}}
            event["conferenceData"] = {"createRequest": meet}
        params = {"sendUpdates": p.send_updates, "conferenceDataVersion": 1 if p.meet else 0}
        try:
            made = await self._api.post(
                token, f"{BASE}/calendars/primary/events", json=event, params=params,
                idempotent=False, conflict_ok=True,
            )  # fmt: skip
        except ConnectorError as e:
            if "insufficient" in e.detail.lower() or "refused access" in e.detail.lower():
                raise NeedsCapability(
                    "Google Calendar hasn't allowed Slate to create events yet.",
                    connector="google_calendar",
                    capability="event",
                ) from e
            raise
        del made  # a 409 (already created) and a 200 are both checked by reading it back
        try:
            found = await self.find(token, action)
        except AppError as e:  # already written: never report it as a refusal
            raise OutcomeUnknown("Google Calendar hasn't confirmed the event yet.") from e
        if found is None:
            raise OutcomeUnknown("Google Calendar hasn't confirmed the event yet.")
        return found

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        ev = await self._api.get(
            token, f"{BASE}/calendars/primary/events/{event_id_for(action)}", allow_404=True
        )
        if ev is None or _s(obj(ev).get("status")) == "cancelled":
            return None
        e = obj(ev)
        return ExecutionResult(
            external_id=_s(e.get("id")), url=_s(e.get("htmlLink")) or None,
            summary="Added to your calendar",
        )  # fmt: skip


def _payload(action: Action) -> CalendarEventCreate:
    p = action.typed_payload()
    if not isinstance(p, CalendarEventCreate):
        raise ValidationFailed("This isn't a calendar event.")
    return p
