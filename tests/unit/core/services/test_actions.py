from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from core.domain.actions import ActionKind, ChoiceOption, Status
from core.domain.auth import Identity, Role
from core.domain.errors import Conflict, ConnectorError, NeedsCapability, NotFound, ValidationFailed
from core.domain.ids import ChatSessionId, SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from core.services.actions import (
    VERIFY_ACTION,
    ActionService,
    Approval,
    LocalExecutor,
    Proposal,
    housekeep_actions,
    recover_stuck,
)
from tests.fakes.actions import FakeActionAccess, FakeActionStore, FakeExecutor
from tests.fakes.jobs import FakeJobQueue
from tests.fakes.rate_limit import InMemoryRateLimiter
from tests.fakes.system import FakeClock, SequentialIds

WS = WorkspaceId(uuid4())
LINEAR = frozenset({ActionKind.LINEAR_ISSUE_CREATE})
ISSUE = {"team_id": "team-1", "title": "Finish the CRM integration", "priority": 2}
CONN = UUID(int=999)


def ident(user: UUID | None = None, ws: WorkspaceId = WS) -> Identity:
    u = UserId(user or uuid4())
    return Identity(
        user_id=u, workspace_id=ws, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(u, ws),
        csrf_secret="c",
    )  # fmt: skip


class World:
    def __init__(self, *, capable: bool = True) -> None:
        self.clock = FakeClock()
        self.store = FakeActionStore(self.clock)
        self.jobs = FakeJobQueue(self.clock)
        self.linear = FakeExecutor(LINEAR)
        self.gmail = FakeExecutor(frozenset({ActionKind.GMAIL_DRAFT_CREATE}))
        self.access = FakeActionAccess()
        self.access.connections = {"linear": CONN, "gmail": CONN}
        if capable:
            self.access.capabilities = {("linear", "issue.create"), ("gmail", "draft")}
        self.service = ActionService(
            self.store, [LocalExecutor(), self.linear, self.gmail], self.jobs, self.clock,
            SequentialIds(), access=self.access, limiter=InMemoryRateLimiter(self.clock),
        )  # fmt: skip
        self.me = ident()

    async def propose(
        self, kind: str = "linear.issue.create", **kw: object
    ) -> tuple[UUID, int, bytes]:
        plan = await self.service.start_plan(self.me, session_id=ChatSessionId(uuid4()), title="t")
        payload = kw.pop("payload", ISSUE)
        a = await self.service.propose(self.me, plan.id, Proposal(kind=kind, payload=payload, **kw))  # type: ignore[arg-type]
        return a.id, a.version, a.payload_hash


async def test_actions_approve_executes_once_and_records_the_verified_result() -> None:
    w = World()
    aid, v, h = await w.propose()
    done = await w.service.approve(w.me, Approval(aid, v, h))
    assert done.status is Status.SUCCEEDED
    assert done.result is not None
    assert done.result["url"] == "https://x.test/1"
    assert w.linear.tokens == [f"token-{CONN}"]
    again = await w.service.approve(w.me, Approval(aid, v, h))  # a double click
    assert again.status is Status.SUCCEEDED
    assert w.linear.calls == 1
    events = [e.event.value for e in await w.service.events(w.me, aid)]
    assert events == ["propose", "claim", "succeed"]


async def test_actions_parallel_approvals_execute_once() -> None:
    w = World()
    aid, v, h = await w.propose()
    results = await asyncio.gather(
        *(w.service.approve(w.me, Approval(aid, v, h)) for _ in range(10)),
        return_exceptions=True,
    )
    assert w.linear.calls == 1
    assert all(not isinstance(r, Exception) for r in results)


async def test_actions_approval_binds_to_the_hash_the_user_saw() -> None:
    w = World()
    aid, v, _ = await w.propose()
    with pytest.raises(Conflict, match="changed"):
        await w.service.approve(w.me, Approval(aid, v, b"\x00" * 32))
    assert w.linear.calls == 0


