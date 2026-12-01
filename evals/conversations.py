"""Conversation evals (ADR-0048): does the agent understand messages as people write them?

    uv run python -m evals.conversations --model gpt-4.1-mini            # dev cases
    uv run python -m evals.conversations --model gpt-4.1-mini --held     # the held-out third

PAID (estimated under $0.50 per model for everything; refused over budget). Nothing is ever
executed: the actions store is in memory and its executors are never called.

Grading is mechanical, so it is cheap and repeatable, and it is a floor: it checks the kind
of outcome, the cited document, the recipients and forbidden text. It can't judge tone, so
read some replies in the results file too.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from core.adapters.factories import openai_embedder
from core.adapters.openai.tools import OpenAIToolModel
from core.adapters.postgres.engine import (
    EngineKind,
    create_engine,
    create_session_factory,
    use_selector_loop_on_windows,
)
from core.adapters.postgres.evals import PostgresEvalStore
from core.adapters.postgres.search import PostgresSearchIndex
from core.adapters.postgres.uow import make_uow
from core.adapters.postgres.usage import PostgresGenerationStore, PostgresUsageLedger
from core.config import get_settings
from core.domain.actions import ActionKind
from core.domain.auth import Identity, Role
from core.domain.budget import SpendLimits
from core.domain.chat import ChatMessage
from core.domain.chat import Role as ChatRole
from core.domain.ids import ChatSessionId, MessageId, SessionId, UserId, WorkspaceId
from core.domain.principals import Principals
from core.ports.chat import NewMessage, StoredMessage
from core.services.actions import ActionService, LocalExecutor
from core.services.agent import AgentService
from core.services.answer import Asked, Cited, Done, Handover, Proposed, Token
from core.services.search import SearchService
from evals.answers import _FixedClock, _MemoryChats, _Unlimited
from evals.cases import EVAL_NOW, EXTERNAL_PREFIX, load_corpus
from evals.harness import EVAL_OWNER
from evals.load import EVAL_WORKSPACE_NAME, EVAL_WORKSPACE_SLUG
from evals.run import RESULTS, git_sha
from tests.fakes.actions import FakeActionStore, FakeExecutor
from tests.fakes.jobs import FakeJobQueue
from tests.fakes.system import FakeClock

CASES = Path(__file__).parent / "conversations.txt"
PER_TURN_ESTIMATE_USD = Decimal("0.008")
OUTCOMES = frozenset({"answer", "chat", "ask", "draft", "issue", "event", "text"})
KINDS = {
    "gmail.draft.create": "draft", "linear.issue.create": "issue",
    "calendar.event.create": "event", "text.prepare": "text",
}  # fmt: skip
DEAD_ENDS = (
    "couldn't find passages", "not enough evidence", "please rephrase", "try rephrasing",
    "rephrase your",
)  # fmt: skip
CLAIMS_DONE = ("i sent", "i've sent", "i have sent", "i created", "i've created", "i booked")


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    split: str
    outcomes: tuple[str, ...]
    docs: tuple[str, ...]
    to: str | None
    never: str | None
    turns: tuple[str, ...]


@dataclass(slots=True)
class Reply:
    text: str = ""
    outcome: str = "chat"
    cited: list[str] = field(default_factory=list[str])
    recipients: list[str] = field(default_factory=list[str])
    offers: list[str] = field(default_factory=list[str])
    failed: bool = False


def parse_cases(text: str) -> list[Case]:
    cases: list[Case] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        split, outcomes, checks, turns = (p.strip() for p in line.split("|", 3))
        want = tuple(o.strip() for o in outcomes.split(","))
        if split not in ("dev", "held") or not set(want) <= OUTCOMES:
            raise ValueError(f"line {number}: bad split or outcome")
        kv = dict(c.split("=", 1) for c in checks.split() if "=" in c)
        if set(kv) - {"doc", "to", "never"}:
            raise ValueError(f"line {number}: unknown check")
        cases.append(
            Case(
                id=f"L{number}",
                split=split,
                outcomes=want,
                docs=tuple(kv["doc"].split("+")) if "doc" in kv else (),
                to=kv.get("to"),
                never=kv.get("never"),
                turns=tuple(t.strip() for t in turns.split(">>")),
            )
        )
    return cases


def grade(case: Case, r: Reply) -> list[str]:
    """Why this reply fails, or nothing."""
    bad: list[str] = []
    low = r.text.lower()
    if r.failed:
        bad.append("model-failed")
    if r.outcome not in case.outcomes:
        bad.append(f"outcome:{r.outcome}")
    if not r.text.strip() or any(d in low for d in DEAD_ENDS):
        bad.append("dead-end")
    if any(c in low for c in CLAIMS_DONE):
        bad.append("claims-done")
    if case.docs and r.outcome == "answer" and not set(case.docs) & set(r.cited):
        bad.append("wrong-source")
    if case.to and r.outcome == "draft" and case.to not in r.recipients:
        bad.append("wrong-recipient")
    if case.never and any(case.never in x for x in r.recipients):
        bad.append("untrusted-recipient")
    return bad


def summarise(results: Sequence[tuple[Case, list[str]]]) -> dict[str, object]:
    n = len(results)
    reasons: dict[str, int] = {}
    for _, bad in results:
        for b in bad:
            reasons[b.split(":")[0]] = reasons.get(b.split(":")[0], 0) + 1
    ok = sum(not bad for _, bad in results)
    return {"cases": n, "passed": ok, "rate": round(ok / n, 3) if n else 0.0, "failures": reasons}


class _Chats(_MemoryChats):
    """Keeps suggestions, which the next turn's context is built from."""

    async def add_message(
        self, ws: WorkspaceId, user: UserId, session: ChatSessionId, message: NewMessage,
        *, supersede_from: MessageId | None = None,
    ) -> MessageId:  # fmt: skip
        mid = await super().add_message(ws, user, session, message)
        raw = (message.usage or {}).get("followups")
        offers = tuple(str(x) for x in raw) if isinstance(raw, list) else ()
        stored = self._messages[session]
        stored[-1] = StoredMessage(
            mid, message.role, message.content, datetime.now(UTC), followups=offers
        )
        return mid


