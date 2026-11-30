from __future__ import annotations

from datetime import date

import pytest

from core.domain.agent import asks_for_action
from core.domain.issues import OPEN, IssueFacts, IssueFilters, facts_line, issue_filters, none_match

TODAY = date(2026, 11, 30)  # a Monday


@pytest.mark.parametrize(
    ("question", "described"),
    [
        ("What issues are assigned to me?", "assigned to you, open"),
        ("List my open tasks", "assigned to you, open"),
        ("Show my Linear issues", "assigned to you, open"),
        ("What's on my plate", "assigned to you, open"),
        ("Open issues in Linear", "open"),
        ("How many issues are in progress?", "in progress"),
        ("Which issues are not done yet", "open"),
        ("urgent tickets", "open, urgent priority"),
        ("Which issues are overdue?", "open, due by 29 Nov"),
        ("Which Linear issues are due this week?", "open, due 30 Nov to 06 Dec"),
        ("Which tickets are due in the next 2 weeks?", "open, due 30 Nov to 14 Dec"),
        ("Show issues assigned to Alex Kim", "assigned to Alex Kim, open"),
        ("issues assigned to alex in Linear", "assigned to alex, open"),
        ("Priya's tickets", "assigned to Priya, open"),
        ("which issues does Mei own", "assigned to Mei, open"),
        ("What is Alex working on?", "assigned to Alex, in progress"),
        ("What did Alex finish last week?", "assigned to Alex, done, finished 23 Nov to 29 Nov"),
        ("Issues created by Bob", "created by Bob"),
        ("Unassigned tickets", "unassigned, open"),
        ("What are we working on this sprint?", "in the current cycle"),
        ("Update on eng-12?", "ENG-12"),
        ("List all Linear issues", ""),
        ("How many tickets do we have?", ""),
    ],
)
def test_issues_reads_structured_questions(question: str, described: str) -> None:
    f = issue_filters(question, TODAY)
    assert f is not None
    assert f.describe() == described


@pytest.mark.parametrize(
    "question",
    [
        "Why does login fail?",
        "What issues did the login rewrite cause?",
        "What tasks did Ana email me today?",
        "what issue did John mention in his email",
        "tell me about the issues in the onboarding doc",
        "Open GitHub issues",
        "Does it support UTF-8 and SHA-256?",
        "What is due next week?",
        "When is the meeting with Alex?",
        "What is our leave policy?",
    ],
)
def test_issues_leaves_other_questions_to_search(question: str) -> None:
    assert issue_filters(question, TODAY) is None


def test_issues_projects_are_listed_and_free_text_guesses_never_claim_nothing_exists() -> None:
    projects = issue_filters("What projects do we have in Linear?", TODAY)
    assert projects is not None
    assert projects.item == "project"
    for soft in ("Unassigned bugs", "Tickets in the Platform team", "What is Alex working on?"):
        f = issue_filters(soft, TODAY)
        assert f is not None
        assert not f.definite


def test_issues_counts_are_written_by_the_server() -> None:
    f = IssueFilters(mine=True, state_types=OPEN)
    assert facts_line(f, IssueFacts(23, [], 90), 16) == (
        "23 Linear issues match (assigned to you, open); the first 16 are below."
    )
    assert facts_line(f, IssueFacts(1, [], 90), 1) == (
        "1 Linear issue matches (assigned to you, open)."
    )
    assert none_match(f) == "No Linear issues match: assigned to you, open."


@pytest.mark.parametrize(
    ("text", "act"),
    [
        ("Open issues in Linear", False),
        ("Open tickets", False),
        ("Update on ENG-12?", False),
        ("Make sense of ENG-12", False),
        ("Close to done issues", False),
        ("Plan for this week", False),
        ("Reply times in linear tickets", False),
        ("Schedule for tomorrow", False),
        ("Show issues I should close", False),
        ("List drafts", False),
        ("Post mortem for the outage", False),
        ("File formats we support", False),
        ("Is ENG-4 done?", False),
        ("Should I reply to John?", False),
        ("Update ENG-12 to done", True),
        ("Move ENG-4 to In Review", True),
        ("Close ENG-9", True),
        ("Open an issue for the login bug", True),
        ("Reply to John that we agree", True),
        ("Can you draft a reply to John?", True),
        ("please create a task for this", True),
        ("Schedule a call with Ana tomorrow", True),
        ("Cancel my 3pm", True),
        ("Based on this thread, create a Linear task for Alex", True),
        ("What did John propose? Draft a reply agreeing", True),
        ("I want you to add a comment", True),
    ],
)
def test_agent_guard_tells_instructions_from_questions(text: str, act: bool) -> None:
    assert asks_for_action(text) is act