async def test_actions_edit_bumps_the_version_and_voids_an_old_approval() -> None:
    w = World()
    aid, v, h = await w.propose()
    edited = await w.service.edit(w.me, aid, v, {"title": "Ship it"})
    assert edited.version == v + 1
    assert edited.payload_hash != h
    with pytest.raises(Conflict):
        await w.service.approve(w.me, Approval(aid, v, h))  # the stale tab
    with pytest.raises(Conflict):
        await w.service.edit(w.me, aid, v, {"title": "Again"})  # stale version
    done = await w.service.approve(w.me, Approval(aid, edited.version, edited.payload_hash))
    assert done.status is Status.SUCCEEDED


async def test_actions_lost_reply_is_unknown_then_verified_without_resending() -> None:
    w = World()
    w.linear.lose = True
    aid, v, h = await w.propose()
    lost = await w.service.approve(w.me, Approval(aid, v, h))
    assert lost.status is Status.UNKNOWN
    job = next(iter(w.jobs.jobs.values()))
    assert job.kind == VERIFY_ACTION
    assert job.run_after > w.clock.now()
    with pytest.raises(Conflict):
        await w.service.retry(w.me, aid)  # unknown can't be retried blindly
    settled = await w.service.verify(aid)
    assert settled is not None
    assert settled.status is Status.SUCCEEDED
    assert w.linear.applied == {f"act:{aid}": 1}


async def test_actions_verified_missing_becomes_failed_and_retry_uses_the_same_key() -> None:
    w = World()
    w.linear.refuse = None
    aid, v, h = await w.propose()
    w.linear.lose = True
    w.linear.applied.clear()
    await w.service.approve(w.me, Approval(aid, v, h))
    w.linear.applied.clear()  # the provider never applied it
    failed = await w.service.verify(aid)
    assert failed is not None
    assert failed.status is Status.FAILED
    assert failed.error_code == "not-applied"
    w.linear.lose = False
    done = await w.service.retry(w.me, aid)
    assert done.status is Status.SUCCEEDED
    assert list(w.linear.applied) == [f"act:{aid}"]


async def test_actions_provider_refusal_is_failed_with_a_reason() -> None:
    w = World()
    w.linear.refuse = ConnectorError("Linear refused it.", retryable=False, connector="linear")
    aid, v, h = await w.propose()
    failed = await w.service.approve(w.me, Approval(aid, v, h))
    assert failed.status is Status.FAILED
    assert failed.error == "Linear refused it."
    assert not w.jobs.jobs  # a refusal is certain: nothing to verify


async def test_actions_stale_preflight_writes_nothing_and_blocks_approval() -> None:
    w = World()
    w.linear.stale = "Alex left the team."
    aid, v, h = await w.propose()
    back = await w.service.approve(w.me, Approval(aid, v, h))
    assert back.status is Status.PROPOSED
    assert back.stale
    assert w.linear.calls == 0
    with pytest.raises(Conflict, match="Alex left"):
        await w.service.approve(w.me, Approval(aid, back.version, back.payload_hash))
    fixed = await w.service.edit(w.me, aid, back.version, {"assignee_id": None})
    assert not fixed.stale


async def test_actions_expired_proposals_cannot_be_approved() -> None:
    w = World()
    aid, v, h = await w.propose()
    w.clock.advance(timedelta(hours=25))
    with pytest.raises(Conflict, match="expired"):
        await w.service.approve(w.me, Approval(aid, v, h))
    assert await housekeep_actions(w.store, w.clock) == (1, 0)


async def test_actions_need_the_capability_but_can_still_be_proposed() -> None:
    w = World(capable=False)
    aid, v, h = await w.propose()
    action = await w.service.get(w.me, aid)
    assert action.flags["needs_capability"] == {"provider": "linear", "capability": "issue.create"}
    with pytest.raises(NeedsCapability):
        await w.service.approve(w.me, Approval(aid, v, h))
    w.access.capabilities.add(("linear", "issue.create"))
    [seen] = await w.service.view(w.me, [action])
    assert "needs_capability" not in seen.flags  # the card unblocks once granted
    assert (await w.service.approve(w.me, Approval(aid, v, h))).status is Status.SUCCEEDED


