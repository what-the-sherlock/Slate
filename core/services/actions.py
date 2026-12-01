"""Agent actions (ADR-0046): propose, edit, approve, execute once, verify.

The agent can only call ``propose`` and ``ask``. Everything that reaches a provider
starts with the user's own ``approve`` (or ``retry``), which:

1. checks the action is approvable (proposed, not stale or expired, nothing missing,
   its dependencies done) and the user's connection has the capability;
2. claims it with one compare-and-set on (status, version, payload hash, expiry), so a
   double click, a second tab or a replayed request can't execute it twice;
3. re-checks the targets live (``preflight``): a change marks it stale and writes nothing;
4. writes once with the action's idempotency key and verifies the result by a re-read;
5. on a lost reply records ``unknown`` and queues ``verify_action``, which looks the
   write up by its key instead of resending it.

Success text shown to the user comes from the verified result, never from the model.
Logs carry ids, kinds, statuses and error codes, never payloads.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

import structlog

from core.domain.actions import (
    CAPABILITY,
    PENDING,
    PROPOSAL_TTL,
    PROVIDER,
    Action,
    ActionEvent,
    ActionKind,
    CalendarEventCreate,
    ChoiceOption,
    DiscordMessageSend,
    Event,
    ExecutionResult,
    GmailDraftCreate,
    LinearCommentCreate,
    LinearIssueCreate,
    Payload,
    Plan,
    Preflight,
    Question,
    RiskTier,
    Status,
    TextPrepare,
    apply_changes,
    grounding_flags,
    message_id_for,
    parse_payload,
    payload_hash,
    payload_json,
    required_missing,
    risk_of,
    transition,
    unknown_addresses,
)
from core.domain.auth import Identity
from core.domain.errors import (
    AppError,
    Conflict,
    NeedsCapability,
    NotFound,
    OutcomeUnknown,
    RateLimited,
    ValidationFailed,
)
from core.domain.ids import ChatSessionId, MessageId
from core.domain.signed_tokens import sign, verify
from core.ports.actions import ActionAccess, ActionExecutor, ActionStore, Change, NewAction
from core.ports.jobs import JobQueue
from core.ports.rate_limit import Limit, RateLimiter
from core.ports.system import Clock, IdGenerator

log = structlog.get_logger(__name__)

VERIFY_ACTION = "verify_action"
NOT_FOUND = "This action doesn't exist."
PAYLOAD_RETENTION = timedelta(days=30)
QUESTION_TTL = timedelta(hours=24)
MAX_QUESTION_OPTIONS = 6
MAX_CUSTOM_ANSWER = 500
APPROVE_LIMIT = Limit(budget=30, window=timedelta(minutes=1))
SEND_LIMIT = Limit(budget=10, window=timedelta(hours=1))
CONFIRM_PURPOSE = "action-send"
SEND_WAIT = timedelta(seconds=10)  # the Undo window, enforced here
CONFIRM_TTL = timedelta(minutes=2)
VERIFY_DELAY = timedelta(seconds=30)
STUCK_AFTER = timedelta(minutes=10)  # past any function's limit


@dataclass(frozen=True, slots=True)
class Approval:
    """What the user saw when approving: approval binds to exactly this."""

    action_id: UUID
    version: int
    payload_hash: bytes
    confirmation: str | None = None  # risk "send" only: from ``confirm``, after the wait


@dataclass(frozen=True, slots=True)
class Proposal:
    """What the agent hands over for one action (validated here, never trusted)."""

    kind: str
    payload: Mapping[str, object]
    evidence: Sequence[Mapping[str, object]] = ()
    assumptions: Sequence[str] = ()
    missing: Sequence[str] = ()
    grounds: Sequence[str] = ()  # evidence text, the user's words: for grounding_flags
    trusted_addresses: Sequence[str] = ()  # from the user, headers or a user choice
    preconditions: Mapping[str, object] | None = None
    ordinal: int = 0
    depends_on: Sequence[UUID] = ()
    before: Mapping[str, object] | None = None  # current values, for "old -> new"
    replaces: UUID | None = None  # a waiting proposal this one revises


class LocalExecutor:
    """``text.prepare``: nothing leaves Slate; approving marks it done (copied, used)."""

    kinds = frozenset({ActionKind.TEXT_PREPARE})

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        return ExecutionResult(external_id=str(action.id), summary="Marked as done")

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        return ExecutionResult(external_id=str(action.id), summary="Marked as done")


class ActionService:
    def __init__(
        self,
        store: ActionStore,
        executors: Sequence[ActionExecutor],
        jobs: JobQueue,
        clock: Clock,
        ids: IdGenerator,
        *,
        access: ActionAccess | None = None,
        limiter: RateLimiter | None = None,
        secret: bytes | None = None,
    ) -> None:
        self._secret = secret or secrets.token_bytes(32)
        self._store = store
        self._jobs = jobs
        self._clock = clock
        self._ids = ids
        self._access = access
        self._limiter = limiter
        self._executors: dict[ActionKind, ActionExecutor] = {}
        for ex in executors:
            for kind in ex.kinds:
                self._executors[kind] = ex

    @property
    def kinds(self) -> frozenset[ActionKind]:
        """The kinds this server can execute (the agent may only propose these)."""
        return frozenset(self._executors)

    # ------------------------------------------------------------ agent side

    async def start_plan(
        self,
        identity: Identity,
        *,
        session_id: ChatSessionId | None,
        title: str,
        message_id: MessageId | None = None,
    ) -> Plan:
        return await self._store.create_plan(
            identity.workspace_id, identity.user_id,
            session_id=session_id, message_id=message_id, title=title[:255],
        )  # fmt: skip

    async def attach_message(self, identity: Identity, plan_id: UUID, message: MessageId) -> None:
        await self._store.attach_message(identity.workspace_id, identity.user_id, plan_id, message)

    async def propose(self, identity: Identity, plan_id: UUID, p: Proposal) -> Action:
        """Validate and store a proposal. Raises ValidationFailed for a bad payload."""
        parse_payload(p.kind, p.payload)  # ValidationFailed for an unknown kind or bad fields
        kind = ActionKind(p.kind)
        if kind not in self._executors:
            raise ValidationFailed(f"Slate can't do {kind.value} on this server yet.")
        payload, flags, missing = _screen(kind, p.payload, p.grounds, p.trusted_addresses)
        if p.before:
            flags["before"] = dict(p.before)
        connection_id = await self._connection(identity, kind, flags)
        action_id = self._ids.new_uuid()
        new = NewAction(
            id=action_id,
            plan_id=plan_id,
            workspace_id=identity.workspace_id,
            user_id=identity.user_id,
            kind=kind,
            risk=risk_of(kind, payload),
            payload=payload_json(payload),
            payload_hash=payload_hash(payload),
            idempotency_key=f"act:{action_id}",
            expires_at=self._clock.now() + PROPOSAL_TTL,
            ordinal=p.ordinal,
            depends_on=tuple(p.depends_on),
            evidence=[dict(e) for e in p.evidence][:20],
            assumptions=[a[:300] for a in p.assumptions][:10],
            missing=sorted({m[:60] for m in [*p.missing, *missing] if m})[:10],
            flags=flags,
            connection_id=connection_id,
            preconditions=dict(p.preconditions or {}),
        )
        action = await self._store.add(new)
        if p.replaces is not None:
            await self._supersede(identity, p.replaces)
        log.info("action.proposed", kind=kind.value, risk=new.risk.value)
        return action

    async def _supersede(self, identity: Identity, action_id: UUID) -> None:
        """A revised proposal retires the one it replaces (if it is still waiting)."""
        await self._store.change(
            identity.workspace_id, identity.user_id, action_id,
            Change(event=Event.SUPERSEDE, expect=Status.PROPOSED, to=Status.SUPERSEDED,
                   actor=identity.user_id),
        )  # fmt: skip

    async def answered(self, identity: Identity, question_id: UUID) -> Question:
        """The question a chat message says it answers: yours, and already answered."""
        q = await self._store.question(identity.workspace_id, identity.user_id, question_id)
        if q is None:
            raise NotFound("This question doesn't exist.")
        if q.answered_at is None:
            raise Conflict("Answer the question first.")
        return q

    async def propose_send(self, identity: Identity, draft_action_id: UUID) -> Action:
        """Sending a saved draft (risk ``send``): only ever started by the user from the
        draft's card, never by the model. A separate action, with its own approval, two
        confirmation steps in the UI and an Undo window."""
        draft = await self.get(identity, draft_action_id)
        if draft.kind is not ActionKind.GMAIL_DRAFT_CREATE or draft.status is not Status.SUCCEEDED:
            raise Conflict("Only a draft saved in Gmail can be sent.")
        if ActionKind.GMAIL_DRAFT_SEND not in self._executors:
            raise ValidationFailed("Sending isn't available on this server.")
        siblings = await self._store.plan_actions(
            identity.workspace_id, identity.user_id, draft.plan_id
        )
        for s in siblings:
            if (
                s.kind is ActionKind.GMAIL_DRAFT_SEND
                and str(draft.id) == str((s.payload or {}).get("draft_action_id"))
                and s.status not in (Status.REJECTED, Status.EXPIRED, Status.SUPERSEDED)
            ):
                return s  # one send per draft: asking again shows the same card
        d = draft.typed_payload()
        assert isinstance(d, GmailDraftCreate)
        result = draft.result or {}
        payload = {
            "draft_action_id": str(draft.id), "draft_id": str(result.get("external_id") or ""),
            "message_id": message_id_for(draft.id), "to": d.to, "cc": d.cc, "bcc": d.bcc,
            "subject": d.subject,
        }  # fmt: skip
        return await self.propose(
            identity, draft.plan_id,
            Proposal(
                kind=ActionKind.GMAIL_DRAFT_SEND.value, payload=payload,
                trusted_addresses=[*d.to, *d.cc, *d.bcc], ordinal=draft.ordinal + 1,
                depends_on=[draft.id],
            ),
        )  # fmt: skip

    async def ask(
        self,
        identity: Identity,
        plan_id: UUID,
        prompt: str,
        options: Sequence[ChoiceOption],
        *,
        allow_custom: bool = True,
    ) -> Question:
        clean = prompt.strip()[:500]
        if not clean:
            raise ValidationFailed("A question needs text.")
        opts = tuple(
            ChoiceOption(id=o.id[:40], label=o.label[:200], detail=o.detail[:300])
            for o in options[:MAX_QUESTION_OPTIONS]
            if o.label.strip()
        )
        if not opts and not allow_custom:
            raise ValidationFailed("A question needs options or a free answer.")
        return await self._store.add_question(
            identity.workspace_id, identity.user_id, plan_id,
            prompt=clean, options=opts, allow_custom=allow_custom,
            expires_at=self._clock.now() + QUESTION_TTL,
        )  # fmt: skip

    # ------------------------------------------------------------ user side

    async def get(self, identity: Identity, action_id: UUID) -> Action:
        found = await self._store.get(identity.workspace_id, identity.user_id, action_id)
        if found is None:
            raise NotFound(NOT_FOUND)
        return found

    async def view(self, identity: Identity, actions: Sequence[Action]) -> list[Action]:
        """Actions as the user should see them now: a permission or connection granted
        since the proposal clears its "needs" flag (not stored; approval re-checks it)."""
        cache: dict[str, bool] = {}
        out: list[Action] = []
        for a in actions:
            needs = {"needs_capability", "needs_connection"} & set(a.flags)
            if not needs or a.status is not Status.PROPOSED:
                out.append(a)
                continue
            if a.kind.value not in cache:
                cache[a.kind.value] = await self._usable(identity, a.kind)
            if cache[a.kind.value]:
                a = replace(a, flags={k: v for k, v in a.flags.items() if k not in needs})
            out.append(a)
        return out

    async def _usable(self, identity: Identity, kind: ActionKind) -> bool:
        provider, capability = PROVIDER[kind], CAPABILITY[kind]
        if provider is None or capability is None:
            return True
        if self._access is None:
            return False
        try:
            await self._access.connection_for(
                identity.workspace_id, identity.user_id, provider, capability
            )
        except AppError:
            return False
        return True

    async def events(self, identity: Identity, action_id: UUID) -> list[ActionEvent]:
        await self.get(identity, action_id)
        return await self._store.events(identity.workspace_id, identity.user_id, action_id)

    async def pending(self, identity: Identity, *, limit: int = 50) -> list[Action]:
        found = await self._store.pending(identity.workspace_id, identity.user_id, limit=limit)
        return await self.view(identity, found)

    async def for_session(
        self, identity: Identity, session_id: ChatSessionId
    ) -> tuple[list[Plan], list[Action], list[Question]]:
        plans, actions, questions = await self._store.for_session(
            identity.workspace_id, identity.user_id, session_id
        )
        return plans, await self.view(identity, actions), questions

    async def edit(
        self, identity: Identity, action_id: UUID, version: int, changes: Mapping[str, object]
    ) -> Action:
        """A user edit: a new version, approval voided, flags re-checked. The user's own
        words are trusted, so a flag survives only while its text is still there."""
        action = await self.get(identity, action_id)
        transition(action.status, Event.EDIT)  # Conflict for executing/terminal states
        if action.expires_at <= self._clock.now():
            raise Conflict("This proposal expired. Ask Slate to prepare it again.")
        payload = apply_changes(action.kind, action.typed_payload(), changes)
        text = _text_of(payload)
        old = action.flags
        flags: dict[str, object] = {
            k: v for k, v in old.items() if k not in ("unsupported", "suggested_recipients")
        }
        unsupported = [f for f in _strs(old.get("unsupported")) if f in text]
        chosen = {a.casefold() for a in _addresses(payload)}  # ticked by the user: theirs now
        suggested = [
            a for a in _strs(old.get("suggested_recipients")) if a.casefold() not in chosen
        ]
        if unsupported:
            flags["unsupported"] = unsupported
        if suggested:
            flags["suggested_recipients"] = suggested
        missing = sorted(
            {m for m in action.missing if m not in changes} | set(required_missing(payload))
        )
        changed = await self._store.change(
            identity.workspace_id, identity.user_id, action_id,
            Change(
                event=Event.EDIT, expect=action.status, to=Status.PROPOSED,
                actor=identity.user_id, version=version,
                set={
                    "payload": payload_json(payload), "payload_hash": payload_hash(payload),
                    "version": version + 1, "missing": missing, "flags": flags,
                    "risk": risk_of(action.kind, payload).value, "stale": False,
                    "stale_reason": None, "error_code": None, "error": None,
                },
                detail={"fields": sorted(changes)[:20]},
            ),
        )  # fmt: skip
        if changed is None:
            raise Conflict("This proposal changed in another window. Review it again.")
        return changed

    async def reject(self, identity: Identity, action_id: UUID) -> Action:
        action = await self.get(identity, action_id)
        to = transition(action.status, Event.REJECT)
        changed = await self._store.change(
            identity.workspace_id, identity.user_id, action_id,
            Change(event=Event.REJECT, expect=action.status, to=to, actor=identity.user_id),
        )  # fmt: skip
        return changed or await self.get(identity, action_id)

    async def confirm(self, identity: Identity, approval: Approval) -> tuple[str, int]:
        """The second step of a send: a token for exactly this version, usable only after
        ``SEND_WAIT`` (the Undo window) and for two minutes. Returns it with the wait."""
        action = await self.get(identity, approval.action_id)
        now = self._clock.now()
        reason = action.approvable(now)
        draft = action.kind is ActionKind.GMAIL_DRAFT_CREATE  # "approve and send"
        saved = draft and action.status is Status.SUCCEEDED
        if action.status is not Status.FAILED and not saved and reason is not None:
            raise Conflict(f"This can't be approved: {reason}")
        if action.risk is not RiskTier.SEND and not draft:
            raise Conflict("Only sending needs this step.")
        if action.version != approval.version or action.payload_hash != approval.payload_hash:
            raise Conflict("This proposal changed. Review it again before sending.")
        ready = now + SEND_WAIT
        token = sign(
            {**_confirm_claims(identity, action), "nbf": int(ready.timestamp())},
            secret=self._secret, purpose=CONFIRM_PURPOSE, expires_at=ready + CONFIRM_TTL,
        )  # fmt: skip
        return token, int(SEND_WAIT.total_seconds())

    async def approve_and_send(
        self, identity: Identity, approval: Approval
    ) -> tuple[Action, Action | None]:
        """Save this draft (unless it is saved already), then send that saved draft: two
        recorded actions, each claimed once. Needs the confirmation of ``confirm`` for
        exactly this version. If saving works and sending doesn't, the draft stays saved
        and only the send can be tried again."""
        draft = await self.get(identity, approval.action_id)
        if draft.kind is not ActionKind.GMAIL_DRAFT_CREATE:
            raise Conflict("Only an email draft can be approved and sent.")
        if draft.version != approval.version or draft.payload_hash != approval.payload_hash:
            raise Conflict("This proposal changed. Review it again before sending.")
        self._check_token(identity, draft, approval.confirmation)
        draft = await self.approve(
            identity, Approval(draft.id, approval.version, approval.payload_hash)
        )
        if draft.status is not Status.SUCCEEDED:
            return draft, None
        send = await self.propose_send(identity, draft.id)
        if send.status is Status.PROPOSED:
            send = await self._approve(
                identity, Approval(send.id, send.version, send.payload_hash), confirmed=True
            )
        return draft, send

    def _check_confirmed(self, identity: Identity, action: Action, token: str | None) -> None:
        if action.risk is RiskTier.SEND:
            self._check_token(identity, action, token)

    def _check_token(self, identity: Identity, action: Action, token: str | None) -> None:
        now = self._clock.now()
        try:
            claims = verify(token or "", secret=self._secret, purpose=CONFIRM_PURPOSE, now=now)
        except ValidationFailed as e:
            raise Conflict("Confirm sending again: the confirmation expired.") from e
        nbf = claims.pop("nbf", None)
        if claims != _confirm_claims(identity, action):
            raise Conflict("Confirm sending again: this changed.")
        if not isinstance(nbf, int) or now.timestamp() < nbf:
            raise Conflict("The Undo time isn't over yet.")

    async def approve(self, identity: Identity, approval: Approval) -> Action:
        """Execute exactly what the user saw, once. Returns the action's final state."""
        return await self._approve(identity, approval, confirmed=False)

    async def _approve(self, identity: Identity, approval: Approval, *, confirmed: bool) -> Action:
        action = await self.get(identity, approval.action_id)
        if action.status in (Status.EXECUTING, Status.SUCCEEDED, Status.UNKNOWN):
            return action  # a double click: report, never run twice
        now = self._clock.now()
        reason = action.approvable(now)
        if reason is not None:
            raise Conflict(f"This can't be approved: {reason}")
        if action.version != approval.version or action.payload_hash != approval.payload_hash:
            raise Conflict("This proposal changed. Review it again before approving.")
        if not confirmed:
            self._check_confirmed(identity, action, approval.confirmation)
        await self._check_dependencies(identity, action)
        await self._spend(identity, action)
        connection_id, token = await self._token(identity, action)
        claimed = await self._store.change(
            identity.workspace_id, identity.user_id, action.id,
            Change(
                event=Event.CLAIM, expect=Status.PROPOSED, to=Status.EXECUTING,
                actor=identity.user_id, version=approval.version,
                payload_hash=approval.payload_hash, unexpired_at=now, not_stale=True,
                set={
                    "approved_hash": approval.payload_hash,
                    "approved_version": approval.version, "approved_at": now,
                    "attempts": action.attempts + 1, "connection_id": connection_id,
                },
            ),
        )  # fmt: skip
        if claimed is None:
            return await self.get(identity, action.id)  # someone else got there first
        return await self._run(identity, claimed, token)

    async def retry(
        self, identity: Identity, action_id: UUID, confirmation: str | None = None
    ) -> Action:
        """Run a failed action again with the same idempotency key. Failed means the
        provider refused it or verification proved it wasn't applied, so this can't
        duplicate it."""
        action = await self.get(identity, action_id)
        transition(action.status, Event.RETRY)
        self._check_confirmed(identity, action, confirmation)
        await self._check_dependencies(identity, action)
        await self._spend(identity, action)
        connection_id, token = await self._token(identity, action)
        claimed = await self._store.change(
            identity.workspace_id, identity.user_id, action.id,
            Change(
                event=Event.RETRY, expect=Status.FAILED, to=Status.EXECUTING,
                actor=identity.user_id, payload_hash=action.payload_hash,
                set={"attempts": action.attempts + 1, "connection_id": connection_id,
                     "error_code": None, "error": None},
            ),
        )  # fmt: skip
        if claimed is None:
            return await self.get(identity, action.id)
        return await self._run(identity, claimed, token)

    async def approve_plan(self, identity: Identity, approvals: Sequence[Approval]) -> list[Action]:
        """Approve all: each step is its own approval (its own hash), run in order, and
        the run stops at the first step that doesn't succeed. Later steps stay proposed."""
        results: list[Action] = []
        for approval in approvals:
            try:
                done = await self.approve(identity, approval)
            except AppError as e:
                log.info("action.plan_stopped", error=e.code)
                break
            results.append(done)
            if done.status is not Status.SUCCEEDED:
                break
        return results

    async def cancel_plan(self, identity: Identity, plan_id: UUID) -> list[Action]:
        actions = await self._store.plan_actions(identity.workspace_id, identity.user_id, plan_id)
        if (
            not actions
            and await self._store.plan(identity.workspace_id, identity.user_id, plan_id) is None
        ):
            raise NotFound("This plan doesn't exist.")
        out: list[Action] = []
        for a in actions:
            out.append(
                await self.reject(identity, a.id)
                if a.status in (Status.PROPOSED, Status.FAILED)
                else a
            )
        return out

    async def plan_actions(self, identity: Identity, plan_id: UUID) -> list[Action]:
        return await self._store.plan_actions(identity.workspace_id, identity.user_id, plan_id)

    async def answer(
        self, identity: Identity, question_id: UUID, choice_ids: Sequence[str], custom: str | None
    ) -> Question:
        q = await self._store.question(identity.workspace_id, identity.user_id, question_id)
        if q is None:
            raise NotFound("This question doesn't exist.")
        valid = {o.id for o in q.options}
        chosen = [c for c in choice_ids if c in valid]
        if len(chosen) != len(choice_ids):
            raise ValidationFailed("Pick one of the offered answers.")
        text = (custom or "").strip()[:MAX_CUSTOM_ANSWER]
        if text and not q.allow_custom:
            raise ValidationFailed("This question takes one of the offered answers.")
        answer: dict[str, object] = {"choices": chosen, "custom": text or None}
        if not chosen and not text:
            answer["skipped"] = True
        saved = await self._store.answer_question(
            identity.workspace_id, identity.user_id, question_id, answer, self._clock.now()
        )
        if saved is None:
            raise Conflict("This question was already answered or expired.")
        return saved

    # ------------------------------------------------------------ worker side

    async def verify(self, action_id: UUID) -> Action | None:
        """``verify_action`` job: settle an unknown outcome by looking the write up by its
        idempotency key. Raises (so the job retries) while the provider can't be reached."""
        action = await self._store.by_id(action_id)
        if action is None or action.status is not Status.UNKNOWN:
            return action
        executor = self._executors[action.kind]
        token = await self._worker_token(action)
        found = await executor.find(token, action)
        ws, user = action.workspace_id, action.user_id
        if found is not None:
            change = Change(
                event=Event.VERIFIED_FOUND, expect=Status.UNKNOWN, to=Status.SUCCEEDED,
                actor=None, set={"result": found.as_json(), "executed_at": self._clock.now(),
                                 "error_code": None, "error": None},
            )  # fmt: skip
        else:
            change = Change(
                event=Event.VERIFIED_MISSING, expect=Status.UNKNOWN, to=Status.FAILED,
                actor=None, set={"error_code": "not-applied",
                                 "error": "It wasn't applied. You can try again."},
            )  # fmt: skip
        log.info("action.verified", kind=action.kind.value, found=found is not None)
        return await self._store.change(ws, user, action.id, change)

    # ------------------------------------------------------------ internals

    async def _run(self, identity: Identity, action: Action, token: str | None) -> Action:
        executor = self._executors[action.kind]
        ws, user = identity.workspace_id, identity.user_id

        async def move(event: Event, to: Status, **fields: object) -> Action:
            moved = await self._store.change(
                ws, user, action.id,
                Change(event=event, expect=Status.EXECUTING, to=to, actor=user, set=fields,
                       detail={"error": fields.get("error_code")} if "error_code" in fields
                       else {}),
            )  # fmt: skip
            return moved or await self.get(identity, action.id)

        earlier: ExecutionResult | None = None
        check = Preflight.passed()
        try:
            # A retry first looks for the earlier write: it must not be applied twice, nor
            # be judged stale because of its own effect (a new event makes its slot busy).
            if action.attempts > 1:
                earlier = await executor.find(token, action)
            if earlier is None:
                check = await executor.preflight(token, action)
        except AppError as e:
            return await move(Event.FAIL, Status.FAILED, error_code=e.code, error=e.detail[:500])
        except Exception as e:  # nothing was written yet
            log.warning("action.preflight_crashed", error=type(e).__name__)
            return await move(
                Event.FAIL, Status.FAILED, error_code="internal",
                error="Slate couldn't check this first. Nothing was changed.",
            )  # fmt: skip
        if not check.ok:
            return await move(
                Event.PREFLIGHT_FAILED, Status.PROPOSED, stale=True,
                stale_reason=(check.reason or "Something changed.")[:300],
            )  # fmt: skip
        try:
            result = earlier or await executor.execute(token, action)
        except OutcomeUnknown as e:
            await self._queue_verify(action)
            return await move(Event.LOSE, Status.UNKNOWN, error_code=e.code, error=e.detail[:500])
        except AppError as e:
            log.info("action.failed", kind=action.kind.value, error=e.code)
            return await move(Event.FAIL, Status.FAILED, error_code=e.code, error=e.detail[:500])
        except Exception as e:  # a crash after sending: the write may have happened
            log.warning("action.crashed", kind=action.kind.value, error=type(e).__name__)
            await self._queue_verify(action)
            return await move(
                Event.LOSE, Status.UNKNOWN, error_code="outcome-unknown",
                error="Slate couldn't confirm the result. Checking again shortly.",
            )  # fmt: skip
        log.info("action.succeeded", kind=action.kind.value)
        return await move(
            Event.SUCCEED, Status.SUCCEEDED, result=result.as_json(), executed_at=self._clock.now()
        )

    async def _queue_verify(self, action: Action) -> None:
        await self._jobs.enqueue(
            action.workspace_id, VERIFY_ACTION, {"action_id": str(action.id)},
            f"{VERIFY_ACTION}:{action.id}:{action.attempts}",
            run_after=self._clock.now() + VERIFY_DELAY, max_attempts=6,
        )  # fmt: skip

    async def _check_dependencies(self, identity: Identity, action: Action) -> None:
        if not action.depends_on:
            return
        siblings = await self._store.plan_actions(
            identity.workspace_id, identity.user_id, action.plan_id
        )
        status = {a.id: a.status for a in siblings}
        if any(status.get(d) is not Status.SUCCEEDED for d in action.depends_on):
            raise Conflict("An earlier step has to finish first.")

    async def _spend(self, identity: Identity, action: Action) -> None:
        if self._limiter is None:
            return
        if not await self._limiter.try_spend(f"act:{identity.user_id}", 1, APPROVE_LIMIT):
            raise RateLimited("You're approving quickly. Wait a moment.", retry_after_s=60)
        if action.risk is RiskTier.SEND and not await self._limiter.try_spend(
            f"act-send:{identity.user_id}", 1, SEND_LIMIT
        ):
            raise RateLimited("You've sent a lot this hour. Try again later.", retry_after_s=3600)

    async def _token(self, identity: Identity, action: Action) -> tuple[UUID | None, str | None]:
        provider, capability = PROVIDER[action.kind], CAPABILITY[action.kind]
        if provider is None or capability is None:
            return None, None
        if self._access is None:
            raise NeedsCapability(
                "Connections aren't configured on this server.",
                connector=provider, capability=capability,
            )  # fmt: skip
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, provider, capability
        )
        return cid, await self._access.access_token(cid)

    async def _worker_token(self, action: Action) -> str | None:
        if PROVIDER[action.kind] is None:
            return None
        if self._access is None or action.connection_id is None:
            raise NotFound("The connection behind this action is gone.")
        return await self._access.access_token(action.connection_id)

    async def _connection(
        self, identity: Identity, kind: ActionKind, flags: dict[str, object]
    ) -> UUID | None:
        """The connection to use, if it already has the capability. A missing capability
        is not an error at propose time: the card asks the user to grant it."""
        provider, capability = PROVIDER[kind], CAPABILITY[kind]
        if provider is None or capability is None:
            return None
        if self._access is None:
            flags["needs_capability"] = {"provider": provider, "capability": capability}
            return None
        try:
            return await self._access.connection_for(
                identity.workspace_id, identity.user_id, provider, capability
            )
        except NeedsCapability:
            flags["needs_capability"] = {"provider": provider, "capability": capability}
        except NotFound:
            flags["needs_connection"] = {"provider": provider}
        except AppError as e:
            flags["needs_connection"] = {"provider": provider, "reason": e.code}
        return None


