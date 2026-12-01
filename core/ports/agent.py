"""The agent's live, read-only provider lookups (ADR-0046)."""

from __future__ import annotations

from typing import Protocol

from core.domain.actions import ThreadHeaders
from core.domain.agent import ToolOutcome, ToolSpec
from core.domain.auth import Identity


class LiveTool(Protocol):
    """A read-only lookup at a provider (``linear_lookup``, ``calendar_freebusy``)."""

    @property
    def spec(self) -> ToolSpec: ...

    @property
    def provider(self) -> str: ...

    async def run(self, identity: Identity, arguments: str) -> ToolOutcome:
        """Raises ValidationFailed for bad arguments; provider errors as domain errors."""
        ...


class ConnectedApps(Protocol):
    """What this user has connected, and what Slate may do there (context for the agent)."""

    async def describe(self, identity: Identity) -> list[dict[str, object]]: ...


class ReplyContext(Protocol):
    """A thread's live headers, for replying in it (Gmail; ADR-0046 §8.6)."""

    async def headers(self, identity: Identity, thread_id: str) -> ThreadHeaders | None:
        """None when the thread is gone. NotFound / ReconnectRequired for the connection."""
        ...
