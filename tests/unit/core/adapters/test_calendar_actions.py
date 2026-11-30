from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest

from core.adapters.google.calendar_actions import (
    CalendarExecutor,
    CalendarFreeBusy,
    event_id_for,
    free_slots,
)
from core.domain.actions import Action, ActionKind, RiskTier, Status, parse_payload, payload_hash
from core.domain.auth import Identity, Role
from core.domain.errors import OutcomeUnknown, ValidationFailed
from core.domain.ids import SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from tests.fakes.actions import FakeActionAccess

LONDON = ZoneInfo("Europe/London")
MON = datetime(2026, 12, 7, 8, 0, tzinfo=LONDON)  # a Monday


def test_calendar_slots_skip_busy_times_weekends_and_nights() -> None:
    busy = [(MON.replace(hour=9), MON.replace(hour=11, minute=15))]
    slots = free_slots(busy, MON, MON + timedelta(days=7), timedelta(minutes=30), LONDON)
    assert [s.isoformat() for s, _ in slots] == [
        "2026-12-07T11:30:00+00:00",  # after the meeting, rounded to the half hour
        "2026-12-08T09:00:00+00:00",  # one per day, spread out
        "2026-12-09T09:00:00+00:00",
    ]


def test_calendar_slots_never_land_on_a_weekend_or_past_the_working_day() -> None:
    fri = MON + timedelta(days=4, hours=9, minutes=30)  # Friday 17:30
    slots = free_slots([], fri, fri + timedelta(days=4), timedelta(hours=1), LONDON, limit=1)
    assert slots[0][0].weekday() == 0  # Monday
    assert slots[0][0].hour == 9


def action(**over: object) -> Action:
    raw = {"title": "CRM follow-up", "start": "2026-12-08T10:00:00+00:00",
           "end": "2026-12-08T10:30:00+00:00", "time_zone": "Europe/London",
           "attendees": ["john@acme.io"], "meet": True, **over}  # fmt: skip
    p = parse_payload(ActionKind.CALENDAR_EVENT_CREATE, raw)
    now = datetime.now(UTC)
    return Action(
        id=uuid4(), plan_id=uuid4(), workspace_id=WorkspaceId(uuid4()), user_id=UserId(uuid4()),
        kind=ActionKind.CALENDAR_EVENT_CREATE, risk=RiskTier.WRITE, status=Status.EXECUTING,
        stale=False, stale_reason=None, ordinal=0, depends_on=(), payload=p.model_dump(mode="json"),
        payload_hash=payload_hash(p), version=1, evidence=[], assumptions=[], missing=[],
        flags={}, connection_id=uuid4(), preconditions={}, idempotency_key="k", result=None,
        error_code=None, error=None, attempts=1, expires_at=now + timedelta(hours=1),
        approved_hash=None, approved_version=None, approved_at=now, executed_at=None,
        created_at=now, updated_at=now,
    )  # fmt: skip


Route = Callable[[httpx.Request], httpx.Response]


def google(route: Route) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return route(r)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), seen


def event(a: Action, **over: Any) -> httpx.Response:
    body = {"id": event_id_for(a), "status": "confirmed", "htmlLink": "https://calendar/x", **over}
    return httpx.Response(200, json=body)


async def test_calendar_creates_the_event_with_our_id_without_notifying_by_default() -> None:
    a = action()

    def route(r: httpx.Request) -> httpx.Response:
        return event(a) if r.method in ("POST", "GET") else httpx.Response(404)

    client, seen = google(route)
    result = await CalendarExecutor(client).execute("t", a)
    created = json.loads(seen[0].content)
    assert created["id"] == a.id.hex
    assert created["attendees"] == [{"email": "john@acme.io"}]
    assert created["conferenceData"]["createRequest"]["requestId"] == str(a.id)
    assert seen[0].url.params["sendUpdates"] == "none"
    assert seen[0].url.params["conferenceDataVersion"] == "1"
    assert result.summary == "Added to your calendar"


async def test_calendar_resend_after_a_lost_reply_finds_the_existing_event() -> None:
    a = action()
    client, seen = google(lambda r: httpx.Response(409) if r.method == "POST" else event(a))
    result = await CalendarExecutor(client).execute("t", a)
    assert result.external_id == a.id.hex
    assert [r.method for r in seen] == ["POST", "GET"]


async def test_calendar_lost_write_is_unknown_and_cancelled_events_are_not_found() -> None:
    a = action()
    client, seen = google(lambda _r: httpx.Response(503))
    with pytest.raises(OutcomeUnknown):
        await CalendarExecutor(client).execute("t", a)
    assert len(seen) == 1
    gone, _ = google(lambda _r: event(a, status="cancelled"))
    assert await CalendarExecutor(gone).find("t", a) is None


async def test_calendar_slot_taken_since_approval_is_stale() -> None:
    busy = {"calendars": {"primary": {"busy": [{"start": "2026-12-08T10:00:00Z",
                                                  "end": "2026-12-08T11:00:00Z"}]}}}  # fmt: skip
    client, _ = google(lambda _r: httpx.Response(200, json=busy))
    assert not (await CalendarExecutor(client).preflight("t", action())).ok
    free, _ = google(lambda _r: httpx.Response(200, json={"calendars": {"primary": {"busy": []}}}))
    assert (await CalendarExecutor(free).preflight("t", action())).ok


def me() -> Identity:
    ws, u = WorkspaceId(uuid4()), UserId(uuid4())
    return Identity(
        user_id=u, workspace_id=ws, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(u, ws),
        csrf_secret="c",
    )  # fmt: skip


async def test_calendar_freebusy_offers_slots_and_says_whose_calendar_it_cant_see() -> None:
    access = FakeActionAccess()
    access.connections = {"google_calendar": UUID(int=1)}
    access.capabilities = {("google_calendar", "read")}
    reply = {"calendars": {
        "primary": {"busy": [{"start": "2026-12-07T09:00:00Z", "end": "2026-12-07T12:00:00Z"}]},
        "john@acme.io": {"errors": [{"reason": "notFound"}]},
    }}  # fmt: skip
    client, seen = google(lambda _r: httpx.Response(200, json=reply))
    args = {"attendees": ["john@acme.io"], "after": "2026-12-07T08:00:00+00:00",
            "before": "2026-12-14T08:00:00+00:00", "duration_minutes": 30,
            "time_zone": "Europe/London"}  # fmt: skip
    out = await CalendarFreeBusy(access, client).run(me(), json.dumps(args))
    result: dict[str, Any] = out.result  # type: ignore[assignment]
    assert result["slots"][0]["start"] == "2026-12-07T12:00:00+00:00"
    assert result["could_not_check"] == ["john@acme.io"]
    assert out.trusted == frozenset()  # the model chose the attendees
    assert json.loads(seen[0].content)["items"][0] == {"id": "primary"}
    with pytest.raises(ValidationFailed):
        await CalendarFreeBusy(access, client).run(
            me(), json.dumps({**args, "time_zone": "Mars/Base"})
        )