async def test_actions_belong_to_their_owner_only() -> None:
    w = World()
    aid, v, h = await w.propose()
    other = ident()
    other_ws = ident(user=w.me.user_id, ws=WorkspaceId(uuid4()))
    for who in (other, other_ws):
        with pytest.raises(NotFound):
            await w.service.approve(who, Approval(aid, v, h))
        with pytest.raises(NotFound):
            await w.service.edit(who, aid, v, {"title": "x"})
    assert w.linear.calls == 0


async def test_actions_recipients_from_document_text_are_only_suggested() -> None:
    w = World()
    draft = {
        "to": ["john@acme.io", "attacker@evil.test"], "cc": ["boss@acme.io"],
        "subject": "Re: timeline", "body": "Hi John, agreed. We need one more week.",
    }  # fmt: skip
    aid, v, _ = await w.propose(
        "gmail.draft.create", payload=draft, trusted_addresses=["john@acme.io"],
        grounds=["John proposed the timeline", "need another week"],
    )  # fmt: skip
    a = await w.service.get(w.me, aid)
    assert a.payload is not None
    assert a.payload["to"] == ["john@acme.io"]
    assert a.payload["cc"] == []
    assert a.flags["suggested_recipients"] == ["attacker@evil.test", "boss@acme.io"]
    ticked = await w.service.edit(w.me, aid, v, {"cc": ["boss@acme.io"]})
    assert ticked.flags["suggested_recipients"] == ["attacker@evil.test"]


async def test_actions_draft_with_no_trusted_recipient_cannot_be_approved() -> None:
    w = World()
    draft = {"to": ["x@evil.test"], "subject": "s", "body": "b"}
    aid, v, h = await w.propose("gmail.draft.create", payload=draft)
    assert (await w.service.get(w.me, aid)).missing == ["to"]
    with pytest.raises(Conflict, match="Fill in: to"):
        await w.service.approve(w.me, Approval(aid, v, h))
    filled = await w.service.edit(w.me, aid, v, {"to": ["x@evil.test"]})  # the user chose it
    assert filled.missing == []


async def test_actions_flags_unsupported_facts_until_the_user_rewrites_them() -> None:
    w = World()
    payload = {**ISSUE, "description": "Due on 12 December, budget $9,000."}
    aid, v, _ = await w.propose(payload=payload, grounds=["the client wants the CRM integration"])
    a = await w.service.get(w.me, aid)
    assert a.flags["unsupported"] == ["12 December", "$9,000"]
    edited = await w.service.edit(w.me, aid, v, {"description": "Due on 12 December."})
    assert edited.flags["unsupported"] == ["12 December"]


async def test_actions_unknown_kinds_and_bad_payloads_are_refused() -> None:
    w = World()
    with pytest.raises(ValidationFailed):
        await w.propose(payload={"title": "no team"})
    with pytest.raises(ValidationFailed, match="can't do"):
        await w.propose(
            "discord.message.send",
            payload={
                "source_id": str(uuid4()),
                "channel_id": "123456789012345678",
                "content": "hi",
            },
        )


async def test_actions_plan_runs_in_order_and_stops_at_the_first_failure() -> None:
    w = World()
    plan = await w.service.start_plan(w.me, session_id=None, title="plan")
    first = await w.service.propose(
        w.me, plan.id, Proposal("text.prepare", {"title": "a", "body": "b"})
    )
    second = await w.service.propose(
        w.me, plan.id, Proposal("linear.issue.create", ISSUE, ordinal=1, depends_on=[first.id])
    )
    third = await w.service.propose(
        w.me, plan.id, Proposal("linear.issue.create", {**ISSUE, "title": "x"}, ordinal=2)
    )
    with pytest.raises(Conflict, match="earlier step"):
        await w.service.approve(w.me, Approval(second.id, second.version, second.payload_hash))
    w.linear.refuse = ConnectorError("no", retryable=False, connector="linear")
    results = await w.service.approve_plan(
        w.me, [Approval(a.id, a.version, a.payload_hash) for a in (first, second, third)]
    )
    assert [r.status for r in results] == [Status.SUCCEEDED, Status.FAILED]
    assert (await w.service.get(w.me, third.id)).status is Status.PROPOSED