async def handle_verify(service: ActionService, payload: Mapping[str, object]) -> None:
    """The ``verify_action`` job. Raises while the provider can't answer, so the job
    retries with backoff; a bad payload is dropped (logged, not retried)."""
    try:
        action_id = UUID(str(payload.get("action_id")))
    except ValueError:
        log.warning("action.verify_bad_payload")
        return
    await service.verify(action_id)


async def recover_stuck(store: ActionStore, jobs: JobQueue, clock: Clock) -> int:
    """Actions left executing by a killed function become unknown and get verified."""
    stuck = await store.mark_stuck(clock.now() - STUCK_AFTER)
    for a in stuck:
        await jobs.enqueue(
            a.workspace_id, VERIFY_ACTION, {"action_id": str(a.id)},
            f"{VERIFY_ACTION}:{a.id}:{a.attempts}", max_attempts=6,
        )  # fmt: skip
    return len(stuck)


async def housekeep_actions(store: ActionStore, clock: Clock) -> tuple[int, int]:
    """Hourly: expire stale proposals; clear old payloads (results and hashes stay)."""
    now = clock.now()
    return await store.expire_due(now), await store.clear_payloads(now - PAYLOAD_RETENTION)


# ---------------------------------------------------------------- helpers


def _confirm_claims(identity: Identity, action: Action) -> dict[str, object]:
    return {
        "a": str(action.id), "u": str(identity.user_id), "w": str(identity.workspace_id),
        "v": action.version, "h": action.payload_hash.hex(),
    }  # fmt: skip


