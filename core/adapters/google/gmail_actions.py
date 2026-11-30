"""Gmail drafts and sending for agent actions (ADR-0046). Scope: ``gmail.compose``.

* ``GmailThreads.headers`` reads a thread's live headers (``format=metadata``): who a reply
  goes to comes from Reply-To / From / To / Cc headers, never from message text.
* ``GmailDraftExecutor`` saves a reply **in its thread** (``threadId``, In-Reply-To,
  References) with our own ``Message-ID: <slate-{action id}@...>``. The write is sent once;
  a lost reply is looked up with ``rfc822msgid:``. Before saving, the thread is re-read:
  a message that arrived since the draft was written marks it stale (nothing is saved).
* ``GmailSendExecutor`` sends a draft Slate saved, only after the user's separate
  approval. It first checks Sent for that Message-ID, so it can never send twice.

Only gmail.googleapis.com is called. Logs carry statuses, never addresses or text.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import getaddresses
from typing import Any, cast

import httpx

from core.adapters.oauth.api import ProviderApi
from core.adapters.oauth.jsonutil import obj, objs, text
from core.domain.actions import (
    Action,
    ActionKind,
    ExecutionResult,
    GmailDraftCreate,
    GmailDraftSend,
    Preflight,
    ThreadHeaders,
    message_id_for,
)
from core.domain.auth import Identity
from core.domain.errors import (
    AppError,
    ConnectorError,
    NeedsCapability,
    OutcomeUnknown,
    ValidationFailed,
)
from core.ports.actions import ActionAccess

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
HOSTS = frozenset({"gmail.googleapis.com"})
_WANTED = ("Message-ID", "References", "From", "Reply-To", "To", "Cc", "Subject")


def _s(raw: object) -> str:
    return text(raw) or ""


def _api(client: httpx.AsyncClient | None) -> ProviderApi:
    return ProviderApi("Gmail", HOSTS, client)


class GmailReplyContext:
    """The agent's view of a thread it may reply to (``ReplyContext`` port): the user's
    own Gmail connection, read-only."""

    def __init__(self, access: ActionAccess, threads: GmailThreads | None = None) -> None:
        self._access = access
        self._threads = threads or GmailThreads()

    async def headers(self, identity: Identity, thread_id: str) -> ThreadHeaders | None:
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, "gmail", "read"
        )
        return await self._threads.headers(await self._access.access_token(cid), thread_id)


class GmailThreads:
    """Live thread headers for replies (read-only: works with ``gmail.readonly``)."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._api = _api(client)

    async def headers(self, token: str, thread_id: str) -> ThreadHeaders | None:
        _check_id(thread_id)
        me = _s(obj(await self._api.get(token, f"{BASE}/profile")).get("emailAddress")).lower()
        raw = await self._api.get(
            token, f"{BASE}/threads/{thread_id}",
            params=[("format", "metadata"), *(("metadataHeaders", h) for h in _WANTED)],
            allow_404=True,
        )  # fmt: skip
        if raw is None:
            return None
        messages = [m for m in objs(obj(raw).get("messages")) if "DRAFT" not in _labels(m)]
        if not messages:
            return None
        return thread_headers(thread_id, [_header_map(m) for m in messages], me)


