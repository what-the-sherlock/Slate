from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from core.adapters.google.calendar_changes import CalendarChangeExecutor, CalendarEvents
from core.adapters.linear.changes import LinearCommentExecutor, LinearIssue, LinearUpdateExecutor
from core.adapters.linear.graphql import LinearGraphQL
from core.adapters.oauth.api import ProviderApi
from core.domain.actions import Action, ActionKind, RiskTier, Status, parse_payload, payload_hash
from core.domain.auth import Identity, Role
from core.domain.errors import Conflict, NeedsCapability, OutcomeUnknown
from core.domain.ids import SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from tests.fakes.actions import FakeActionAccess

WS, ME = WorkspaceId(uuid4()), UserId(uuid4())
Route = Callable[[httpx.Request], httpx.Response]


def action(kind: ActionKind, raw: dict[str, Any], pre: dict[str, object]) -> Action:
    p = parse_payload(kind, raw)
    now = datetime.now(UTC)
    return Action(
        id=uuid4(), plan_id=uuid4(), workspace_id=WS, user_id=ME, kind=kind, risk=RiskTier.WRITE,
        status=Status.EXECUTING, stale=False, stale_reason=None, ordinal=0, depends_on=(),
        payload=p.model_dump(mode="json"), payload_hash=payload_hash(p), version=1, evidence=[],
        assumptions=[], missing=[], flags={}, connection_id=None, preconditions=pre,
        idempotency_key="k", result=None, error_code=None, error=None, attempts=1,
        expires_at=now + timedelta(hours=1), approved_hash=None, approved_version=None,
        approved_at=now, executed_at=None, created_at=now, updated_at=now,
    )  # fmt: skip


def http(route: Route) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return route(r)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), seen


def gql(route: Route) -> tuple[LinearGraphQL, list[httpx.Request]]:
    client, seen = http(route)
    return LinearGraphQL(
        ProviderApi("Linear", frozenset({"api.linear.app"}), client, sleep=0)
    ), seen


ISSUE = {
    "id": "i1", "identifier": "ENG-12", "title": "Login", "url": "https://linear.app/x",
    "updatedAt": "T1", "priority": 2, "priorityLabel": "High", "dueDate": None,
    "state": {"id": "s1", "name": "Todo"}, "assignee": None,
    "team": {"id": "t", "states": {"nodes": [{"id": "s1", "name": "Todo"},
                                               {"id": "s2", "name": "Done"}]}},
}  # fmt: skip


def data(d: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"data": d})


def me() -> Identity:
    return Identity(
        user_id=ME, workspace_id=WS, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(ME, WS),
        csrf_secret="c",
    )  # fmt: skip


async def test_linear_issue_lookup_records_what_a_change_needs() -> None:
    access = FakeActionAccess()
    access.connections = {"linear": UUID(int=1)}
    access.capabilities = {("linear", "read")}
    client, _ = gql(lambda _r: data({"issue": ISSUE}))
    out = await LinearIssue(access, client).run(me(), json.dumps({"identifier": "ENG-12"}))
    assert {"i1", "s1", "s2"} <= out.known_ids
    assert out.records["i1"]["updated_at"] == "T1"


async def test_linear_update_is_stale_after_a_change_and_verified_after_the_write() -> None:
    a = action(ActionKind.LINEAR_ISSUE_UPDATE, {"issue_id": "i1", "state_id": "s2"},
               {"updated_at": "T1"})  # fmt: skip
    moved, _ = gql(lambda _r: data({"issue": {**ISSUE, "updatedAt": "T2"}}))
    assert not (await LinearUpdateExecutor(moved).preflight("t", a)).ok
    same, _ = gql(lambda _r: data({"issue": ISSUE}))
    assert (await LinearUpdateExecutor(same).preflight("t", a)).ok

    def route(r: httpx.Request) -> httpx.Response:
        if "issueUpdate" in json.loads(r.content)["query"]:
            return data({"issueUpdate": {"success": True}})
        return data({"issue": {**ISSUE, "state": {"id": "s2", "name": "Done"}}})

    client, seen = gql(route)
    result = await LinearUpdateExecutor(client).execute("t", a)
    assert result.summary == "Updated ENG-12"
    assert json.loads(seen[0].content)["variables"]["input"] == {"stateId": "s2"}
    ignored, _ = gql(lambda r: data({"issueUpdate": {"success": True}, "issue": ISSUE}))
    with pytest.raises(OutcomeUnknown):  # "success" but the value didn't change
        await LinearUpdateExecutor(ignored).execute("t", a)