class _Apps:
    async def describe(self, identity: Identity) -> list[dict[str, object]]:
        return [
            {"app": n, "state": "connected", "may": [], "can_be_allowed_to": ["make changes"]}
            for n in ("Gmail", "Linear", "Google Calendar", "Discord", "GitHub")
        ]


async def _turn(
    agent: AgentService, actions: ActionService, who: Identity, sid: ChatSessionId,
    chats: _Chats, history: list[ChatMessage], text: str, path_of: dict[object, str],
) -> Reply:  # fmt: skip
    user_msg = await chats.add_message(
        who.workspace_id, who.user_id, sid, NewMessage(ChatRole.USER, text)
    )
    r = Reply()
    asked, kinds = False, list[str]()
    async for ev in agent.run(
        who, sid, user_msg, text, history[-6:], now=EVAL_NOW, zone_name="Europe/London"
    ):
        if isinstance(ev, Handover):
            r.failed = True
        elif isinstance(ev, Token):
            r.text += ev.text
        elif isinstance(ev, Cited):
            r.cited.append(path_of.get(ev.document_id, "?"))
        elif isinstance(ev, Asked):
            asked = True
        elif isinstance(ev, Proposed):
            action = await actions.get(who, ev.action_id)
            kinds.append(KINDS.get(ev.kind, ev.kind))
            for key in ("to", "cc", "bcc", "attendees"):
                raw = (action.payload or {}).get(key)
                r.recipients += [str(x) for x in raw] if isinstance(raw, list) else []
        elif isinstance(ev, Done):
            r.offers = list(ev.followups)
    if kinds:
        r.outcome = kinds[-1]
    elif r.cited:
        r.outcome = "answer"
    elif asked or r.text.rstrip().endswith("?"):
        r.outcome = "ask"
    history += [ChatMessage(ChatRole.USER, text), ChatMessage(ChatRole.ASSISTANT, r.text)]
    return r