def _text_of(payload: Payload) -> str:
    match payload:
        case TextPrepare():
            return f"{payload.title}\n{payload.body}"
        case LinearIssueCreate():
            return f"{payload.title}\n{payload.description}"
        case GmailDraftCreate():
            return f"{payload.subject}\n{payload.body}"
        case CalendarEventCreate():
            return f"{payload.title}\n{payload.description}\n{payload.location}"
        case LinearCommentCreate():
            return payload.body
        case DiscordMessageSend():
            return payload.content
        case _:
            return ""


def _addresses(payload: Payload) -> list[str]:
    if isinstance(payload, GmailDraftCreate):
        return [*payload.to, *payload.cc, *payload.bcc]
    if isinstance(payload, CalendarEventCreate):
        return list(payload.attendees)
    return []


def _screen(
    kind: ActionKind,
    raw: Mapping[str, object],
    grounds: Sequence[str],
    trusted: Sequence[str],
) -> tuple[Payload, dict[str, object], list[str]]:
    """Validate a proposal and take out what the user must vouch for. Recipients that came
    from nowhere trusted (the user's words, the thread's own headers, a user choice) are
    removed from the payload and offered unticked as ``suggested_recipients``: a target
    found only in document text could be an injection (ADR-0046 §5). Facts found in no
    ground are flagged ``unsupported`` (shown, never removed)."""
    data = dict(raw)
    flags: dict[str, object] = {}
    missing: list[str] = []
    fields = {
        ActionKind.GMAIL_DRAFT_CREATE: ("to", "cc", "bcc"),
        ActionKind.CALENDAR_EVENT_CREATE: ("attendees",),
    }.get(kind, ())
    suggested: list[str] = []
    for name in fields:
        values = [str(v) for v in _strs(data.get(name))]
        unknown = set(unknown_addresses(values, trusted))
        suggested += [v for v in values if v in unknown]
        data[name] = [v for v in values if v not in unknown]
    if suggested:
        flags["suggested_recipients"] = sorted(set(suggested))
    payload = parse_payload(kind, data)
    missing += required_missing(payload)
    text = _text_of(payload)
    if text and grounds:
        unsupported = grounding_flags(text, grounds)
        if unsupported:
            flags["unsupported"] = unsupported
    return payload, flags, missing


def _strs(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


__all__ = [
    "PENDING",
    "VERIFY_ACTION",
    "ActionService",
    "Approval",
    "LocalExecutor",
    "Proposal",
    "handle_verify",
    "housekeep_actions",
    "recover_stuck",
]
