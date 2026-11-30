from __future__ import annotations

import base64
import email
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest

from core.adapters.google.gmail_actions import (
    GmailDraftExecutor,
    GmailSendExecutor,
    build_mime,
    thread_headers,
)
from core.domain.actions import (
    Action,
    ActionKind,
    GmailDraftCreate,
    RiskTier,
    Status,
    message_id_for,
    parse_payload,
    payload_hash,
    reply_subject,
    thread_id_from_uri,
)
from core.domain.errors import OutcomeUnknown
from core.domain.ids import UserId, WorkspaceId

ME = "me@x.io"
JOHN = [
    {"message-id": "<a@acme>", "from": "John Smith <john@acme.io>", "to": ME,
     "cc": "Priya <priya@acme.io>", "subject": "CRM timeline"},
    {"message-id": "<b@x>", "from": f"Me <{ME}>", "to": "john@acme.io", "references": "<a@acme>"},
    {"message-id": "<c@acme>", "from": "John Smith <john@acme.io>", "reply-to": "pm@acme.io",
     "to": ME, "references": "<a@acme> <b@x>"},
]  # fmt: skip


def test_gmail_reply_goes_to_the_last_inbound_reply_to_and_threads_correctly() -> None:
    h = thread_headers("t1", JOHN, ME)
    assert h.reply_to == ("pm@acme.io",)
    assert h.last_message_id == "<c@acme>"
    assert h.references == ("<a@acme>", "<b@x>", "<c@acme>")
    assert h.subject == "CRM timeline"
    assert h.message_count == 3
    assert ME not in h.participants
    assert set(h.participants) == {"john@acme.io", "pm@acme.io", "priya@acme.io"}


def test_gmail_follow_up_when_only_the_user_wrote() -> None:
    h = thread_headers("t1", [{"message-id": "<x@x>", "from": ME, "to": "john@acme.io"}], ME)
    assert h.reply_to == ("john@acme.io",)


def test_gmail_reply_subject_and_thread_links() -> None:
    assert reply_subject("CRM timeline") == "Re: CRM timeline"
    assert reply_subject("RE: x") == "RE: x"
    assert thread_id_from_uri("https://mail.google.com/mail/u/0/#all/18c2abc") == "18c2abc"
    assert thread_id_from_uri("mail:thread:abc") is None
    assert thread_id_from_uri("https://mail.google.com/mail/u/0/#all/../x") is None


def draft_payload(**over: object) -> GmailDraftCreate:
    raw = {"thread_id": "t1", "to": ["pm@acme.io"], "subject": "Re: CRM timeline",
           "body": "We agree with the timeline but need one more week.",
           "in_reply_to": "<c@acme>", "references": ["<a@acme>", "<c@acme>"], **over}  # fmt: skip
    p = parse_payload(ActionKind.GMAIL_DRAFT_CREATE, raw)
    assert isinstance(p, GmailDraftCreate)
    return p


def test_gmail_mime_threads_the_reply_and_carries_our_message_id() -> None:
    raw = build_mime(draft_payload(), "<slate-1@actions.slate.invalid>")
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert msg["To"] == "pm@acme.io"
    assert msg["In-Reply-To"] == "<c@acme>"
    assert msg["References"] == "<a@acme> <c@acme>"
    assert msg["Message-ID"] == "<slate-1@actions.slate.invalid>"
    assert "Bcc" not in msg


def action(
    kind: ActionKind, payload: dict[str, Any], pre: dict[str, object] | None = None
) -> Action:
    p = parse_payload(kind, payload)
    now = datetime.now(UTC)
    return Action(
        id=uuid4(), plan_id=uuid4(), workspace_id=WorkspaceId(uuid4()), user_id=UserId(uuid4()),
        kind=kind, risk=RiskTier.WRITE, status=Status.EXECUTING, stale=False,
        stale_reason=None, ordinal=0, depends_on=(), payload=p.model_dump(mode="json"),
        payload_hash=payload_hash(p), version=1, evidence=[], assumptions=[], missing=[],
        flags={}, connection_id=uuid4(), preconditions=pre or {}, idempotency_key="k",
        result=None, error_code=None, error=None, attempts=1,
        expires_at=now + timedelta(hours=1), approved_hash=None, approved_version=None,
        approved_at=now, executed_at=None, created_at=now, updated_at=now,
    )  # fmt: skip


def gmail(
    route: Callable[[httpx.Request], httpx.Response],
) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return route(r)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), seen


def thread_reply(count: int) -> dict[str, Any]:
    msgs = [{"labelIds": ["INBOX"], "payload": {"headers": [
        {"name": k.title(), "value": v} for k, v in m.items()]}} for m in JOHN[:count]]  # fmt: skip
    return {"messages": msgs}


