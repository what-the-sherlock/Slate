"""Structured Linear questions end to end with fakes (ADR-0047): each test is one root cause
of "Linear can't answer basic questions"."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from core.domain.auth import Identity, Role
from core.domain.budget import SpendLimits
from core.domain.chat import ChatMessage
from core.domain.documents import DocumentUpsert, NewChunk
from core.domain.ids import GenerationId, SessionId, SourceId, UserId, WorkspaceId
from core.domain.principals import Principals, user_principal
from core.services.answer import AnswerService, Done, SourcesFound, Token
from core.services.search import SearchService
from tests.fakes.chat import InMemoryChatStore
from tests.fakes.models import FakeChatModel, FakeEmbedder, WordTokenizer
from tests.fakes.rate_limit import InMemoryRateLimiter
from tests.fakes.storage import InMemoryIndex
from tests.fakes.system import FakeClock
from tests.fakes.usage import InMemoryGenerations, InMemoryLedger

WS = WorkspaceId(uuid4())
ADA, BEN = UserId(uuid4()), UserId(uuid4())
SOURCE = SourceId(uuid4())
GEN = GenerationId(1)
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)


def who(user: UserId = ADA) -> Identity:
    return Identity(
        user_id=user, workspace_id=WS, session_id=SessionId(uuid4()), email="a@b.c", name="A",
        role=Role.OWNER, email_verified=True, principals=Principals.for_user(user, WS),
        csrf_secret="c",
    )  # fmt: skip


class Env:
    """A vector lane whose gate nothing passes: similarity alone would always abstain."""

    def __init__(self) -> None:
        self.index = InMemoryIndex()
        self.index.connectors[SOURCE] = "linear"
        self.index.owners[SOURCE] = ADA
        embedder = FakeEmbedder()
        gens = InMemoryGenerations()
        gens.present_gen = (GEN, embedder.model)
        self.embedder = embedder
        ledger, limiter = InMemoryLedger(Decimal(0)), InMemoryRateLimiter(FakeClock())
        limits = SpendLimits.monthly_only(Decimal(5))
        self.model = FakeChatModel(self._reply)
        self.svc = AnswerService(
            SearchService(self.index, embedder, gens, ledger, limiter, limits=limits),
            self.model, InMemoryChatStore(), ledger, limiter, WordTokenizer(), limits=limits,
            min_similarity=0.99, clock=FakeClock(NOW),
        )  # fmt: skip

    @staticmethod
    def _reply(messages: Sequence[ChatMessage]) -> str:
        if "You plan searches" in messages[0].content:
            return '{"queries": ["q"], "intent": "lookup", "person": "Alex"}'
        return "Here they are [1]."

    async def issue(self, n: int, *, shared: bool = False, **facts: object) -> None:
        fx: dict[str, object] = {
            "type": "issue", "identifier": f"ENG-{n}", "state_type": "started", "priority": 0,
            "mine": False, "assignee": None, "creator": "Alex Kim", "labels": [], **facts,
        }  # fmt: skip
        text = f"Status: {fx['state_type']} body {n}"
        acl = (user_principal(ADA), *((user_principal(BEN),) if shared else ()))
        await self.index.write_document(
            WS,
            DocumentUpsert(SOURCE, f"linear:{n}", "https://linear.app/x", f"ENG-{n}: Item {n}",
                           "text/markdown", str(n), acl, author="Alex Kim", source_updated_at=NOW,
                           metadata={"kind": "linear", "facts": fx}),
            [NewChunk(0, text, 4)],
            {GEN: (await self.embedder.embed_documents([text])).vectors},
            data_class="private",
        )  # fmt: skip

    async def ask(self, q: str, user: UserId = ADA) -> tuple[str, list[str], str]:
        """(reply, titles shown, the last prompt's user turn)."""
        events = [e async for e in self.svc.answer(who(user), q, None)]
        assert isinstance(events[-1], Done)
        shown = [s.passage.title for e in events if isinstance(e, SourcesFound) for s in e.sources]
        text = "".join(e.text for e in events if isinstance(e, Token))
        return text, shown, self.model.requests[-1][-1].content


async def test_my_open_issues_are_filtered_not_guessed() -> None:
    env = Env()
    await env.issue(1, mine=True, assignee="Ada")
    await env.issue(2, mine=True, assignee="Ada", state_type="completed")
    await env.issue(3, assignee="Ben")
    _, shown, prompt = await env.ask("What Linear issues are assigned to me?")
    assert shown == ["ENG-1: Item 1"]
    assert "1 Linear issue matches (assigned to you, open)" in prompt


async def test_counts_come_from_every_match_not_from_the_passages_shown() -> None:
    env = Env()
    for n in range(1, 24):
        await env.issue(n)
    _, shown, prompt = await env.ask("How many Linear issues are in progress?")
    assert len(shown) == 16
    assert "23 Linear issues match (in progress); the first 16 are below." in prompt


async def test_assigned_to_alex_means_the_assignee_not_the_author() -> None:
    env = Env()
    await env.issue(1, assignee="Ben")  # created by Alex, like every issue here
    await env.issue(2, assignee="Alex Kim")
    _, shown, _ = await env.ask("Show Linear issues assigned to Alex")
    assert shown == ["ENG-2: Item 2"]


async def test_overdue_uses_the_due_date() -> None:
    env = Env()
    await env.issue(1, due="2026-11-20")
    await env.issue(2, due="2026-12-20")
    await env.issue(3, due="2026-11-20", state_type="completed")
    _, shown, _ = await env.ask("Which Linear issues are overdue?")
    assert shown == ["ENG-1: Item 1"]


async def test_nothing_matching_is_said_plainly_without_a_model_answer() -> None:
    env = Env()
    await env.issue(1)
    text, shown, _ = await env.ask("Which Linear issues are overdue?")
    assert text == "No Linear issues match: open, due by 29 Nov."
    assert shown == []
    assert len(env.model.requests) == 1  # the planner only


async def test_before_any_facts_are_synced_nothing_is_claimed() -> None:
    env = Env()
    text, _, _ = await env.ask("Which Linear issues are overdue?")
    assert "No Linear issues match" not in text


async def test_me_is_never_the_colleague_who_shared_the_source() -> None:
    env = Env()
    await env.issue(1, shared=True, mine=True, assignee="Ada")
    text, shown, _ = await env.ask("What Linear issues are assigned to me?", user=BEN)
    assert shown == []
    assert text.startswith("No Linear issues match")


async def test_hidden_issues_are_never_counted() -> None:
    env = Env()
    await env.issue(1)
    await env.issue(2, shared=True)
    _, shown, prompt = await env.ask("How many Linear issues are in progress?", user=BEN)
    assert shown == ["ENG-2: Item 2"]
    assert "1 Linear issue matches" in prompt


async def test_an_identifier_finds_its_issue_and_the_creator_is_not_shown_as_from() -> None:
    env = Env()
    await env.issue(7)
    await env.issue(8)
    _, shown, prompt = await env.ask("What is the status of eng-7 in Linear?")
    assert shown == ["ENG-7: Item 7"]
    assert 'from="Alex Kim"' not in prompt
