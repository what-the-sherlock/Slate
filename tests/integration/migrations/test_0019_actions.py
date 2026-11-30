"""Migration 0019 (ADR-0046) and the Postgres action store, on a real Neon test branch.

Needs ``alembic upgrade head`` (0019) on that branch. The store tests commit through the
unit of work and delete their workspace (everything cascades) at the end.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from core.adapters.postgres.actions import PostgresActionStore
from core.adapters.postgres.uow import UnitOfWork
from core.domain.actions import ActionKind, Event, RiskTier, Status
from core.domain.ids import UserId, WorkspaceId
from core.ports.actions import Change, NewAction

pytestmark = pytest.mark.integration


@pytest.fixture
async def member(direct_engine: AsyncEngine) -> AsyncIterator[tuple[WorkspaceId, UserId]]:
    async with direct_engine.begin() as c:
        ws = (
            await c.execute(
                text("INSERT INTO workspaces (name, slug) VALUES ('a', 'a-' || gen_random_uuid())"
                     " RETURNING id")
            )
        ).scalar_one()  # fmt: skip
        user = (
            await c.execute(
                text("INSERT INTO users (email, email_canonical, name, password_hash) SELECT e, e,"
                     " 'A', 'h' FROM (SELECT 'a-' || gen_random_uuid() || '@t.dev' AS e) x"
                     " RETURNING id")
            )
        ).scalar_one()  # fmt: skip
        await c.execute(
            text("INSERT INTO memberships (workspace_id, user_id, role) VALUES (:w, :u, 'owner')"),
            {"w": ws, "u": user},
        )
    yield WorkspaceId(ws), UserId(user)
    async with direct_engine.begin() as c:
        await c.execute(text("DELETE FROM workspaces WHERE id = :w"), {"w": ws})
        await c.execute(text("DELETE FROM users WHERE id = :u"), {"u": user})


def _new(ws: WorkspaceId, user: UserId, plan: UUID) -> NewAction:
    aid = uuid4()
    return NewAction(
        id=aid, plan_id=plan, workspace_id=ws, user_id=user,
        kind=ActionKind.LINEAR_ISSUE_CREATE, risk=RiskTier.WRITE,
        payload={"team_id": "t", "title": "x"}, payload_hash=b"h" * 32,
        idempotency_key=f"act:{aid}", expires_at=datetime.now(UTC) + timedelta(hours=1),
        missing=["due_date"], flags={"unsupported": ["Friday"]},
    )  # fmt: skip


async def test_actions_claim_is_a_compare_and_set_under_concurrency(
    uow: UnitOfWork, member: tuple[WorkspaceId, UserId]
) -> None:
    ws, user = member
    store = PostgresActionStore(uow)
    plan = await store.create_plan(ws, user, session_id=None, message_id=None, title="p")
    action = await store.add(_new(ws, user, plan.id))
    assert action.missing == ["due_date"]
    assert action.flags == {"unsupported": ["Friday"]}

    claim = Change(
        event=Event.CLAIM, expect=Status.PROPOSED, to=Status.EXECUTING, actor=user,
        version=1, payload_hash=b"h" * 32, unexpired_at=datetime.now(UTC), not_stale=True,
        set={"approved_hash": b"h" * 32, "approved_version": 1, "attempts": 1},
    )  # fmt: skip
    results = await asyncio.gather(*(store.change(ws, user, action.id, claim) for _ in range(8)))
    assert sum(r is not None for r in results) == 1
    events = [e.event for e in await store.events(ws, user, action.id)]
    assert events == [Event.PROPOSE, Event.CLAIM]


async def test_actions_are_invisible_to_other_users(
    uow: UnitOfWork, member: tuple[WorkspaceId, UserId]
) -> None:
    ws, user = member
    store = PostgresActionStore(uow)
    plan = await store.create_plan(ws, user, session_id=None, message_id=None, title="p")
    action = await store.add(_new(ws, user, plan.id))
    stranger = UserId(uuid4())
    assert await store.get(ws, stranger, action.id) is None
    assert await store.get(WorkspaceId(uuid4()), user, action.id) is None
    edit = Change(event=Event.EDIT, expect=Status.PROPOSED, to=Status.PROPOSED, actor=stranger)
    assert await store.change(ws, stranger, action.id, edit) is None


async def test_actions_cannot_be_executing_without_an_approval_hash(
    direct_engine: AsyncEngine, uow: UnitOfWork, member: tuple[WorkspaceId, UserId]
) -> None:
    ws, user = member
    store = PostgresActionStore(uow)
    plan = await store.create_plan(ws, user, session_id=None, message_id=None, title="p")
    action = await store.add(_new(ws, user, plan.id))
    async with direct_engine.connect() as c:
        with pytest.raises(DBAPIError):
            await c.execute(
                text("UPDATE actions SET status = 'executing' WHERE id = :id"), {"id": action.id}
            )


async def test_actions_expire_and_clear_payloads(
    uow: UnitOfWork, member: tuple[WorkspaceId, UserId]
) -> None:
    ws, user = member
    store = PostgresActionStore(uow)
    plan = await store.create_plan(ws, user, session_id=None, message_id=None, title="p")
    action = await store.add(_new(ws, user, plan.id))
    assert await store.expire_due(datetime.now(UTC) + timedelta(hours=2)) >= 1
    expired = await store.get(ws, user, action.id)
    assert expired is not None
    assert expired.status is Status.EXPIRED
    assert await store.clear_payloads(datetime.now(UTC) + timedelta(days=1)) >= 1
    cleared = await store.get(ws, user, action.id)
    assert cleared is not None
    assert cleared.payload is None