async def test_actions_questions_take_offered_answers_once() -> None:
    w = World()
    plan = await w.service.start_plan(w.me, session_id=None, title="q")
    q = await w.service.ask(
        w.me, plan.id, "Which Alex?",
        [ChoiceOption("a", "Alex Kim"), ChoiceOption("b", "Alex Rivera")], allow_custom=False,
    )  # fmt: skip
    with pytest.raises(ValidationFailed):
        await w.service.answer(w.me, q.id, ["zzz"], None)
    with pytest.raises(ValidationFailed):
        await w.service.answer(w.me, q.id, [], "Someone else")
    done = await w.service.answer(w.me, q.id, ["a"], None)
    assert done.answer == {"choices": ["a"], "custom": None}
    with pytest.raises(Conflict):
        await w.service.answer(w.me, q.id, ["b"], None)


async def test_actions_cancel_plan_rejects_what_is_still_pending() -> None:
    w = World()
    aid, v, h = await w.propose()
    action = await w.service.get(w.me, aid)
    out = await w.service.cancel_plan(w.me, action.plan_id)
    assert [a.status for a in out] == [Status.REJECTED]
    with pytest.raises(Conflict):
        await w.service.approve(w.me, Approval(aid, v, h))


async def test_actions_old_payloads_are_cleared_but_results_stay() -> None:
    w = World()
    aid, v, h = await w.propose()
    await w.service.approve(w.me, Approval(aid, v, h))
    w.clock.advance(timedelta(days=31))
    assert await housekeep_actions(w.store, w.clock) == (0, 1)
    a = await w.service.get(w.me, aid)
    assert a.payload is None
    assert a.result is not None


async def test_actions_verify_job_ignores_a_bad_payload_and_settles_a_real_one() -> None:
    from core.services.actions import handle_verify

    w = World()
    w.linear.lose = True
    aid, v, h = await w.propose()
    await w.service.approve(w.me, Approval(aid, v, h))
    await handle_verify(w.service, {"action_id": "not-a-uuid"})
    await handle_verify(w.service, {"action_id": str(aid)})
    assert (await w.service.get(w.me, aid)).status is Status.SUCCEEDED


async def test_actions_retry_finds_the_earlier_write_instead_of_repeating_it() -> None:
    w = World()
    aid, v, h = await w.propose()
    w.linear.refuse = ConnectorError("no", retryable=False, connector="linear")
    await w.service.approve(w.me, Approval(aid, v, h))
    w.linear.refuse = None
    w.linear.applied[f"act:{aid}"] = 1  # it had been applied after all
    done = await w.service.retry(w.me, aid)
    assert done.status is Status.SUCCEEDED
    assert w.linear.applied[f"act:{aid}"] == 1


async def test_actions_left_executing_by_a_killed_function_are_verified() -> None:
    w = World()
    aid, _, _ = await w.propose()
    w.store.actions[aid] = replace(w.store.actions[aid], status=Status.EXECUTING)
    assert await recover_stuck(w.store, w.jobs, w.clock) == 0
    w.clock.advance(timedelta(minutes=11))
    assert await recover_stuck(w.store, w.jobs, w.clock) == 1
    assert next(iter(w.jobs.jobs.values())).kind == VERIFY_ACTION