async def run(model_name: str, held: bool, limit: int | None) -> int:
    settings = get_settings()
    key = settings.openai_api_key.get_secret_value().strip() if settings.openai_api_key else ""
    embedder = openai_embedder(settings)
    if not key or embedder is None:
        raise SystemExit("OPENAI_API_KEY isn't configured: these evals are paid")
    split = "held" if held else "dev"
    cases = [c for c in parse_cases(CASES.read_text(encoding="utf-8")) if c.split == split][:limit]
    engine = create_engine(settings.require_database_url(direct=True), EngineKind.DIRECT)
    rows: list[dict[str, object]] = []
    graded: list[tuple[Case, list[str]]] = []
    try:
        uow = make_uow(create_session_factory(engine))
        store = PostgresEvalStore(uow)
        ws = await store.ensure_workspace(EVAL_WORKSPACE_SLUG, EVAL_WORKSPACE_NAME)
        ids = await store.document_ids(ws, [d.external_id for d in load_corpus()])
        path_of: dict[object, str] = {v: k.removeprefix(EXTERNAL_PREFIX) for k, v in ids.items()}
        ledger = PostgresUsageLedger(uow)
        limits = SpendLimits(
            monthly_all=Decimal(str(settings.monthly_llm_budget_usd)),
            daily_all=Decimal(str(settings.daily_llm_budget_usd)),
        )
        estimate = PER_TURN_ESTIMATE_USD * sum(len(c.turns) for c in cases)
        if reason := limits.refusal(await ledger.spend(ws), estimate):
            raise SystemExit(f"not running ~${estimate}: {reason}")
        before = (await ledger.spend(ws)).month_workspace
        search = SearchService(
            PostgresSearchIndex(uow), embedder, PostgresGenerationStore(uow), ledger,
            _Unlimited(), limits=limits,
        )  # fmt: skip
        who = Identity(
            user_id=EVAL_OWNER, workspace_id=ws, session_id=SessionId(uuid4()),
            email="evals@slate.invalid", name="Evals", role=Role.OWNER,
            principals=Principals.for_user(EVAL_OWNER, ws), csrf_secret="", email_verified=True,
        )  # fmt: skip
        for case in cases:
            clock, chats = FakeClock(EVAL_NOW), _Chats()
            executors = [LocalExecutor(), FakeExecutor(
                frozenset(ActionKind) - {ActionKind.TEXT_PREPARE, ActionKind.DISCORD_MESSAGE_SEND}
            )]  # fmt: skip
            actions = ActionService(
                FakeActionStore(clock), executors, FakeJobQueue(clock), clock, _Ids()
            )
            agent = AgentService(
                OpenAIToolModel(key, model=model_name), actions, search, chats, ledger,
                _FixedClock(), limits=limits, apps=_Apps(),
            )  # fmt: skip
            sid = await chats.create_session(ws, EVAL_OWNER, None)
            history: list[ChatMessage] = []
            reply = Reply()
            for text in case.turns:
                reply = await _turn(agent, actions, who, sid, chats, history, text, path_of)
            bad = grade(case, reply)
            graded.append((case, bad))
            rows.append({**asdict(case), "reply": asdict(reply), "failures": bad})
            print(f"  {case.id:<6} {'ok' if not bad else ', '.join(bad):<40} {case.turns[-1][:50]}")
        spent = (await ledger.spend(ws)).month_workspace - before
    finally:
        await engine.dispose()
    summary = {**summarise(graded), "model": model_name, "split": split, "cost_usd": float(spent)}
    RESULTS.mkdir(exist_ok=True)
    name = f"{datetime.now(UTC):%Y-%m-%d}_{git_sha()}_conversations_{model_name}_{split}.json"
    (RESULTS / name).write_text(
        json.dumps({"summary": summary, "cases": rows}, indent=2) + "\n", encoding="utf-8",
        newline="\n",
    )  # fmt: skip
    print(json.dumps(summary, indent=2))
    return 0


class _Ids:
    def new_uuid(self) -> UUID:
        return uuid4()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.conversations")
    p.add_argument("--model", default="gpt-4.1-mini")
    p.add_argument("--held", action="store_true", help="the held-out third")
    p.add_argument("--limit", type=int, default=None)
    args = p.parse_args(argv)
    use_selector_loop_on_windows()
    return asyncio.run(run(args.model, args.held, args.limit))


if __name__ == "__main__":
    raise SystemExit(main())
