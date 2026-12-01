"""The conversation agent (ADR-0046, ADR-0048): one model reads the message, uses tools and
replies, asks, or prepares actions for approval.

The model decides what the user means. The server decides what is allowed and true:

* Read tools go through SearchService (ACLs in SQL) and live, read-only lookups. Passages
  are numbered across the turn; the reply is checked before it is shown, and only numbers
  issued in this turn survive. A reply that found passages but cites none is sent back once.
* Prepare tools call ``ActionService.propose`` / ``ask``, which validate and store. What was
  prepared is stated by the server, so the model can't claim to have done anything.
* Trust is computed here: addresses come from what the user typed, the replied-to thread's
  headers, a person the user named, or a lookup. A button Slate wrote doesn't count.
* A turn is bounded (steps, tokens, time), every call is budget-checked and recorded, and
  the last step must reply. If the model is down, the fixed pipeline answers (Handover).

Logs carry counts, tool names and kinds, never arguments or text.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, tzinfo
from datetime import time as dtime
from typing import cast
from uuid import UUID

import structlog
from pydantic import BaseModel, ValidationError

from core.domain.actions import (
    ActionKind,
    ChoiceOption,
    Plan,
    Status,
    reply_subject,
    thread_id_from_uri,
)
from core.domain.agent import (
    ASK_TOOL,
    ISSUES_TOOL,
    MAX_CALLS_PER_STEP,
    MAX_OFFERS,
    MAX_QUESTIONS,
    MAX_REPEATS,
    MAX_STEPS,
    MAX_TOKENS_IN,
    NEED_CITATIONS,
    OFFER_TOOL,
    PERSON_TOOL,
    PROPOSE_CANCEL_TOOL,
    PROPOSE_CHANGE_TOOL,
    PROPOSE_COMMENT_TOOL,
    PROPOSE_EMAIL_TOOL,
    PROPOSE_EVENT_TOOL,
    PROPOSE_LINEAR_TOOL,
    PROPOSE_TEXT_TOOL,
    PROPOSE_UPDATE_TOOL,
    READ_TOOL,
    SEARCH_RESULTS,
    SEARCH_TOOL,
    STEP_MAX_TOKENS,
    TURN_SECONDS,
    WRAP_UP,
    AgentMessage,
    AskArgs,
    IssuesArgs,
    OfferArgs,
    PersonArgs,
    ProposeCalendarEvent,
    ProposeEmailDraft,
    ProposeEventCancel,
    ProposeEventChange,
    ProposeLinearComment,
    ProposeLinearIssue,
    ProposeLinearUpdate,
    ProposeText,
    ReadArgs,
    SearchArgs,
    ToolCall,
    ToolOutcome,
    ToolSpec,
    ToolTurn,
    short,
    step_summary,
    system_prompt,
    tool_result,
)
from core.domain.agent import (
    Meta as MetaArgs,
)
from core.domain.answer import (
    MAX_FOLLOWUP_CHARS,
    AnswerMode,
    Passage,
    Source,
    validate_citations,
)
from core.domain.auth import Identity
from core.domain.budget import SpendLimits
from core.domain.chat import ChatMessage, Role, Usage
from core.domain.documents import ScoredChunk, SearchFilters
from core.domain.errors import (
    AppError,
    BudgetExceeded,
    RateLimited,
    UpstreamUnavailable,
    ValidationFailed,
)
from core.domain.ids import ChatSessionId, DocumentId, MessageId
from core.domain.issues import OPEN, IssueFilters
from core.domain.planner import CONNECTORS_BY_KIND, KIND_BY_CONNECTOR
from core.ports.agent import ConnectedApps, LiveTool, ReplyContext
from core.ports.chat import ChatStore, Citation, NewMessage
from core.ports.models import ToolModel
from core.ports.system import Clock
from core.ports.usage import UsageEntry, UsageLedger
from core.services.actions import ActionService, Proposal
from core.services.answer import (
    AnswerEvent,
    Asked,
    Cited,
    Done,
    Freshness,
    Handover,
    Meta,
    Proposed,
    SourcesFound,
    Step,
    Token,
    chat_price,
    owner_at_home,
)
from core.services.search import SearchService

log = structlog.get_logger(__name__)

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_NAME_ADDR = re.compile(r"([^,<>]{1,80}?)\s*<([^<>\s]+@[^<>\s]+)>")
READ_CHUNKS = 16
MAX_REPLY = 8_000
TURN_ESTIMATE = (4_000, STEP_MAX_TOKENS)


@dataclass
class _Turn:
    identity: Identity
    session_id: ChatSessionId
    now: datetime
    seen: dict[str, ScoredChunk] = field(default_factory=dict[str, ScoredChunk])
    known_ids: set[str] = field(default_factory=set[str])
    names: dict[str, str] = field(default_factory=dict[str, str])
    records: dict[str, Mapping[str, object]] = field(
        default_factory=dict[str, Mapping[str, object]]
    )
    waiting: dict[str, UUID] = field(default_factory=dict[str, UUID])  # P1... -> proposal
    trusted: set[str] = field(default_factory=set[str])
    words: list[str] = field(default_factory=list[str])  # the user's own messages
    grounds: list[str] = field(default_factory=list[str])
    plan: Plan | None = None
    proposed: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])
    asked: list[str] = field(default_factory=list[str])
    calls: dict[tuple[str, str], int] = field(default_factory=dict[tuple[str, str], int])
    tokens_in: int = 0
    steps: int = 0
    filters: SearchFilters = field(default_factory=SearchFilters)  # the user's own chips
    # Passages whose text the model was given this turn: only these can be cited.
    shown: set[int] = field(default_factory=set[int])
    offers: list[str] = field(default_factory=list[str])  # buttons under this reply
    offered_texts: set[str] = field(default_factory=set[str])  # buttons Slate wrote before
    notes: list[str] = field(default_factory=list[str])

    def ref(self, chunk: ScoredChunk) -> str:
        for ref, c in self.seen.items():
            if c.chunk_id == chunk.chunk_id:
                return ref
        ref = f"S{len(self.seen) + 1}"
        self.seen[ref] = chunk
        self.grounds.append(chunk.content)
        return ref

    def citable(self) -> dict[int, ScoredChunk]:
        return {int(r[1:]): c for r, c in self.seen.items() if int(r[1:]) in self.shown}


class AgentService:
    def __init__(
        self,
        model: ToolModel,
        actions: ActionService,
        search: SearchService,
        chats: ChatStore,
        ledger: UsageLedger,
        clock: Clock,
        *,
        limits: SpendLimits,
        live: Sequence[LiveTool] = (),
        replies: ReplyContext | None = None,
        apps: ConnectedApps | None = None,
        freshness: Freshness | None = None,
    ) -> None:
        self._apps = apps
        self._freshness = freshness
        self._replies = replies
        self._model = model
        self._actions = actions
        self._search = search
        self._chats = chats
        self._ledger = ledger
        self._clock = clock
        self._limits = limits
        self._live = {t.spec.name: t for t in live}

    async def run(
        self,
        identity: Identity,
        session_id: ChatSessionId,
        user_message: MessageId,
        question: str,
        history: Sequence[ChatMessage],
        *,
        now: datetime,
        zone_name: str,
        answering: UUID | None = None,
        filters: SearchFilters | None = None,
        anchor: Sequence[DocumentId] = (),
    ) -> AsyncIterator[AnswerEvent | Handover]:
        started = time.perf_counter()
        yield Meta(session_id, user_message, question)
        turn = _Turn(identity, session_id, now, filters=filters or SearchFilters())
        said = [question, *(m.content for m in history if m.role is Role.USER)]
        turn.words = said
        turn.grounds.extend([*said, *(m.content for m in history if m.role is Role.ASSISTANT)])
        context = await self._context(turn, anchor)
        # An address the user typed is theirs. One inside a button Slate wrote is the
        # model's: clicking it must not make the address trusted (a lookup may).
        for w in said:
            if " ".join(w.split()) not in turn.offered_texts:
                turn.trusted.update(x.lower() for x in _EMAIL.findall(w))
        tools = self._tools()
        kinds = sorted(k.value for k in self._actions.kinds)
        messages: list[AgentMessage] = [
            AgentMessage("system", system_prompt(now.date(), zone_name, kinds)),
            AgentMessage("user", context),
            *(_history_message(m) for m in history if m.role is not Role.SYSTEM),
            AgentMessage("user", question),
        ]
        final, corrected = "", False
        deadline = time.monotonic() + TURN_SECONDS
        try:
            while turn.steps < MAX_STEPS and not turn.asked:
                last = (
                    turn.steps == MAX_STEPS - 1
                    or turn.tokens_in > MAX_TOKENS_IN
                    or time.monotonic() > deadline
                )
                if last and turn.steps:
                    messages.append(AgentMessage("system", WRAP_UP))
                step = await self._step(turn, messages, tools, allow_tools=not last)
                if not step.calls:
                    final = step.text
                    if self._needs_citations(turn, final) and not corrected and not last:
                        corrected = True
                        messages.append(AgentMessage("assistant", final))
                        messages.append(AgentMessage("system", NEED_CITATIONS))
                        continue
                    break
                if last:  # it was told to reply and didn't
                    turn.notes.append("Slate stopped early to stay within its limits.")
                    break
                messages.append(AgentMessage("assistant", step.text, calls=step.calls))
                for call in step.calls[:MAX_CALLS_PER_STEP]:
                    content, events = await self._call(turn, call)
                    messages.append(AgentMessage("tool", content, call_id=call.id))
                    for ev in events:
                        yield ev
                for skipped in step.calls[MAX_CALLS_PER_STEP:]:
                    note = tool_result(skipped.name, "Not run: one call at a time.")
                    messages.append(AgentMessage("tool", note, call_id=skipped.id))
        except BudgetExceeded:
            turn.notes.append("The AI budget is used up, so Slate stopped here.")
        except (UpstreamUnavailable, RateLimited) as e:
            log.warning("agent.model_failed", error=e.code)
            if not turn.proposed and not turn.asked:
                yield Handover()
                return
            turn.notes.append("The AI service stopped responding; what was prepared is below.")

        by_n = turn.citable()
        # Checked before it is shown: only numbers issued in this turn survive.
        text, kept = validate_citations(_plain_refs(self._reply(turn, final)), by_n)
        if turn.proposed or turn.asked:
            mode: AnswerMode = "agent"
        elif kept:
            mode = "grounded"
        else:  # nothing cited: after finding passages, say it isn't from them
            mode = "general" if turn.shown else "chat"
        if kept:
            yield SourcesFound(tuple(Source(n, _passage(by_n[n])) for n in kept))
        for piece in _pieces(text):
            yield Token(piece)
        for n in kept:
            yield Cited(n, by_n[n].chunk_id, by_n[n].document_id)
        latency = int((time.perf_counter() - started) * 1000)
        offers = tuple(turn.offers)
        msg = await self._chats.add_message(
            identity.workspace_id, identity.user_id, session_id,
            NewMessage(
                Role.ASSISTANT, text, parent_id=user_message, model=self._model.model,
                usage={"mode": mode, "steps": turn.steps, "tokens_in": turn.tokens_in,
                       "followups": list(offers)},
                latency_ms=latency,
            ),
        )  # fmt: skip
        if kept:
            await self._chats.add_citations(
                msg, [Citation(n, by_n[n].chunk_id, by_n[n].document_id) for n in kept]
            )
        if turn.plan is not None:
            await self._actions.attach_message(identity, turn.plan.id, msg)
        log.info(
            "agent.done", mode=mode, steps=turn.steps, cited=len(kept),
            proposed=len(turn.proposed), asked=len(turn.asked), offers=len(offers),
        )  # fmt: skip
        yield Done(
            msg, False, self._model.model, latency, tuple(kept),
            notices=tuple(dict.fromkeys(turn.notes)), mode=mode, followups=offers,
        )  # fmt: skip

    def _needs_citations(self, turn: _Turn, text: str) -> bool:
        if not turn.shown or turn.proposed or not text.strip():
            return False
        return not validate_citations(_plain_refs(text), turn.citable())[1]

    async def _context(self, turn: _Turn, anchor: Sequence[DocumentId]) -> str:
        """What the model should know before reading the message: who this is, what is
        connected, what is waiting, what was last offered. Data, like any tool result."""
        ident = turn.identity
        body: dict[str, object] = {"user": ident.name}
        if self._apps is not None:
            try:
                body["apps"] = await self._apps.describe(ident)
            except AppError as e:  # context only improves a reply
                log.info("agent.apps_unavailable", error=e.code)
        _, actions, questions = await self._actions.for_session(ident, turn.session_id)
        waiting = [a for a in actions if a.status is Status.PROPOSED and a.payload][-5:]
        rows: list[dict[str, object]] = []
        for i, a in enumerate(waiting, start=1):
            turn.waiting[f"P{i}"] = a.id
            rows.append({"ref": f"P{i}", "kind": a.kind.value, "fields": a.payload})
        if rows:
            body["waiting_proposals"] = rows
        for q in questions:
            for o in q.options:
                turn.offered_texts.add(o.label)
                turn.offered_texts.add(f"{o.label} ({o.detail})")
        if questions:
            q = questions[-1]
            body["your_last_question"] = {
                "question": q.prompt, "options": [o.label for o in q.options],
                "answered": q.answered_at is not None,
            }  # fmt: skip
        stored = await self._chats.messages(
            ident.workspace_id, ident.user_id, turn.session_id, limit=12
        )
        for m in stored:
            turn.offered_texts.update(" ".join(f.split()) for f in m.followups)
        last = next((m for m in reversed(stored) if m.role is Role.ASSISTANT), None)
        if last is not None and last.followups:
            body["your_last_suggestions"] = list(last.followups)
        if anchor:
            chunks = await self._search.document_chunks(
                ident, list(anchor)[:3], turn.words[0][:200], 3
            )
            body["last_cited"] = [
                {"ref": turn.ref(c), "title": c.title, "from": c.author} for c in chunks
            ]
        return tool_result("context", body)

    # ------------------------------------------------------------ the loop

    def _tools(self) -> list[ToolSpec]:
        tools = [
            SEARCH_TOOL, READ_TOOL, ISSUES_TOOL, PERSON_TOOL, OFFER_TOOL,
            *(t.spec for t in self._live.values()),
        ]  # fmt: skip
        kinds = self._actions.kinds
        if ActionKind.TEXT_PREPARE in kinds:
            tools.append(PROPOSE_TEXT_TOOL)
        if ActionKind.LINEAR_ISSUE_CREATE in kinds:
            tools.append(PROPOSE_LINEAR_TOOL)
        if ActionKind.GMAIL_DRAFT_CREATE in kinds:
            tools.append(PROPOSE_EMAIL_TOOL)
        if ActionKind.CALENDAR_EVENT_CREATE in kinds:
            tools.append(PROPOSE_EVENT_TOOL)
        for kind, spec in (
            (ActionKind.LINEAR_ISSUE_UPDATE, PROPOSE_UPDATE_TOOL),
            (ActionKind.LINEAR_COMMENT_CREATE, PROPOSE_COMMENT_TOOL),
            (ActionKind.CALENDAR_EVENT_UPDATE, PROPOSE_CHANGE_TOOL),
            (ActionKind.CALENDAR_EVENT_CANCEL, PROPOSE_CANCEL_TOOL),
        ):
            if kind in kinds:
                tools.append(spec)
        tools.append(ASK_TOOL)
        return tools

    async def _step(
        self, turn: _Turn, messages: Sequence[AgentMessage], tools: Sequence[ToolSpec], *,
        allow_tools: bool,
    ) -> ToolTurn:  # fmt: skip
        identity = turn.identity
        spend = await self._ledger.spend(identity.workspace_id)
        upcoming = chat_price(self._model.model, *TURN_ESTIMATE)
        if reason := self._limits.refusal(spend, upcoming, privileged=owner_at_home(identity)):
            raise BudgetExceeded(reason)
        turn.steps += 1
        step, usage = await self._model.complete(
            messages, tools, max_tokens=STEP_MAX_TOKENS, allow_tools=allow_tools
        )
        turn.tokens_in += usage.tokens_in
        await self._record(identity, usage)
        return step

    async def _record(self, identity: Identity, usage: Usage) -> None:
        await self._ledger.record(
            UsageEntry(
                workspace_id=identity.workspace_id, provider="openai", model=usage.model,
                kind="chat", data_class="private", tokens_in=usage.tokens_in,
                tokens_out=usage.tokens_out,
                cost_usd=chat_price(usage.model, usage.tokens_in, usage.tokens_out),
            )
        )  # fmt: skip

    async def _call(self, turn: _Turn, call: ToolCall) -> tuple[str, list[AnswerEvent]]:
        key = (call.name, call.arguments)
        turn.calls[key] = turn.calls.get(key, 0) + 1
        if turn.calls[key] > MAX_REPEATS:
            return tool_result(call.name, "Already done: use the earlier result."), []
        try:
            return await self._dispatch(turn, call)
        except ValidationFailed as e:
            return tool_result(call.name, {"error": e.detail}), []
        except AppError as e:
            log.info("agent.tool_failed", tool=call.name, error=e.code)
            return tool_result(call.name, {"error": e.detail}), [
                Step(turn.steps, call.name, f"{step_summary(call.name)} (failed)")
            ]

    async def _dispatch(self, turn: _Turn, call: ToolCall) -> tuple[str, list[AnswerEvent]]:
        name = call.name
        if name == "search_sources":
            args = _args(SearchArgs, call)
            body, detail = await self._search_tool(turn, args)
        elif name == "read_document":
            body, detail = await self._read_tool(turn, _args(ReadArgs, call))
        elif name == "find_issues":
            body, detail = await self._issues_tool(turn, _args(IssuesArgs, call))
        elif name == "offer_choices":
            offers = [
                " ".join(c.split())[:MAX_FOLLOWUP_CHARS] for c in _args(OfferArgs, call).choices
            ]
            turn.offers = [c for c in dict.fromkeys(offers) if c][:MAX_OFFERS]
            return tool_result(name, "Shown under your reply. Now reply."), []
        elif name == "resolve_person":
            body, detail = await self._person_tool(turn, _args(PersonArgs, call))
        elif name == "ask_user":
            return await self._ask_tool(turn, _args(AskArgs, call))
        elif name == "propose_text":
            return await self._propose(turn, ActionKind.TEXT_PREPARE, _args(ProposeText, call))
        elif name == "propose_linear_issue":
            return await self._propose(
                turn, ActionKind.LINEAR_ISSUE_CREATE, _args(ProposeLinearIssue, call)
            )
        elif name == "propose_calendar_event":
            return await self._propose(
                turn, ActionKind.CALENDAR_EVENT_CREATE, _args(ProposeCalendarEvent, call)
            )
        elif name == "propose_email_draft":
            return await self._propose_email(turn, _args(ProposeEmailDraft, call))
        elif name in _CHANGES:
            kind, args_type, id_key = _CHANGES[name]
            return await self._propose_change(turn, name, kind, _args(args_type, call), id_key)
        elif name in self._live:
            out = await self._live[name].run(turn.identity, call.arguments)
            turn.known_ids |= out.known_ids
            turn.names.update(out.names)
            turn.records.update(out.records)
            turn.trusted |= {a.lower() for a in out.trusted}
            body, detail = out.result, out.detail
        else:
            return tool_result(name, {"error": "Unknown tool."}), []
        return tool_result(name, body), [Step(turn.steps, name, step_summary(name, detail))]

    # ------------------------------------------------------------ read tools

    async def _search_tool(self, turn: _Turn, a: SearchArgs) -> tuple[object, str]:
        connectors = tuple(c for k in (a.kinds or []) for c in CONNECTORS_BY_KIND[k])
        mine = turn.filters  # the user's chips always win
        f = replace(
            mine,
            connectors=mine.connectors or connectors,
            updated_after=mine.updated_after or _day(a.after, turn.now.tzinfo),
            updated_before=mine.updated_before or _day(a.before, turn.now.tzinfo, end=True),
            person=a.person,
            sent=None if a.direction is None else a.direction == "sent",
        )
        if a.newest_first:
            await self._freshen(turn, connectors)
        res = await self._search.retrieve(
            turn.identity, a.query, f, limit=SEARCH_RESULTS, recent=bool(a.newest_first)
        )
        turn.notes.extend(res.notices)
        hits = [h.chunk for h in res.hits[:SEARCH_RESULTS]]
        if a.newest_first:
            oldest = datetime.min.replace(tzinfo=UTC)
            hits.sort(key=lambda c: c.updated_at or oldest, reverse=True)
        rows = [_row(turn, c, 400) for c in hits]
        out: dict[str, object] = {"results": rows}
        if not rows:
            out["note"] = "Nothing matched these words and filters. Try fewer or different ones."
        return out, f'"{short(a.query, 40)}", {len(rows)} found'

    async def _freshen(self, turn: _Turn, connectors: Sequence[str]) -> None:
        if self._freshness is None or not connectors:
            return
        try:
            turn.notes.extend(
                await self._freshness.freshen(
                    turn.identity, connectors, now=turn.now, zone=turn.now.tzinfo or UTC
                )
            )
        except Exception as e:  # freshness only improves an answer
            log.warning("agent.freshen_failed", error=type(e).__name__)

    async def _issues_tool(self, turn: _Turn, a: IssuesArgs) -> tuple[object, str]:
        states = _STATES.get(a.status) if a.status else None
        personal = a.mine or a.assignee or a.unassigned
        f = IssueFilters(
            item=a.item or "issue",
            identifiers=tuple(i.upper() for i in a.identifiers or []),
            mine=bool(a.mine), assignee=a.assignee, unassigned=bool(a.unassigned),
            creator=a.creator,
            state_types=states if states is not None else OPEN if personal and a.status is None
            and not a.status_name else (),
            state_name=a.status_name, priorities=tuple(a.priorities or ()), team=a.team,
            project=a.project, label=a.label, active_cycle=bool(a.current_cycle),
            due_after=a.due_after, due_before=a.due_before, done_after=a.done_after,
            done_before=a.done_before,
        )  # fmt: skip
        await self._freshen(turn, ("linear",))
        facts = await self._search.issue_facts(turn.identity, f)
        out: dict[str, object] = {
            "filter": f.describe() or "all", "total": facts.total,
            "results": [_row(turn, c, 350) for c in facts.hits],
        }  # fmt: skip
        if facts.total > len(facts.hits):
            out["note"] = f"Only the first {len(facts.hits)} are listed."
        if not facts.indexed:
            out["note"] = "No Linear items are synced yet, so this says nothing about them."
        return out, f"{f.describe() or 'all'}, {facts.total} found"

    async def _read_tool(self, turn: _Turn, a: ReadArgs) -> tuple[object, str]:
        chunk = turn.seen.get(f"S{a.ref.lstrip('S')}")
        if chunk is None:
            raise ValidationFailed(f"{a.ref} isn't a passage from this turn's searches.")
        children = await self._search.attachment_children(turn.identity, [chunk.document_id])
        parts = await self._search.document_chunks(
            turn.identity, [chunk.document_id, *(c for c, _ in children)], chunk.title or "",
            READ_CHUNKS,
        )  # fmt: skip
        parts = sorted(parts, key=lambda c: (c.document_id != chunk.document_id, c.ordinal))
        # Each part is numbered, so a citation opens the passage that says it.
        rows = [_row(turn, c, 1_200) for c in (parts or [chunk])]
        return {"title": chunk.title, "parts": rows}, short(chunk.title or "a document", 50)

    async def _person_tool(self, turn: _Turn, a: PersonArgs) -> tuple[object, str]:
        res = await self._search.retrieve(
            turn.identity, a.name, SearchFilters(person=a.name), limit=SEARCH_RESULTS
        )
        found: dict[str, dict[str, object]] = {}
        needle = a.name.lower()
        named = any(needle in w.lower() for w in turn.words)
        for h in res.hits:
            c = h.chunk
            for name, addr in _NAME_ADDR.findall(c.author or ""):
                clean = name.strip().strip('"')
                if needle in clean.lower() or needle in addr.lower():
                    entry = found.setdefault(
                        addr.lower(), {"name": clean, "email": addr.lower(), "seen_in": []}
                    )
                    seen: list[str] = entry["seen_in"]  # type: ignore[assignment]
                    if len(seen) < 3:
                        seen.append(turn.ref(c))
                    if named:  # only someone the user named themselves
                        turn.trusted.add(addr.lower())
        people = list(found.values())[:8]
        return {
            "candidates": people
        }, f"{a.name}, {len(people)} match{'es' if len(people) != 1 else ''}"

    # ------------------------------------------------------------ prepare tools

    async def _ensure_plan(self, turn: _Turn, title: str) -> Plan:
        if turn.plan is None:
            turn.plan = await self._actions.start_plan(
                turn.identity, session_id=turn.session_id, title=title
            )
        return turn.plan

    async def _ask_tool(self, turn: _Turn, a: AskArgs) -> tuple[str, list[AnswerEvent]]:
        if len(turn.asked) >= MAX_QUESTIONS:
            return tool_result("ask_user", {"error": "Too many questions."}), []
        plan = await self._ensure_plan(turn, a.question)
        options = [
            ChoiceOption(id=f"o{i + 1}", label=o.label, detail=o.detail or "")
            for i, o in enumerate(a.options)
        ]
        allow = a.allow_custom if a.allow_custom is not None else True
        q = await self._actions.ask(turn.identity, plan.id, a.question, options, allow_custom=allow)
        turn.asked.append(q.prompt)
        event = Asked(
            q.id, plan.id, q.prompt, tuple((o.id, o.label, o.detail) for o in q.options),
            q.allow_custom,
        )  # fmt: skip
        return tool_result("ask_user", "Asked. Wait for the answer."), [
            Step(turn.steps, "ask_user", step_summary("ask_user")),
            event,
        ]

    async def _propose_email(
        self, turn: _Turn, a: ProposeEmailDraft
    ) -> tuple[str, list[AnswerEvent]]:
        """A draft, threaded and addressed from the thread's live headers when it replies."""
        payload: dict[str, object] = {"body": a.body, "to": a.to or [], "cc": a.cc or []}
        pre: dict[str, object] = {}
        if a.subject:
            payload["subject"] = a.subject
        if a.thread is not None:
            chunk = turn.seen.get(a.thread)
            if chunk is None:
                raise ValidationFailed(f"{a.thread} isn't a ref from this conversation.")
            tid = thread_id_from_uri(chunk.uri)
            if tid is None:
                raise ValidationFailed(
                    "Slate can reply only in Gmail threads; that source isn't one."
                )
            if self._replies is None:
                raise ValidationFailed("Replying in Gmail isn't available on this server.")
            h = await self._replies.headers(turn.identity, tid)
            if h is None:
                raise ValidationFailed("That thread is gone from Gmail.")
            turn.trusted |= {x.lower() for x in (*h.reply_to, *h.cc, *h.participants)}
            payload.update(
                thread_id=h.thread_id, in_reply_to=h.last_message_id or None,
                references=list(h.references),
                to=a.to or list(h.reply_to), cc=a.cc if a.cc is not None else list(h.cc),
                subject=a.subject or reply_subject(h.subject),
            )  # fmt: skip
            pre = {"last_message_id": h.last_message_id, "message_count": h.message_count}
            turn.grounds.append(h.subject)
        if "subject" not in payload:
            raise ValidationFailed("A new email needs a subject.")
        payload = {k: v for k, v in payload.items() if v is not None}
        return await self._propose(turn, ActionKind.GMAIL_DRAFT_CREATE, a, payload, pre)

    async def _propose_change(
        self, turn: _Turn, name: str, kind: ActionKind, a: MetaArgs, id_key: str
    ) -> tuple[str, list[AnswerEvent]]:
        """A change to something that exists: only an item a lookup returned in this turn,
        with its current values as "before" and as the precondition."""
        payload = a.model_dump(mode="json", exclude=set(MetaArgs.model_fields))
        payload = {k: v for k, v in payload.items() if v is not None}
        record = turn.records.get(str(payload.get(id_key)))
        if record is None:
            raise ValidationFailed("Look that item up first and use the id it returned.")
        before = cast(Mapping[str, object], record.get("before") or {})
        if kind in (ActionKind.LINEAR_ISSUE_UPDATE, ActionKind.LINEAR_COMMENT_CREATE):
            payload["identifier"] = str(record.get("identifier") or "")
            pre: dict[str, object] = {"updated_at": record.get("updated_at")}
        else:
            payload["guests"] = record.get("guests") or 0
            pre = {"etag": record.get("etag")}
            if kind is ActionKind.CALENDAR_EVENT_CANCEL:
                payload["title"] = str(record.get("title") or "")[:120]
        unknown = [
            str(payload[k]) for k in ("state_id", "assignee_id")
            if k in payload and str(payload[k]) not in turn.known_ids
        ]  # fmt: skip
        if unknown:
            raise ValidationFailed("Use a status or person id a lookup returned.")
        for key, label in (("state_id", "state_name"), ("assignee_id", "assignee_name")):
            if key in payload:
                payload[label] = turn.names.get(str(payload[key]), "")[:120]
        shown = {k: v for k, v in before.items() if k in payload}
        return await self._propose(turn, kind, a, payload, pre, shown, name)

    async def _propose(
        self, turn: _Turn, kind: ActionKind, a: MetaArgs,
        built: dict[str, object] | None = None, preconditions: dict[str, object] | None = None,
        before: Mapping[str, object] | None = None, tool: str | None = None,
    ) -> tuple[str, list[AnswerEvent]]:  # fmt: skip
        if built is not None:
            payload = built
        else:
            payload = a.model_dump(mode="json", exclude=set(MetaArgs.model_fields))
            payload = {k: v for k, v in payload.items() if v is not None}
        unknown = _unknown_ids(kind, payload, turn.known_ids)
        _add_names(kind, payload, turn.names)
        if unknown:
            raise ValidationFailed(
                f"Use ids returned by a lookup tool; these weren't: {', '.join(unknown)}."
            )
        refs = [r for r in (a.evidence or []) if r in turn.seen]
        evidence = [_evidence(r, turn.seen[r]) for r in refs]
        replaces = turn.waiting.get(a.replaces) if a.replaces else None
        if a.replaces and replaces is None:
            raise ValidationFailed(f"{a.replaces} isn't a waiting proposal.")
        plan = await self._ensure_plan(turn, str(payload.get("title") or kind.value))
        action = await self._actions.propose(
            turn.identity, plan.id,
            Proposal(
                kind=kind.value, payload=payload, evidence=evidence,
                assumptions=a.assumptions or [], missing=a.missing or [],
                grounds=turn.grounds, trusted_addresses=sorted(turn.trusted),
                ordinal=len(turn.proposed), preconditions=preconditions, before=before,
                replaces=replaces,
            ),
        )  # fmt: skip
        turn.proposed.append((action.id, kind.value))
        name = tool or {
            ActionKind.GMAIL_DRAFT_CREATE: "propose_email_draft",
            ActionKind.LINEAR_ISSUE_CREATE: "propose_linear_issue",
            ActionKind.CALENDAR_EVENT_CREATE: "propose_calendar_event",
        }.get(kind, "propose_text")
        return tool_result(name, {"prepared": True, "status": "waiting for the user's approval"}), [
            Step(
                turn.steps,
                name,
                step_summary(
                    name,
                    short(
                        str(
                            payload.get("title")
                            or payload.get("subject")
                            or payload.get("identifier")
                            or ""
                        ),
                        50,
                    ),
                ),
            ),
            Proposed(action.id, plan.id, kind.value),
        ]

    # ------------------------------------------------------------ summary

    def _reply(self, turn: _Turn, final: str) -> str:
        """Success and preparation are stated by the server; the rest is the model's words."""
        if turn.asked:
            return turn.asked[-1]
        n = len(turn.proposed)
        if n:
            what = "it" if n == 1 else f"{n} actions"
            return f"I've prepared {what} for you to check. Nothing happens until you approve."
        return final.strip()[:MAX_REPLY] or (
            "I couldn't finish that. Tell me a little more about what you need, "
            "or pick one of your apps to look in."
        )