def router(
    **routes: Callable[[httpx.Request], httpx.Response],
) -> Callable[[httpx.Request], httpx.Response]:
    def route(r: httpx.Request) -> httpx.Response:
        path = r.url.path
        if path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": ME})
        for key, fn in routes.items():
            if path.endswith(key.replace("__", "/")):
                return fn(r)
        return httpx.Response(404, json={})

    return route


async def test_gmail_draft_is_saved_in_its_thread_once_and_verified() -> None:
    a = action(ActionKind.GMAIL_DRAFT_CREATE, draft_payload().model_dump(mode="json"))
    client, seen = gmail(router(
        drafts=lambda _r: httpx.Response(200, json={"id": "r1", "message": {"id": "m1"}}),
        drafts__r1=lambda _r: httpx.Response(200, json={"id": "r1", "message": {"id": "m1"}}),
    ))  # fmt: skip
    result = await GmailDraftExecutor(client).execute("t", a)
    body = json.loads(seen[0].content)
    assert body["message"]["threadId"] == "t1"
    raw = body["message"]["raw"]
    assert message_id_for(a.id).encode() in base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    assert result.external_id == "r1"
    assert result.summary == "Draft saved in Gmail"


async def test_gmail_draft_write_is_sent_once_and_a_lost_reply_is_found_by_message_id() -> None:
    a = action(ActionKind.GMAIL_DRAFT_CREATE, draft_payload().model_dump(mode="json"))
    client, seen = gmail(lambda _r: httpx.Response(503))
    with pytest.raises(OutcomeUnknown):
        await GmailDraftExecutor(client).execute("t", a)
    assert len(seen) == 1
    found, asked = gmail(router(drafts=lambda _r: httpx.Response(200, json={
        "drafts": [{"id": "r9", "message": {"id": "m9"}}]})))  # fmt: skip
    result = await GmailDraftExecutor(found).find("t", a)
    assert result is not None
    assert result.external_id == "r9"
    assert asked[-1].url.params["q"] == f"rfc822msgid:{message_id_for(a.id)}"


async def test_gmail_draft_is_stale_when_new_messages_arrived() -> None:
    pre = {"last_message_id": "<b@x>", "message_count": 2}
    a = action(ActionKind.GMAIL_DRAFT_CREATE, draft_payload().model_dump(mode="json"), pre)
    client, _ = gmail(router(threads__t1=lambda _r: httpx.Response(200, json=thread_reply(3))))
    check = await GmailDraftExecutor(client).preflight("t", a)
    assert not check.ok
    assert check.reason is not None
    assert check.reason.startswith("1 new message arrived")
    same = action(ActionKind.GMAIL_DRAFT_CREATE, draft_payload().model_dump(mode="json"),
                  {"last_message_id": "<c@acme>", "message_count": 3})  # fmt: skip
    assert (await GmailDraftExecutor(client).preflight("t", same)).ok


def send_action() -> Action:
    draft_id = uuid4()
    return action(ActionKind.GMAIL_DRAFT_SEND, {
        "draft_action_id": str(draft_id), "draft_id": "r1", "message_id": message_id_for(draft_id),
        "to": ["pm@acme.io"], "subject": "Re: CRM timeline"})  # fmt: skip


async def test_gmail_send_checks_sent_first_and_never_sends_twice() -> None:
    a = send_action()
    client, seen = gmail(
        router(messages=lambda _r: httpx.Response(200, json={"messages": [{"id": "s1"}]}))
    )
    result = await GmailSendExecutor(client).execute("t", a)
    assert result.external_id == "s1"
    assert not any(r.url.path.endswith("/drafts/send") for r in seen)


async def test_gmail_send_sends_the_draft_once_and_reports_it() -> None:
    a = send_action()
    client, seen = gmail(router(
        messages=lambda _r: httpx.Response(200, json={}),
        drafts__send=lambda _r: httpx.Response(200, json={"id": "s2", "labelIds": ["SENT"]}),
    ))  # fmt: skip
    result = await GmailSendExecutor(client).execute("t", a)
    assert result.external_id == "s2"
    assert result.summary == "Sent from your Gmail"
    sends = [r for r in seen if r.url.path.endswith("/drafts/send")]
    assert len(sends) == 1
    assert json.loads(sends[0].content) == {"id": "r1"}


async def test_gmail_send_is_stale_when_the_draft_was_deleted() -> None:
    client, _ = gmail(router(messages=lambda _r: httpx.Response(200, json={})))
    check = await GmailSendExecutor(client).preflight("t", send_action())
    assert not check.ok
