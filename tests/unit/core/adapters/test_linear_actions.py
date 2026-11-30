from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from core.adapters.linear.actions import LinearExecutor, LinearLookup
from core.adapters.linear.graphql import LinearGraphQL
from core.adapters.oauth.api import ProviderApi
from core.domain.actions import Action, ActionKind, RiskTier, Status, parse_payload, payload_hash
from core.domain.auth import Identity, Role
from core.domain.errors import (
    AppError,
    NeedsCapability,
    OutcomeUnknown,
    ReconnectRequired,
    ValidationFailed,
)
from core.domain.ids import SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from tests.fakes.actions import FakeActionAccess

WS = WorkspaceId(uuid4())
ME = UserId(uuid4())


def action(**over: object) -> Action:
    raw = {"team_id": "team-1", "title": "Finish the CRM integration", "priority": 2,
           "assignee_id": "user-alex", "assignee_name": "Alex Kim", **over}  # fmt: skip
    p = parse_payload(ActionKind.LINEAR_ISSUE_CREATE, raw)
    now = datetime.now(UTC)
    return Action(
        id=uuid4(), plan_id=uuid4(), workspace_id=WS, user_id=ME,
        kind=ActionKind.LINEAR_ISSUE_CREATE, risk=RiskTier.WRITE, status=Status.EXECUTING,
        stale=False, stale_reason=None, ordinal=0, depends_on=(), payload=p.model_dump(mode="json"),
        payload_hash=payload_hash(p), version=1, evidence=[], assumptions=[], missing=[], flags={},
        connection_id=uuid4(), preconditions={}, idempotency_key="k", result=None,
        error_code=None, error=None, attempts=1, expires_at=now + timedelta(hours=1),
        approved_hash=None, approved_version=None, approved_at=now, executed_at=None,
        created_at=now, updated_at=now,
    )  # fmt: skip


Route = Callable[[dict[str, Any]], httpx.Response]


