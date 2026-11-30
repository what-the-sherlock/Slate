from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core.domain.actions import (
    TERMINAL,
    ActionKind,
    CalendarEventCreate,
    Event,
    GmailDraftCreate,
    LinearIssueCreate,
    RiskTier,
    Status,
    apply_changes,
    grounding_flags,
    parse_payload,
    payload_hash,
    required_missing,
    risk_of,
    transition,
    unknown_addresses,
)
from core.domain.errors import Conflict, ValidationFailed

ISSUE = {"team_id": "team-1", "title": "Finish the CRM integration", "priority": 2}


def test_actions_happy_path_moves_proposed_to_succeeded() -> None:
    s = transition(Status.PROPOSED, Event.CLAIM)
    assert s is Status.EXECUTING
    assert transition(s, Event.SUCCEED) is Status.SUCCEEDED


def test_actions_lost_reply_is_unknown_then_reconciled() -> None:
    s = transition(Status.EXECUTING, Event.LOSE)
    assert s is Status.UNKNOWN
    assert transition(s, Event.VERIFIED_FOUND) is Status.SUCCEEDED
    assert transition(s, Event.VERIFIED_MISSING) is Status.FAILED


def test_actions_unknown_can_never_be_retried_blindly() -> None:
    with pytest.raises(Conflict):
        transition(Status.UNKNOWN, Event.RETRY)


def test_actions_preflight_failure_returns_to_proposed() -> None:
    assert transition(Status.EXECUTING, Event.PREFLIGHT_FAILED) is Status.PROPOSED


@given(st.sampled_from(sorted(TERMINAL)), st.sampled_from(list(Event)))
def test_actions_terminal_states_never_move(status: Status, event: Event) -> None:
    with pytest.raises(Conflict):
        transition(status, event)


@given(st.sampled_from(list(Status)), st.sampled_from(list(Event)))
def test_actions_only_claim_or_retry_enter_executing(status: Status, event: Event) -> None:
    try:
        nxt = transition(status, event)
    except Conflict:
        return
    if nxt is Status.EXECUTING:
        assert event in (Event.CLAIM, Event.RETRY)


def test_actions_payload_is_strict_and_names_bad_fields_only() -> None:
    with pytest.raises(ValidationFailed, match="extra"):
        parse_payload(ActionKind.LINEAR_ISSUE_CREATE, {**ISSUE, "extra": "x"})
    with pytest.raises(ValidationFailed, match="priority") as e:
        parse_payload(ActionKind.LINEAR_ISSUE_CREATE, {**ISSUE, "priority": 9})
    assert "9" not in e.value.detail
    with pytest.raises(ValidationFailed):
        parse_payload("nope", {})


def test_actions_email_subject_cannot_inject_headers() -> None:
    with pytest.raises(ValidationFailed, match="subject"):
        parse_payload(
            ActionKind.GMAIL_DRAFT_CREATE,
            {"to": ["a@b.co"], "subject": "Hi\r\nBcc: x@y.z", "body": "x"},
        )


def test_actions_calendar_event_needs_an_offset_and_an_order() -> None:
    base = {"title": "Sync", "time_zone": "Europe/London"}
    with pytest.raises(ValidationFailed):
        parse_payload(
            ActionKind.CALENDAR_EVENT_CREATE,
            {**base, "start": "2026-12-01T10:00:00", "end": "2026-12-01T11:00:00"},
        )
    with pytest.raises(ValidationFailed):
        parse_payload(
            ActionKind.CALENDAR_EVENT_CREATE,
            {**base, "start": "2026-12-01T11:00:00Z", "end": "2026-12-01T10:00:00Z"},
        )


def test_actions_hash_is_canonical_and_changes_with_content() -> None:
    a = parse_payload(ActionKind.LINEAR_ISSUE_CREATE, ISSUE)
    b = parse_payload(ActionKind.LINEAR_ISSUE_CREATE, dict(reversed(list(ISSUE.items()))))
    assert payload_hash(a) == payload_hash(b)
    edited = apply_changes(ActionKind.LINEAR_ISSUE_CREATE, a, {"title": "Other"})
    assert isinstance(edited, LinearIssueCreate)
    assert payload_hash(edited) != payload_hash(a)


def test_actions_edits_are_revalidated() -> None:
    a = parse_payload(ActionKind.LINEAR_ISSUE_CREATE, ISSUE)
    with pytest.raises(ValidationFailed):
        apply_changes(ActionKind.LINEAR_ISSUE_CREATE, a, {"title": ""})


def test_actions_risk_tiers() -> None:
    start = datetime(2026, 12, 1, 10, tzinfo=UTC)
    quiet = CalendarEventCreate(
        title="x", start=start, end=start + timedelta(hours=1), time_zone="UTC",
        attendees=["a@b.co"],
    )  # fmt: skip
    loud = quiet.model_copy(update={"send_updates": "all"})
    issue = parse_payload(ActionKind.LINEAR_ISSUE_CREATE, ISSUE)
    assert risk_of(ActionKind.CALENDAR_EVENT_CREATE, quiet) is RiskTier.WRITE
    assert risk_of(ActionKind.CALENDAR_EVENT_CREATE, loud) is RiskTier.NOTIFY
    assert risk_of(ActionKind.LINEAR_ISSUE_CREATE, issue) is RiskTier.WRITE
    send = parse_payload(
        ActionKind.GMAIL_DRAFT_SEND,
        {"draft_action_id": str(uuid4()), "draft_id": "r1", "message_id": "<m@x>",
         "to": ["a@b.co"], "subject": "Re: x"},
    )  # fmt: skip
    assert risk_of(ActionKind.GMAIL_DRAFT_SEND, send) is RiskTier.SEND


def test_actions_grounding_flags_facts_found_nowhere() -> None:
    draft = (
        "Hi John,\n\nWe agree with the timeline. We need one more week, so we will deliver "
        "on 12 December at 3pm. The budget stays at $5,000 and Priya Shah will review it."
    )
    grounds = ["John proposed the timeline; budget $5,000.", "need another week", "John"]
    flags = grounding_flags(draft, grounds)
    assert "12 December" in flags
    assert "3pm" in flags
    assert "Priya Shah" in flags
    assert "$5,000" not in flags
    assert "John" not in flags  # grounded
    assert "We" not in " ".join(flags)


def test_actions_grounding_is_quiet_when_everything_is_grounded() -> None:
    assert grounding_flags("Thanks John, Friday works.", ["John asked about Friday"]) == []


def test_actions_unknown_addresses_are_case_insensitive() -> None:
    assert unknown_addresses(["John@Acme.io", "x@evil.test"], ["john@acme.io"]) == ["x@evil.test"]


def test_actions_draft_without_a_recipient_is_valid_but_missing_one() -> None:
    empty = parse_payload(ActionKind.GMAIL_DRAFT_CREATE, {"to": [], "subject": "s", "body": "b"})
    assert required_missing(empty) == ["to"]
    raw = {"to": ["a@b.co"], "subject": "s", "body": "b"}
    ok = parse_payload(ActionKind.GMAIL_DRAFT_CREATE, raw)
    assert isinstance(ok, GmailDraftCreate)
    assert required_missing(ok) == []