def thread_headers(thread_id: str, messages: Sequence[Mapping[str, str]], me: str) -> ThreadHeaders:
    """Pure: the reply context from a thread's messages (oldest first) and the user's address."""
    last = messages[-1]
    inbound = next((m for m in reversed(messages) if _addr(m.get("from", "")) != {me}), None)
    if inbound is not None:
        to = _addrs(inbound.get("reply-to") or inbound.get("from", ""))
        cc = _addrs(f"{inbound.get('to', '')},{inbound.get('cc', '')}")
    else:  # only the user wrote: follow up to the same people
        to = _addrs(last.get("to", ""))
        cc = _addrs(last.get("cc", ""))
    everyone: set[str] = set()
    for m in messages:
        for key in ("from", "to", "cc", "reply-to"):
            everyone |= set(_addrs(m.get(key, "")))
    refs = [*last.get("references", "").split()]
    last_id = last.get("message-id", "").strip()
    if last_id and last_id not in refs:
        refs.append(last_id)
    return ThreadHeaders(
        thread_id=thread_id,
        subject=next((m["subject"] for m in messages if m.get("subject")), ""),
        last_message_id=last_id,
        references=tuple(refs[-20:]),
        reply_to=tuple(a for a in to if a != me),
        cc=tuple(a for a in cc if a != me and a not in to),
        participants=tuple(sorted(everyone - {me})),
        message_count=len(messages),
    )


class GmailDraftExecutor:
    kinds = frozenset({ActionKind.GMAIL_DRAFT_CREATE})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._api = _api(client)
        self._threads = GmailThreads(client)

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        p = _draft(action)
        assert token is not None  # reason: Gmail actions always resolve a connection
        if not p.thread_id:
            return Preflight.passed()
        now = await self._threads.headers(token, p.thread_id)
        if now is None:
            return Preflight.stale("That email thread is gone from Gmail.")
        expected = str(action.preconditions.get("last_message_id") or "")
        if expected and now.last_message_id != expected:
            before = int(str(action.preconditions.get("message_count") or 0) or 0)
            new = max(1, now.message_count - before)
            word = "message" if new == 1 else "messages"
            return Preflight.stale(
                f"{new} new {word} arrived in this thread since the draft was written. "
                "Re-draft it so the reply answers them."
            )
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        p = _draft(action)
        assert token is not None
        raw = build_mime(p, message_id_for(action.id))
        message: dict[str, Any] = {"raw": raw}
        if p.thread_id:
            message["threadId"] = p.thread_id
        try:
            created = obj(
                await self._api.post(token, f"{BASE}/drafts", json={"message": message},
                                     idempotent=False)
            )  # fmt: skip
        except ConnectorError as e:
            if "insufficient" in e.detail.lower() or "permission" in e.detail.lower():
                raise _needs() from e
            raise
        draft_id = _s(created.get("id"))
        if not draft_id:
            raise OutcomeUnknown("Gmail didn't confirm the draft.")
        try:
            check = await self._api.get(token, f"{BASE}/drafts/{draft_id}", allow_404=True)
        except AppError as e:  # already written: never report it as a refusal
            raise OutcomeUnknown("Gmail hasn't confirmed the draft yet.") from e
        if check is None:
            raise OutcomeUnknown("Gmail hasn't confirmed the draft yet.")
        return _draft_result(draft_id, _s(obj(obj(check).get("message")).get("id")))

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        q = f"rfc822msgid:{message_id_for(action.id)}"
        listing = obj(await self._api.get(token, f"{BASE}/drafts", params={"q": q}))
        first = next(iter(objs(listing.get("drafts"))), None)
        if first is None:
            return None
        return _draft_result(_s(first.get("id")), _s(obj(first.get("message")).get("id")))