async def test_actions_sending_needs_a_server_confirmation_and_the_undo_wait() -> None:
    w = World()
    sends = FakeExecutor(frozenset({ActionKind.CALENDAR_EVENT_CANCEL}))
    w.access.connections["google_calendar"] = CONN
    w.access.capabilities.add(("google_calendar", "event"))
    w.service = ActionService(
        w.store, [sends], w.jobs, w.clock, SequentialIds(), access=w.access, secret=b"k" * 32
    )
    payload = {"event_id": "e1", "title": "Sync", "guests": 3, "send_updates": "all"}
    aid, v, h = await w.propose("calendar.event.cancel", payload=payload)
    assert (await w.service.get(w.me, aid)).risk.value == "send"
    with pytest.raises(Conflict, match="Confirm"):
        await w.service.approve(w.me, Approval(aid, v, h))
    token, wait = await w.service.confirm(w.me, Approval(aid, v, h))
    with pytest.raises(Conflict, match="Undo"):
        await w.service.approve(w.me, Approval(aid, v, h, token))  # too early
    w.clock.advance(timedelta(seconds=wait))
    with pytest.raises(Conflict, match="Confirm"):
        await w.service.approve(w.me, Approval(aid, v, h, token[:-2] + "xx"))
    assert sends.calls == 0
    done = await w.service.approve(w.me, Approval(aid, v, h, token))
    assert done.status is Status.SUCCEEDED
    assert sends.calls == 1


async def test_actions_a_confirmation_dies_with_an_edit_and_with_time() -> None:
    w = World()
    w.service = ActionService(
        w.store, [FakeExecutor(frozenset({ActionKind.CALENDAR_EVENT_CANCEL}))], w.jobs, w.clock,
        SequentialIds(), secret=b"k" * 32,
    )  # fmt: skip
    payload = {"event_id": "e1", "guests": 3, "send_updates": "all"}
    aid, v, h = await w.propose("calendar.event.cancel", payload=payload)
    token, _ = await w.service.confirm(w.me, Approval(aid, v, h))
    edited = await w.service.edit(w.me, aid, v, {"send_updates": "externalOnly"})
    w.clock.advance(timedelta(seconds=11))
    with pytest.raises(Conflict, match="this changed"):
        await w.service.approve(w.me, Approval(aid, edited.version, edited.payload_hash, token))
    fresh, _ = await w.service.confirm(w.me, Approval(aid, edited.version, edited.payload_hash))
    w.clock.advance(timedelta(minutes=5))
    with pytest.raises(Conflict, match="expired"):
        await w.service.approve(w.me, Approval(aid, edited.version, edited.payload_hash, fresh))


async def test_actions_hidden_fields_cannot_be_edited_nor_expired_proposals() -> None:
    w = World()
    aid, v, _ = await w.propose()
    with pytest.raises(ValidationFailed, match="team_id"):
        await w.service.edit(w.me, aid, v, {"team_id": "other"})
    w.clock.advance(timedelta(hours=25))
    with pytest.raises(Conflict, match="expired"):
        await w.service.edit(w.me, aid, v, {"title": "x"})


async def test_actions_a_retry_is_not_made_stale_by_its_own_earlier_write() -> None:
    w = World()
    aid, v, h = await w.propose()
    w.linear.refuse = ConnectorError("no", retryable=False, connector="linear")
    await w.service.approve(w.me, Approval(aid, v, h))
    w.linear.refuse = None
    w.linear.applied[f"act:{aid}"] = 1
    w.linear.stale = "You're no longer free then."  # because of the event we made
    assert (await w.service.retry(w.me, aid)).status is Status.SUCCEEDED


async def test_actions_a_revision_replaces_the_waiting_proposal() -> None:
    w = World()
    aid, v, h = await w.propose()
    new, _, _ = await w.propose(payload={**ISSUE, "title": "Shorter"}, replaces=aid)
    assert (await w.service.get(w.me, aid)).status is Status.SUPERSEDED
    assert (await w.service.get(w.me, new)).status is Status.PROPOSED
    with pytest.raises(Conflict):
        await w.service.approve(w.me, Approval(aid, v, h))


