"""Rescheduling and cancelling Google Calendar events for agent actions (ADR-0046).

* ``CalendarEvents`` is the agent's ``calendar_events`` lookup: upcoming events with their
  ids, times, guests and ``etag``. Recurring events are expanded, so an id is always **one
  instance**: a whole series is never moved or cancelled.
* ``CalendarChangeExecutor`` sends the etag (``If-Match``), so a change made elsewhere is
  never overwritten. Guests are told only if the user chose to notify.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.adapters.google.calendar_actions import BASE, HOSTS
from core.adapters.oauth.api import ProviderApi
from core.adapters.oauth.jsonutil import obj, objs, text, when
from core.domain.actions import (
    Action,
    ActionKind,
    CalendarEventCancel,
    CalendarEventUpdate,
    ExecutionResult,
    Preflight,
)
from core.domain.agent import ToolOutcome, ToolSpec
from core.domain.auth import Identity
from core.domain.errors import AppError, OutcomeUnknown, ValidationFailed
from core.ports.actions import ActionAccess

EVENTS = f"{BASE}/calendars/primary/events"
MAX_EVENTS = 20
SPEC = ToolSpec(
    "calendar_events",
    "List the user's own calendar events in a period (ids, times, guests). Call this before "
    "proposing to reschedule or cancel an event.",
    {
        "type": "object",
        "properties": {
            "after": {"type": "string", "description": "ISO date-time with offset"},
            "before": {"type": "string", "description": "ISO date-time with offset"},
            "query": {"type": ["string", "null"], "description": "Words in the event"},
        },
        "required": ["after", "before", "query"],
        "additionalProperties": False,
    },
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: datetime
    before: datetime
    query: str | None = Field(default=None, max_length=100)


class CalendarEvents:
    provider = "google_calendar"

    def __init__(self, access: ActionAccess, client: httpx.AsyncClient | None = None) -> None:
        self._access = access
        self._api = ProviderApi("Google Calendar", HOSTS, client)

    @property
    def spec(self) -> ToolSpec:
        return SPEC

    async def run(self, identity: Identity, arguments: str) -> ToolOutcome:
        try:
            a = _Args.model_validate(obj(json.loads(arguments or "{}")))
        except (ValueError, ValidationError) as e:
            raise ValidationFailed("Invalid arguments for calendar_events.") from e
        if a.after.tzinfo is None or a.before.tzinfo is None:
            raise ValidationFailed("Give times with an offset.")
        if not timedelta(0) < a.before - a.after <= timedelta(days=62):
            raise ValidationFailed("Look at two months at most.")
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, "google_calendar", "read"
        )
        token = await self._access.access_token(cid)
        params: dict[str, Any] = {
            "timeMin": a.after.isoformat(), "timeMax": a.before.isoformat(),
            "singleEvents": "true", "orderBy": "startTime", "maxResults": MAX_EVENTS,
        }  # fmt: skip
        if a.query:
            params["q"] = a.query
        reply = obj(await self._api.get(token, EVENTS, params=params))
        rows: list[dict[str, object]] = []
        records: dict[str, dict[str, object]] = {}
        for e in objs(reply.get("items")):
            event_id, etag = text(e.get("id")), text(e.get("etag"))
            start = text(obj(e.get("start")).get("dateTime"))
            end = text(obj(e.get("end")).get("dateTime"))
            if event_id is None or etag is None or e.get("status") == "cancelled":
                continue
            guests = [x for x in objs(e.get("attendees")) if not x.get("self")]
            title = text(e.get("summary")) or "(no title)"
            rows.append({
                "id": event_id, "title": title, "start": start, "end": end,
                "guests": len(guests), "recurring": bool(e.get("recurringEventId")),
            })  # fmt: skip
            records[event_id] = {
                "etag": etag, "title": title, "guests": len(guests),
                "before": {"title": title, "start": start or "All day", "end": end or ""},
            }  # fmt: skip
        return ToolOutcome(
            {"events": rows}, f"events, {len(rows)} found", known_ids=frozenset(records),
            records=records,
        )  # fmt: skip


class CalendarChangeExecutor:
    kinds = frozenset({ActionKind.CALENDAR_EVENT_UPDATE, ActionKind.CALENDAR_EVENT_CANCEL})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._api = ProviderApi("Google Calendar", HOSTS, client)

    async def _event(self, token: str, event_id: str) -> dict[str, Any] | None:
        found = await self._api.get(token, f"{EVENTS}/{event_id}", allow_404=True)
        return None if found is None else obj(found)

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        assert token is not None  # reason: calendar actions always resolve a connection
        event = await self._event(token, _payload(action).event_id)
        if event is None or event.get("status") == "cancelled":
            return Preflight.stale("That event is no longer on your calendar.")
        if not event.get("etag") or event.get("etag") != action.preconditions.get("etag"):
            return Preflight.stale("The event changed since this was prepared.")
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        assert token is not None
        p = _payload(action)
        headers = {"If-Match": str(action.preconditions.get("etag") or "")}
        params = {"sendUpdates": p.send_updates}
        url = f"{EVENTS}/{p.event_id}"
        if isinstance(p, CalendarEventCancel):
            await self._api.write("DELETE", token, url, params=params, headers=headers)
        else:
            body: dict[str, Any] = {}
            if p.title:
                body["summary"] = p.title
            if p.start and p.end:
                body["start"] = {"dateTime": p.start.isoformat(), "timeZone": p.time_zone}
                body["end"] = {"dateTime": p.end.isoformat(), "timeZone": p.time_zone}
            await self._api.write("PATCH", token, url, json=body, params=params, headers=headers)
        try:
            found = await self.find(token, action)
        except AppError as e:  # already written
            raise OutcomeUnknown("Google Calendar hasn't confirmed the change yet.") from e
        if found is None:
            raise OutcomeUnknown("Google Calendar hasn't confirmed the change yet.")
        return found

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        p = _payload(action)
        event = await self._event(token, p.event_id)
        if isinstance(p, CalendarEventCancel):
            gone = event is None or event.get("status") == "cancelled"
            return ExecutionResult(p.event_id, None, "Event cancelled") if gone else None
        if event is None or event.get("status") == "cancelled":
            return None
        applied = (not p.title or event.get("summary") == p.title) and (
            not (p.start and p.end)
            or (
                when(obj(event.get("start")).get("dateTime")) == p.start
                and when(obj(event.get("end")).get("dateTime")) == p.end
            )
        )
        url = text(event.get("htmlLink"))
        return ExecutionResult(p.event_id, url, "Event updated") if applied else None


def _payload(action: Action) -> CalendarEventUpdate | CalendarEventCancel:
    p = action.typed_payload()
    if not isinstance(p, CalendarEventUpdate | CalendarEventCancel):
        raise ValidationFailed("This isn't a calendar change.")
    return p