def gql(route: Route) -> tuple[LinearGraphQL, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        return route(body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return LinearGraphQL(
        ProviderApi("Linear", frozenset({"api.linear.app"}), client, sleep=0)
    ), seen


def data(d: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"data": d})


def err(code: str, message: str = "") -> httpx.Response:
    return httpx.Response(
        200, json={"errors": [{"message": message, "extensions": {"code": code}}]}
    )


async def test_linear_creates_the_issue_with_our_id_and_verifies_it() -> None:
    a = action()

    def route(body: dict[str, Any]) -> httpx.Response:
        if "issueCreate" in body["query"]:
            return data({"issueCreate": {"success": True, "issue": {"id": str(a.id)}}})
        return data({"issue": {"id": str(a.id), "identifier": "ENG-150",
                               "url": "https://linear.app/x/issue/ENG-150"}})  # fmt: skip

    client, seen = gql(route)
    result = await LinearExecutor(client).execute("t", a)
    sent = seen[0]["variables"]["input"]
    assert sent["id"] == str(a.id)  # a resend can't create a second issue
    assert sent["assigneeId"] == "user-alex"
    assert result.external_id == "ENG-150"
    assert result.summary == "Created ENG-150"
    assert len(seen) == 2  # created, then re-read


async def test_linear_write_is_never_resent_after_a_5xx() -> None:
    client, seen = gql(lambda _b: httpx.Response(502))
    with pytest.raises(OutcomeUnknown):
        await LinearExecutor(client).execute("t", action())
    assert len(seen) == 1


async def test_linear_finds_an_issue_whose_creation_reply_was_lost() -> None:
    a = action()
    client, _ = gql(
        lambda _b: data({"issue": {"id": str(a.id), "identifier": "ENG-9", "url": None}})
    )
    found = await LinearExecutor(client).find("t", a)
    assert found is not None
    assert found.external_id == "ENG-9"
    missing, _ = gql(lambda _b: err("ENTITY_NOT_FOUND", "Entity not found"))
    assert await LinearExecutor(missing).find("t", a) is None


async def test_linear_refused_scope_asks_for_the_capability() -> None:
    client, _ = gql(lambda _b: err("FORBIDDEN", "Invalid scope: write required"))
    with pytest.raises(NeedsCapability) as caught:
        await LinearExecutor(client).execute("t", action())
    assert caught.value.capability == "issue.create"


async def test_linear_not_found_over_http_400_is_the_only_error_read_as_missing() -> None:
    a = action()
    for status in (200, 400):
        body = {"errors": [{"message": "Entity not found: Issue", "extensions": {"code": "X"}}]}
        client, _ = gql(lambda _b, s=status, b=body: httpx.Response(s, json=b))
        assert await LinearExecutor(client).find("t", a) is None
    for code in ("FORBIDDEN", "RATELIMITED", "SOMETHING_NEW"):
        other = {"errors": [{"message": "no", "extensions": {"code": code}}]}
        client, _ = gql(lambda _b, b=other: httpx.Response(400, json=b))
        with pytest.raises(AppError):  # never "not applied": that would allow a duplicate
            await LinearExecutor(client).find("t", a)


async def test_linear_refused_token_needs_reconnect() -> None:
    client, _ = gql(lambda _b: err("AUTHENTICATION_ERROR"))
    with pytest.raises(ReconnectRequired):
        await LinearExecutor(client).execute("t", action())


async def test_linear_preflight_marks_a_departed_assignee_stale() -> None:
    client, _ = gql(lambda _b: data({"team": {"id": "team-1", "members": {"nodes": [
        {"id": "user-bob", "active": True}, {"id": "user-alex", "active": False}]}}}))  # fmt: skip
    check = await LinearExecutor(client).preflight("t", action())
    assert not check.ok
    assert check.reason is not None
    assert "Alex Kim" in check.reason
    gone, _ = gql(lambda _b: data({"team": None}))
    assert not (await LinearExecutor(gone).preflight("t", action())).ok


def me() -> Identity:
    return Identity(
        user_id=ME, workspace_id=WS, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(ME, WS),
        csrf_secret="c",
    )  # fmt: skip


def access() -> FakeActionAccess:
    a = FakeActionAccess()
    a.connections = {"linear": UUID(int=1)}
    a.capabilities = {("linear", "read")}
    return a


async def test_linear_lookup_vouches_for_returned_ids_names_and_emails() -> None:
    client, seen = gql(lambda _b: data({"users": {"nodes": [
        {"id": "u1", "name": "Alex Kim", "displayName": "alex", "email": "alex@acme.io",
         "active": True},
        {"id": "u2", "name": "Bob", "email": "bob@acme.io", "active": True},
        {"id": "u3", "name": "Alex Old", "email": "old@acme.io", "active": False},
    ]}}))  # fmt: skip
    out = await LinearLookup(access(), client).run(
        me(), json.dumps({"what": "users", "query": "alex", "team_id": None})
    )
    assert out.known_ids == frozenset({"u1"})  # filtered by name, inactive dropped
    assert out.names["u1"] == "Alex Kim"
    assert out.trusted == frozenset({"alex@acme.io"})
    assert "users" in seen[0]["query"]


async def test_linear_issue_search_finds_duplicates_but_vouches_for_no_ids() -> None:
    client, seen = gql(lambda _b: data({"searchIssues": {"nodes": [
        {"id": "i1", "identifier": "ENG-131", "title": "CRM integration timeout",
         "url": "https://linear.app/x/ENG-131", "state": {"name": "In Progress"}}]}}))  # fmt: skip
    out = await LinearLookup(access(), client).run(
        me(), json.dumps({"what": "issues", "query": "CRM integration"})
    )
    assert out.known_ids == frozenset()
    rows = out.result["issues"]  # type: ignore[index]
    assert rows[0]["identifier"] == "ENG-131"
    assert rows[0]["state"] == "In Progress"
    assert seen[0]["variables"] == {"q": "CRM integration"}


async def test_linear_lookup_rejects_bad_arguments() -> None:
    client, _ = gql(lambda _b: data({}))
    with pytest.raises(ValidationFailed):
        await LinearLookup(access(), client).run(me(), json.dumps({"what": "everything"}))
    with pytest.raises(ValidationFailed):
        await LinearLookup(access(), client).run(me(), json.dumps({"what": "issues"}))