_REF = re.compile(r"\[((?:S?\d{1,3}\s*,\s*)*S?\d{1,3})\]")
_STATES: dict[str, tuple[str, ...]] = {
    "open": OPEN, "in_progress": ("started",), "backlog": ("backlog",),
    "not_started": ("unstarted",), "done": ("completed",), "cancelled": ("canceled",),
    "closed": ("completed", "canceled"), "any": (),
}  # fmt: skip


def _plain_refs(text: str) -> str:
    """``[S1]`` and ``[1, 2]`` as ``[1]`` and ``[1][2]``: the form citations are checked in."""
    return _REF.sub(
        lambda m: "".join(f"[{x.strip().lstrip('S')}]" for x in m.group(1).split(",")), text
    )


def _pieces(text: str) -> list[str]:
    return re.findall(r"\S+\s*|\s+", text) or ([text] if text else [])


def _row(turn: _Turn, c: ScoredChunk, chars: int) -> dict[str, object]:
    ref = turn.ref(c)
    turn.shown.add(int(ref[1:]))
    return {
        "n": int(ref[1:]), "ref": ref, "kind": KIND_BY_CONNECTOR.get(c.connector or "", "file"),
        "title": c.title, "from": None if c.connector == "linear" else c.author,
        "date": c.updated_at.astimezone(turn.now.tzinfo).isoformat(timespec="minutes")
        if c.updated_at else None,
        "text": short(c.content, chars),
    }  # fmt: skip


