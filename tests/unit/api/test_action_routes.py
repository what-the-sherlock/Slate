"""HTTP tests for agent actions (ADR-0046): isolation, CSRF, verification, hash binding."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.domain.auth import Identity, Role
from core.domain.ids import SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from core.services.actions import ActionService, Proposal
from tests.fakes.actions import FakeExecutor
from tests.fakes.auth import FakeMailer
from tests.unit.api.accounts import sign_up

ISSUE = {"team_id": "t", "title": "Fix login"}


def identity(client: TestClient) -> Identity:
    raw = client.get("/api/v1/me").json()
    ws, user = WorkspaceId(UUID(raw["workspace_id"])), UserId(UUID(raw["user"]["id"]))
    return Identity(
        user_id=user, workspace_id=ws, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(user, ws),
        csrf_secret="c",
    )  # fmt: skip


async def propose(client: TestClient, actions: ActionService) -> dict[str, Any]:
    who = identity(client)
    plan = await actions.start_plan(who, session_id=None, title="t")
    a = await actions.propose(who, plan.id, Proposal("linear.issue.create", ISSUE))
    return client.get(f"/api/v1/actions/{a.id}").json()["action"]


def body(a: dict[str, Any]) -> dict[str, Any]:
    return {"version": a["version"], "payload_hash": a["payload_hash"]}


async def test_actions_approve_over_http_runs_once_and_replays_safely(
    client: TestClient, mailer: FakeMailer, agent_actions: ActionService,
    linear_writes: FakeExecutor,
) -> None:  # fmt: skip
    headers = sign_up(client, mailer)
    a = await propose(client, agent_actions)
    assert [x["id"] for x in client.get("/api/v1/actions").json()] == [a["id"]]
    for _ in range(3):
        r = client.post(f"/api/v1/actions/{a['id']}/approve", json=body(a), headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "succeeded"
    assert linear_writes.calls == 1
    events = client.get(f"/api/v1/actions/{a['id']}").json()["events"]
    assert [e["event"] for e in events] == ["propose", "claim", "succeed"]


async def test_actions_need_csrf(
    client: TestClient, mailer: FakeMailer, agent_actions: ActionService,
    linear_writes: FakeExecutor,
) -> None:  # fmt: skip
    sign_up(client, mailer)
    a = await propose(client, agent_actions)
    for path in ("approve", "reject", "retry", "send", "confirm", "approve-and-send"):
        r = client.post(f"/api/v1/actions/{a['id']}/{path}", json=body(a))
        assert r.status_code == 403, path
    assert client.patch(f"/api/v1/actions/{a['id']}", json={}).status_code == 403
    assert linear_writes.calls == 0


async def test_actions_need_a_verified_email(
    client: TestClient, mailer: FakeMailer, agent_actions: ActionService,
    linear_writes: FakeExecutor,
) -> None:  # fmt: skip
    headers = sign_up(client, mailer, verify=False)
    a = await propose(client, agent_actions)
    r = client.post(f"/api/v1/actions/{a['id']}/approve", json=body(a), headers=headers)
    assert r.status_code == 403
    assert linear_writes.calls == 0


async def test_actions_of_another_account_do_not_exist(
    app: FastAPI, client: TestClient, mailer: FakeMailer, agent_actions: ActionService,
    linear_writes: FakeExecutor,
) -> None:  # fmt: skip
    sign_up(client, mailer)
    a = await propose(client, agent_actions)
    with TestClient(app) as other:
        headers = sign_up(other, mailer, email="eve@acme.dev", name="Eve")
        assert other.get("/api/v1/actions").json() == []
        assert other.get(f"/api/v1/actions/{a['id']}").status_code == 404
        for path in ("approve", "reject", "retry", "send", "confirm", "approve-and-send"):
            r = other.post(f"/api/v1/actions/{a['id']}/{path}", json=body(a), headers=headers)
            assert r.status_code == 404, path
        r = other.post(f"/api/v1/plans/{a['plan_id']}/cancel", headers=headers)
        assert r.status_code == 404
        steps = {"steps": [{"action_id": a["id"], **body(a)}]}
        r = other.post(f"/api/v1/plans/{a['plan_id']}/approve", json=steps, headers=headers)
        assert r.json() == []
    assert linear_writes.calls == 0


async def test_actions_edits_are_versioned_and_hidden_fields_refused(
    client: TestClient, mailer: FakeMailer, agent_actions: ActionService,
) -> None:  # fmt: skip
    headers = sign_up(client, mailer)
    a = await propose(client, agent_actions)
    url = f"/api/v1/actions/{a['id']}"
    ok = client.patch(url, json={"version": 1, "changes": {"title": "New"}}, headers=headers)
    assert ok.json()["version"] == 2
    stale = client.post(f"{url}/approve", json=body(a), headers=headers)
    assert stale.status_code == 409
    hidden = client.patch(url, json={"version": 2, "changes": {"team_id": "x"}}, headers=headers)
    assert hidden.status_code == 422
    assert client.post(f"{url}/approve", json={"version": 2, "payload_hash": "zz"},
                       headers=headers).status_code == 422  # fmt: skip


@pytest.mark.parametrize("answered", [False, True])
async def test_chat_only_continues_a_question_you_own_and_answered(
    client: TestClient, mailer: FakeMailer, agent_actions: ActionService, answered: bool,
) -> None:  # fmt: skip
    headers = sign_up(client, mailer)
    chat = {"question": "Alex", "answers_question": str(uuid4())}
    assert client.post("/api/v1/chat", json=chat, headers=headers).status_code == 404
    who = identity(client)
    plan = await agent_actions.start_plan(who, session_id=None, title="t")
    q = await agent_actions.ask(who, plan.id, "Which Alex?", [])
    if answered:
        r = client.post(f"/api/v1/questions/{q.id}/answer", json={"custom": "Kim"}, headers=headers)
        assert r.status_code == 200
    chat["answers_question"] = str(q.id)
    r = client.post("/api/v1/chat", json=chat, headers=headers)
    assert r.status_code == (200 if answered else 409)