class GmailSendExecutor:
    kinds = frozenset({ActionKind.GMAIL_DRAFT_SEND})

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._api = _api(client)

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        p = _send(action)
        assert token is not None
        if await self._sent(token, p) is not None:
            return Preflight.passed()  # already sent: execute reports it, never resends
        draft = await self._api.get(token, f"{BASE}/drafts/{_checked(p.draft_id)}", allow_404=True)
        if draft is None:
            return Preflight.stale("The draft was deleted in Gmail. Save a new one first.")
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        p = _send(action)
        assert token is not None
        already = await self._sent(token, p)
        if already is not None:
            return already
        try:
            sent = obj(
                await self._api.post(token, f"{BASE}/drafts/send", json={"id": p.draft_id},
                                     idempotent=False)
            )  # fmt: skip
        except ConnectorError as e:
            if "insufficient" in e.detail.lower() or "permission" in e.detail.lower():
                raise _needs() from e
            raise
        msg_id = _s(sent.get("id"))
        if not msg_id or "SENT" not in _labels(sent):
            try:
                found = await self._sent(token, p)
            except AppError as e:
                raise OutcomeUnknown("Gmail didn't confirm the email was sent.") from e
            if found is None:
                raise OutcomeUnknown("Gmail didn't confirm the email was sent.")
            return found
        return _sent_result(msg_id)

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        return await self._sent(token, _send(action))

    async def _sent(self, token: str, p: GmailDraftSend) -> ExecutionResult | None:
        q = f"in:sent rfc822msgid:{p.message_id}"
        listing = obj(await self._api.get(token, f"{BASE}/messages", params={"q": q}))
        first = next(iter(objs(listing.get("messages"))), None)
        return _sent_result(_s(first.get("id"))) if first else None


# ---------------------------------------------------------------- helpers


def build_mime(p: GmailDraftCreate, message_id: str) -> str:
    """The draft as base64url RFC 2822. Every header value was validated (one line,
    addresses only), so nothing in it can add a header."""
    m = EmailMessage(policy=SMTP)
    m["To"] = ", ".join(p.to)
    if p.cc:
        m["Cc"] = ", ".join(p.cc)
    if p.bcc:
        m["Bcc"] = ", ".join(p.bcc)
    m["Subject"] = p.subject
    m["Message-ID"] = message_id
    if p.in_reply_to:
        m["In-Reply-To"] = p.in_reply_to
    if p.references:
        m["References"] = " ".join(p.references)
    m.set_content(p.body)
    return base64.urlsafe_b64encode(m.as_bytes()).decode("ascii").rstrip("=")


def _draft_result(draft_id: str, message_id: str) -> ExecutionResult:
    url = f"https://mail.google.com/mail/u/0/#drafts?compose={message_id}" if message_id else None
    return ExecutionResult(external_id=draft_id, url=url, summary="Draft saved in Gmail")


def _sent_result(message_id: str) -> ExecutionResult:
    return ExecutionResult(
        external_id=message_id, url=f"https://mail.google.com/mail/u/0/#sent/{message_id}",
        summary="Sent from your Gmail",
    )  # fmt: skip


def _needs() -> NeedsCapability:
    return NeedsCapability(
        "Gmail hasn't allowed Slate to save drafts yet.", connector="gmail", capability="draft"
    )


def _labels(m: Mapping[str, Any]) -> set[str]:
    raw: object = m.get("labelIds")
    return {str(x) for x in cast(list[object], raw)} if isinstance(raw, list) else set()


def _header_map(m: Mapping[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in objs(obj(m.get("payload")).get("headers")):
        name = _s(h.get("name")).lower()
        if name and name not in out:
            out[name] = _s(h.get("value"))
    return out


def _addrs(value: str) -> list[str]:
    seen: list[str] = []
    for _, addr in getaddresses([value]):
        a = addr.strip().lower()
        if "@" in a and a not in seen:
            seen.append(a)
    return seen


def _addr(value: str) -> set[str]:
    return set(_addrs(value))


def _check_id(raw: str) -> None:
    if not raw or len(raw) > 64 or not raw.isalnum():
        raise ValidationFailed("That isn't a Gmail thread.")


def _checked(raw: str) -> str:
    if not raw or len(raw) > 64 or not all(c.isalnum() or c in "-_" for c in raw):
        raise ValidationFailed("That isn't a Gmail draft.")
    return raw


def _draft(action: Action) -> GmailDraftCreate:
    p = action.typed_payload()
    if not isinstance(p, GmailDraftCreate):
        raise ValidationFailed("This isn't an email draft.")
    return p


def _send(action: Action) -> GmailDraftSend:
    p = action.typed_payload()
    if not isinstance(p, GmailDraftSend):
        raise ValidationFailed("This isn't an email to send.")
    return p