def _passage(c: ScoredChunk) -> Passage:
    return Passage(
        c.chunk_id, c.document_id, c.title or "Untitled", c.heading_path, c.content,
        c.data_class, c.ordinal, c.connector, c.updated_at, c.author,
    )  # fmt: skip


_CHANGES: dict[str, tuple[ActionKind, type[MetaArgs], str]] = {
    "propose_linear_update": (ActionKind.LINEAR_ISSUE_UPDATE, ProposeLinearUpdate, "issue_id"),
    "propose_linear_comment": (ActionKind.LINEAR_COMMENT_CREATE, ProposeLinearComment, "issue_id"),
    "propose_event_change": (ActionKind.CALENDAR_EVENT_UPDATE, ProposeEventChange, "event_id"),
    "propose_event_cancel": (ActionKind.CALENDAR_EVENT_CANCEL, ProposeEventCancel, "event_id"),
}


def _args[M: BaseModel](model: type[M], call: ToolCall) -> M:
    try:
        raw: object = json.loads(call.arguments or "{}")
        if isinstance(raw, dict):
            items = cast(dict[str, object], raw).items()
            raw = {k: v for k, v in items if v is not None}  # strict mode sends nulls
        return model.model_validate(raw)
    except (ValueError, ValidationError) as e:
        raise ValidationFailed(f"Invalid arguments for {call.name}.") from e