async def test_linear_comment_uses_our_id_and_asks_for_its_permission() -> None:
    a = action(ActionKind.LINEAR_COMMENT_CREATE, {"issue_id": "i1", "body": "Done."}, {})

    def route(r: httpx.Request) -> httpx.Response:
        if "commentCreate" in json.loads(r.content)["query"]:
            return data({"commentCreate": {"success": True}})
        return data({"comment": {"id": str(a.id), "url": "u", "issue": {"identifier": "ENG-12"}}})

    client, seen = gql(route)
    assert (await LinearCommentExecutor(client).execute("t", a)).summary == "Commented on ENG-12"
    assert json.loads(seen[0].content)["variables"]["input"]["id"] == str(a.id)
    refused, _ = gql(
        lambda _r: httpx.Response(
            400,
            json={"errors": [{"message": "Invalid scope", "extensions": {"code": "FORBIDDEN"}}]},
        )
    )
    with pytest.raises(NeedsCapability):
        await LinearCommentExecutor(refused).execute("t", a)


START, END = "2026-12-08T10:00:00+00:00", "2026-12-08T10:30:00+00:00"


def move() -> Action:
    return action(ActionKind.CALENDAR_EVENT_UPDATE,
                  {"event_id": "e1", "start": START, "end": END}, {"etag": "E1"})  # fmt: skip


async def test_calendar_move_sends_the_etag_once_and_is_read_back() -> None:
    done = {"id": "e1", "status": "confirmed", "start": {"dateTime": START},
            "end": {"dateTime": END}}  # fmt: skip
    client, seen = http(lambda _r: httpx.Response(200, json=done))
    result = await CalendarChangeExecutor(client).execute("t", move())
    assert result.summary == "Event updated"
    assert seen[0].method == "PATCH"
    assert seen[0].headers["if-match"] == "E1"
    assert seen[0].url.params["sendUpdates"] == "none"


async def test_calendar_change_never_overwrites_a_newer_edit() -> None:
    client, _ = http(lambda _r: httpx.Response(412, json={}))
    with pytest.raises(Conflict):
        await CalendarChangeExecutor(client).execute("t", move())
    newer, _ = http(lambda _r: httpx.Response(200, json={"id": "e1", "etag": "E2"}))
    assert not (await CalendarChangeExecutor(newer).preflight("t", move())).ok
    lost, seen = http(lambda _r: httpx.Response(503))
    with pytest.raises(OutcomeUnknown):
        await CalendarChangeExecutor(lost).execute("t", move())
    assert len(seen) == 1


async def test_calendar_cancel_is_confirmed_by_reading_it_back() -> None:
    a = action(ActionKind.CALENDAR_EVENT_CANCEL, {"event_id": "e1"}, {"etag": "E1"})
    cancelled = {"id": "e1", "status": "cancelled"}
    client, _ = http(
        lambda r: (
            httpx.Response(204) if r.method == "DELETE" else httpx.Response(200, json=cancelled)
        )
    )
    assert (await CalendarChangeExecutor(client).execute("t", a)).summary == "Event cancelled"
    still, _ = http(lambda _r: httpx.Response(200, json={"id": "e1", "status": "confirmed"}))
    assert await CalendarChangeExecutor(still).find("t", a) is None


async def test_calendar_events_lookup_records_the_etag_of_each_instance() -> None:
    access = FakeActionAccess()
    access.connections = {"google_calendar": UUID(int=1)}
    access.capabilities = {("google_calendar", "read")}
    item = {"id": "e1_20261208T100000Z", "etag": "E1", "summary": "Sync", "recurringEventId": "e1",
            "start": {"dateTime": START}, "end": {"dateTime": END},
            "attendees": [{"self": True}, {"email": "x@y.z"}]}  # fmt: skip
    client, seen = http(lambda _r: httpx.Response(200, json={"items": [item]}))
    out = await CalendarEvents(access, client).run(
        me(), json.dumps({"after": START, "before": "2026-12-09T10:00:00+00:00", "query": None})
    )
    record = out.records["e1_20261208T100000Z"]
    assert record["etag"] == "E1"
    assert record["guests"] == 1
    assert seen[0].url.params["singleEvents"] == "true"
