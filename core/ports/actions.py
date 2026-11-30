"""Agent actions (ADR-0046): storage, provider executors and the connections they use.

``ActionStore.change`` is the only way an action's row changes after it is created. It
is a compare-and-set: the UPDATE carries the expected status (and, for approval, the
expected version and payload hash) in its WHERE clause, and writes the event row in the
same transaction. Zero rows means someone else moved it first (another tab, a double
click), and the caller reports the current state instead of acting twice.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from core.domain.actions import (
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
from core.domain.ids import ChatSessionId, MessageId, UserId, WorkspaceId


@dataclass(frozen=True, slots=True)
class NewAction:
    id: UUID
    plan_id: UUID
    workspace_id: WorkspaceId
    user_id: UserId
    kind: ActionKind
    risk: RiskTier
    payload: dict[str, object]
    payload_hash: bytes
    idempotency_key: str
    expires_at: datetime
    ordinal: int = 0
    depends_on: tuple[UUID, ...] = ()
    evidence: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    assumptions: list[str] = field(default_factory=list[str])
    missing: list[str] = field(default_factory=list[str])
    flags: dict[str, object] = field(default_factory=dict[str, object])
    connection_id: UUID | None = None
    preconditions: dict[str, object] = field(default_factory=dict[str, object])


@dataclass(frozen=True, slots=True)
class Change:
    """One compare-and-set on an action. ``expect`` is the status it must have now;
    ``version`` and ``payload_hash`` (when set) must match too; ``unexpired_at`` requires
    ``expires_at`` after that instant. ``set`` holds the columns to write (whitelisted by
    the adapter)."""

    event: Event
    expect: Status
    to: Status
    actor: UserId | None
    version: int | None = None
    payload_hash: bytes | None = None
    unexpired_at: datetime | None = None
    not_stale: bool = False
    set: dict[str, object] = field(default_factory=dict[str, object])
    detail: dict[str, object] = field(default_factory=dict[str, object])


class ActionStore(Protocol):
    async def create_plan(
        self,
        ws: WorkspaceId,
        user: UserId,
        *,
        session_id: ChatSessionId | None,
        message_id: MessageId | None,
        title: str,
    ) -> Plan: ...

    async def attach_message(
        self, ws: WorkspaceId, user: UserId, plan_id: UUID, message_id: MessageId
    ) -> None:
        """Link a plan to the assistant message that presented it."""
        ...

    async def add(self, action: NewAction) -> Action:
        """Insert a proposal and its ``propose`` event."""
        ...

    async def get(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> Action | None: ...

    async def by_id(self, action_id: UUID) -> Action | None:
        """Worker use only (verify jobs): no owner filter."""
        ...

    async def change(
        self, ws: WorkspaceId, user: UserId, action_id: UUID, c: Change
    ) -> Action | None:
        """Apply ``c`` if the row still matches it; None when it doesn't (or isn't yours)."""
        ...

    async def plan(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> Plan | None: ...

    async def plan_actions(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> list[Action]: ...

    async def pending(self, ws: WorkspaceId, user: UserId, *, limit: int) -> list[Action]:
        """Proposed, failed or unknown actions, newest first."""
        ...

    async def for_session(
        self, ws: WorkspaceId, user: UserId, session_id: ChatSessionId
    ) -> tuple[list[Plan], list[Action], list[Question]]: ...

    async def events(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> list[ActionEvent]: ...

    async def add_question(
        self,
        ws: WorkspaceId,
        user: UserId,
        plan_id: UUID,
        *,
        prompt: str,
        options: Sequence[ChoiceOption],
        allow_custom: bool,
        expires_at: datetime,
    ) -> Question: ...

    async def answer_question(
        self, ws: WorkspaceId, user: UserId, question_id: UUID, answer: dict[str, object],
        now: datetime,
    ) -> Question | None:  # fmt: skip
        """Record the answer once; None if missing, not yours, answered or expired."""
        ...

    async def question(
        self, ws: WorkspaceId, user: UserId, question_id: UUID
    ) -> Question | None: ...

    async def expire_due(self, now: datetime) -> int:
        """Proposals past ``expires_at`` become expired (with events)."""
        ...

    async def mark_stuck(self, before: datetime) -> list[Action]:
        """Actions executing since before ``before`` become unknown (with events)."""
        ...

    async def clear_payloads(self, before: datetime) -> int:
        """Drop payload, evidence and assumptions of actions terminal since ``before``."""
        ...


class ActionExecutor(Protocol):
    """Writes one kind of action to one provider. Every method gets a fresh token."""

    kinds: frozenset[ActionKind]

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        """Re-check live that the targets still exist and nothing changed. Never writes."""
        ...

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        """Write once with the action's idempotency key, then verify by a re-read. Raises
        OutcomeUnknown when the reply is lost, typed errors when the provider refuses."""
        ...

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        """Look the write up by its idempotency key: did it happen?"""
        ...


class ActionAccess(Protocol):
    """The user's connection for a provider, and whether it may do this (ADR-0046 §7)."""

    async def connection_for(
        self, ws: WorkspaceId, user: UserId, provider: str, capability: str
    ) -> UUID:
        """The connection to use. Raises NotFound (no connection), ReconnectRequired, or
        NeedsCapability (connected read-only)."""
        ...

    async def access_token(self, connection_id: UUID) -> str: ...