def _unknown_ids(kind: ActionKind, payload: dict[str, object], known: set[str]) -> list[str]:
    if kind is not ActionKind.LINEAR_ISSUE_CREATE:
        return []
    ids = [payload.get("team_id"), payload.get("assignee_id"), payload.get("project_id")]
    labels = payload.get("label_ids")
    if isinstance(labels, list):
        ids += cast(list[object], labels)
    return [str(i) for i in ids if i is not None and str(i) not in known]


def _add_names(kind: ActionKind, payload: dict[str, object], names: Mapping[str, str]) -> None:
    """Display names for the ids a lookup returned, so the card says "Engineering"."""
    if kind is not ActionKind.LINEAR_ISSUE_CREATE:
        return
    pairs = (
        ("team_id", "team_name"),
        ("assignee_id", "assignee_name"),
        ("project_id", "project_name"),
    )
    for id_key, name_key in pairs:
        ref = payload.get(id_key)
        if isinstance(ref, str) and ref in names:
            payload[name_key] = names[ref][:120]
    labels = payload.get("label_ids")
    if isinstance(labels, list):
        payload["label_names"] = [names.get(str(x), "")[:120] for x in cast(list[object], labels)]


def _history_message(m: ChatMessage) -> AgentMessage:
    return AgentMessage("assistant" if m.role is Role.ASSISTANT else "user", m.content)


def _evidence(ref: str, c: ScoredChunk) -> dict[str, object]:
    return {
        "ref": ref, "document_id": str(c.document_id), "chunk_id": int(c.chunk_id),
        "title": c.title, "connector": c.connector,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }  # fmt: skip


def _day(d: date | None, zone: tzinfo | None, *, end: bool = False) -> datetime | None:
    if d is None:
        return None
    return datetime.combine(d, dtime.max if end else dtime.min, tzinfo=zone or UTC)


__all__ = ["AgentService", "LiveTool", "ToolOutcome"]
