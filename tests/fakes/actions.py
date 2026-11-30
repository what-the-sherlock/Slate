"""In-memory ActionStore and executor with the semantics the Postgres adapter must have:
every change is a compare-and-set, scoped to (workspace, user), and writes an event."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from core.domain.actions import (
    TERMINAL,
    Action,
    ActionEvent,
    ActionKind,
    ChoiceOption,
    Event,
    ExecutionResult,
    Plan,
    Preflight,
    Question,
    RiskTier,
    Status,
)
from core.domain.errors import NeedsCapability, NotFound, OutcomeUnknown
from core.domain.ids import ChatSessionId, MessageId, UserId, WorkspaceId
from core.ports.actions import Change, NewAction
from tests.fakes.system import FakeClock, SequentialIds

_COLUMNS = frozenset(
    {
        "payload", "payload_hash", "version", "missing", "flags", "risk", "stale",
        "stale_reason", "error_code", "error", "approved_hash", "approved_version",
        "approved_at", "attempts", "connection_id", "result", "executed_at",
    }
)  # fmt: skip


class FakeActionStore:
    def __init__(self, clock: FakeClock | None = None) -> None:
        self.clock = clock or FakeClock()
        self._ids = SequentialIds()
        self.plans: dict[UUID, Plan] = {}
        self.actions: dict[UUID, Action] = {}
        self.log: list[ActionEvent] = []
        self.questions: dict[UUID, tuple[WorkspaceId, UserId, Question]] = {}
        self.changes = 0

    async def create_plan(
        self, ws: WorkspaceId, user: UserId, *, session_id: ChatSessionId | None,
        message_id: MessageId | None, title: str,
    ) -> Plan:  # fmt: skip
        plan = Plan(
            id=UUID(int=10_000 + len(self.plans)), workspace_id=ws, user_id=user,
            session_id=session_id, message_id=message_id, title=title, status="open",
            created_at=self.clock.now(),
        )  # fmt: skip
        self.plans[plan.id] = plan
        return plan

    async def attach_message(
        self, ws: WorkspaceId, user: UserId, plan_id: UUID, message_id: MessageId
    ) -> None:
        plan = self.plans.get(plan_id)
        if plan and plan.workspace_id == ws and plan.user_id == user:
            self.plans[plan_id] = replace(plan, message_id=message_id)

    async def add(self, action: NewAction) -> Action:
        a = action
        if any(x.idempotency_key == a.idempotency_key for x in self.actions.values()):
            raise AssertionError("duplicate idempotency key")
        now = self.clock.now()
        made = Action(
            id=a.id, plan_id=a.plan_id, workspace_id=a.workspace_id, user_id=a.user_id,
            kind=a.kind, risk=a.risk, status=Status.PROPOSED, stale=False, stale_reason=None,
            ordinal=a.ordinal, depends_on=a.depends_on, payload=dict(a.payload),
            payload_hash=a.payload_hash, version=1, evidence=list(a.evidence),
            assumptions=list(a.assumptions), missing=list(a.missing), flags=dict(a.flags),
            connection_id=a.connection_id, preconditions=dict(a.preconditions),
            idempotency_key=a.idempotency_key, result=None, error_code=None, error=None,
            attempts=0, expires_at=a.expires_at, approved_hash=None, approved_version=None,
            approved_at=None, executed_at=None,
            created_at=now, updated_at=now,
        )  # fmt: skip
        self.actions[a.id] = made
        self._event(made, Event.PROPOSE, None, Status.PROPOSED, {})
        return made

    def _mine(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> Action | None:
        a = self.actions.get(action_id)
        return a if a and a.workspace_id == ws and a.user_id == user else None

    async def get(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> Action | None:
        return self._mine(ws, user, action_id)

    async def by_id(self, action_id: UUID) -> Action | None:
        return self.actions.get(action_id)

    async def change(
        self, ws: WorkspaceId, user: UserId, action_id: UUID, c: Change
    ) -> Action | None:
        a = self._mine(ws, user, action_id)
        if a is None or a.status is not c.expect:
            return None
        if c.version is not None and a.version != c.version:
            return None
        if c.payload_hash is not None and a.payload_hash != c.payload_hash:
            return None
        if c.unexpired_at is not None and a.expires_at <= c.unexpired_at:
            return None
        if c.not_stale and a.stale:
            return None
        unknown = set(c.set) - _COLUMNS
        assert not unknown, unknown
        fields: dict[str, object] = dict(c.set)
        if "risk" in fields:
            fields["risk"] = RiskTier(str(fields["risk"]))
        if "missing" in fields:
            fields["missing"] = list(fields["missing"])  # type: ignore[call-overload]
        moved = replace(a, status=c.to, updated_at=self.clock.now(), **fields)
        self.actions[action_id] = moved
        self.changes += 1
        self._event(moved, c.event, a.status, c.to, c.detail, actor=c.actor)
        return moved

    async def plan(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> Plan | None:
        p = self.plans.get(plan_id)
        return p if p and p.workspace_id == ws and p.user_id == user else None

    async def plan_actions(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> list[Action]:
        return sorted(
            (a for a in self.actions.values()
             if a.plan_id == plan_id and a.workspace_id == ws and a.user_id == user),
            key=lambda a: (a.ordinal, a.created_at),
        )  # fmt: skip

    async def pending(self, ws: WorkspaceId, user: UserId, *, limit: int) -> list[Action]:
        mine = [
            a for a in self.actions.values()
            if a.workspace_id == ws and a.user_id == user
            and a.status in (Status.PROPOSED, Status.FAILED, Status.UNKNOWN)
        ]  # fmt: skip
        return sorted(mine, key=lambda a: a.updated_at, reverse=True)[:limit]

    async def for_session(
        self, ws: WorkspaceId, user: UserId, session_id: ChatSessionId
    ) -> tuple[list[Plan], list[Action], list[Question]]:
        plans = [
            p for p in self.plans.values()
            if p.workspace_id == ws and p.user_id == user and p.session_id == session_id
        ]  # fmt: skip
        ids = {p.id for p in plans}
        actions = [a for a in self.actions.values() if a.plan_id in ids]
        questions = [q for (_, _, q) in self.questions.values() if q.plan_id in ids]
        return plans, actions, questions

    async def events(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> list[ActionEvent]:
        if self._mine(ws, user, action_id) is None:
            return []
        return [e for e in self.log if e.action_id == action_id]

    async def add_question(
        self, ws: WorkspaceId, user: UserId, plan_id: UUID, *, prompt: str,
        options: Sequence[ChoiceOption], allow_custom: bool, expires_at: datetime,
    ) -> Question:  # fmt: skip
        q = Question(
            id=self._ids.new_uuid(), plan_id=plan_id, prompt=prompt, options=tuple(options),
            allow_custom=allow_custom, answer=None, answered_at=None, expires_at=expires_at,
            created_at=self.clock.now(),
        )  # fmt: skip
        self.questions[q.id] = (ws, user, q)
        return q

    async def question(self, ws: WorkspaceId, user: UserId, question_id: UUID) -> Question | None:
        found = self.questions.get(question_id)
        return found[2] if found and found[0] == ws and found[1] == user else None

    async def answer_question(
        self, ws: WorkspaceId, user: UserId, question_id: UUID, answer: dict[str, object],
        now: datetime,
    ) -> Question | None:  # fmt: skip
        q = await self.question(ws, user, question_id)
        if q is None or q.answered_at is not None or q.expires_at <= now:
            return None
        done = replace(q, answer=answer, answered_at=now)
        self.questions[question_id] = (ws, user, done)
        return done

    async def expire_due(self, now: datetime) -> int:
        n = 0
        for a in list(self.actions.values()):
            if a.status is Status.PROPOSED and a.expires_at <= now:
                self.actions[a.id] = replace(a, status=Status.EXPIRED)
                self._event(a, Event.EXPIRE, Status.PROPOSED, Status.EXPIRED, {})
                n += 1
        return n

    async def mark_stuck(self, before: datetime) -> list[Action]:
        out: list[Action] = []
        for a in list(self.actions.values()):
            if a.status is Status.EXECUTING and a.updated_at < before:
                moved = replace(a, status=Status.UNKNOWN)
                self.actions[a.id] = moved
                self._event(moved, Event.LOSE, Status.EXECUTING, Status.UNKNOWN, {})
                out.append(moved)
        return out

    async def clear_payloads(self, before: datetime) -> int:
        n = 0
        for a in list(self.actions.values()):
            if a.status in TERMINAL and a.updated_at < before and a.payload is not None:
                self.actions[a.id] = replace(a, payload=None, evidence=[], assumptions=[])
                n += 1
        return n

    def _event(
        self, a: Action, event: Event, frm: Status | None, to: Status, detail: dict[str, object],
        *, actor: UserId | None = None,
    ) -> None:  # fmt: skip
        del actor
        self.log.append(
            ActionEvent(
                id=len(self.log) + 1, action_id=a.id, event=event, from_status=frm,
                to_status=to, detail=dict(detail), created_at=self.clock.now(),
            )
        )  # fmt: skip


class FakeExecutor:
    """Records writes by idempotency key, like a provider that dedupes them. ``lose`` makes
    the next execute apply the write and then lose the reply."""

    def __init__(self, kinds: frozenset[ActionKind]) -> None:
        self.kinds = kinds
        self.applied: dict[str, int] = {}
        self.calls = 0
        self.lose = False
        self.refuse: Exception | None = None
        self.stale: str | None = None
        self.tokens: list[str | None] = []

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        return Preflight.stale(self.stale) if self.stale else Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        self.calls += 1
        self.tokens.append(token)
        if self.refuse is not None:
            raise self.refuse
        self.applied[action.idempotency_key] = self.applied.get(action.idempotency_key, 0) + 1
        if self.lose:
            raise OutcomeUnknown("lost")
        return ExecutionResult(external_id=f"ext-{action.id}", url="https://x.test/1")

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        if action.idempotency_key in self.applied:
            return ExecutionResult(external_id=f"ext-{action.id}")
        return None


class FakeActionAccess:
    def __init__(self) -> None:
        self.connections: dict[str, UUID] = {}
        self.capabilities: set[tuple[str, str]] = set()

    async def connection_for(
        self, ws: WorkspaceId, user: UserId, provider: str, capability: str
    ) -> UUID:
        cid = self.connections.get(provider)
        if cid is None:
            raise NotFound("not connected")
        if (provider, capability) not in self.capabilities:
            raise NeedsCapability("grant it", connector=provider, capability=capability)
        return cid

    async def access_token(self, connection_id: UUID) -> str:
        return f"token-{connection_id}"