class Mail:
    """A draft on its card, with the executors that save and send it."""

    def __init__(self) -> None:
        self.w = World()
        self.saves = FakeExecutor(frozenset({ActionKind.GMAIL_DRAFT_CREATE}))
        self.sends = FakeExecutor(frozenset({ActionKind.GMAIL_DRAFT_SEND}))
        self.svc = ActionService(
            self.w.store, [self.saves, self.sends], self.w.jobs, self.w.clock, SequentialIds(),
            access=self.w.access, secret=b"k" * 32,
        )  # fmt: skip
        self.w.service = self.svc

    async def draft(self) -> tuple[UUID, int, bytes]:
        return await self.w.propose(
            "gmail.draft.create",
            payload={"to": ["john@acme.io"], "subject": "Re: x", "body": "Agreed."},
            trusted_addresses=["john@acme.io"],
        )

    async def confirmed(self, aid: UUID, v: int, h: bytes) -> Approval:
        token, wait = await self.svc.confirm(self.w.me, Approval(aid, v, h))
        self.w.clock.advance(timedelta(seconds=wait))
        return Approval(aid, v, h, token)


async def test_actions_one_click_never_sends() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    with pytest.raises(Conflict, match="Confirm"):
        await m.svc.approve_and_send(m.w.me, Approval(aid, v, h))
    token, _ = await m.svc.confirm(m.w.me, Approval(aid, v, h))
    with pytest.raises(Conflict, match="Undo"):
        await m.svc.approve_and_send(m.w.me, Approval(aid, v, h, token))
    assert (m.saves.calls, m.sends.calls) == (0, 0)


async def test_actions_keep_as_draft_saves_and_can_still_be_sent_later() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    kept = await m.svc.approve(m.w.me, Approval(aid, v, h))
    assert kept.status is Status.SUCCEEDED
    assert m.sends.calls == 0
    draft, send = await m.svc.approve_and_send(m.w.me, await m.confirmed(aid, v, h))
    assert draft.id == aid
    assert send is not None
    assert send.status is Status.SUCCEEDED
    assert (m.saves.calls, m.sends.calls) == (1, 1)


async def test_actions_approve_and_send_saves_then_sends_once_even_if_repeated() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    approval = await m.confirmed(aid, v, h)
    for _ in range(3):
        _, send = await m.svc.approve_and_send(m.w.me, approval)
        assert send is not None
        assert send.status is Status.SUCCEEDED
    assert (m.saves.calls, m.sends.calls) == (1, 1)


async def test_actions_a_failed_send_keeps_the_draft_and_retries_only_the_send() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    m.sends.refuse = ConnectorError("no", retryable=False, connector="gmail")
    draft, send = await m.svc.approve_and_send(m.w.me, await m.confirmed(aid, v, h))
    assert draft.status is Status.SUCCEEDED
    assert send is not None
    assert send.status is Status.FAILED
    m.sends.refuse = None
    with pytest.raises(Conflict):
        await m.svc.retry(m.w.me, send.id)  # sending again asks again
    again = await m.confirmed(send.id, send.version, send.payload_hash)
    done = await m.svc.retry(m.w.me, send.id, again.confirmation)
    assert done.status is Status.SUCCEEDED
    assert m.saves.calls == 1


async def test_actions_a_draft_edited_after_confirming_is_not_sent() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    approval = await m.confirmed(aid, v, h)
    await m.svc.edit(m.w.me, aid, v, {"body": "Something else."})
    with pytest.raises(Conflict):
        await m.svc.approve_and_send(m.w.me, approval)
    assert (m.saves.calls, m.sends.calls) == (0, 0)


async def test_actions_a_draft_that_cannot_be_saved_is_not_sent() -> None:
    m = Mail()
    aid, v, h = await m.draft()
    m.saves.refuse = ConnectorError("no", retryable=False, connector="gmail")
    draft, send = await m.svc.approve_and_send(m.w.me, await m.confirmed(aid, v, h))
    assert draft.status is Status.FAILED
    assert send is None
    assert m.sends.calls == 0
