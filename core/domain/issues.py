"""Structured questions about issues (ADR-0047): "my open issues", "what's overdue", "how
many are in progress", "ENG-12".

Similarity search can't filter or count, so these are read as filters over the facts synced
with each Linear document. The reading is deterministic (no model): the same words always
give the same filter, and it works when the planner fails. ``issue_filters`` returns None
unless the question both is about issues and asks something a filter can answer, so
"why does login fail?" keeps the normal path.

Pure: no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from core.domain.documents import ScoredChunk

ItemType = Literal["issue", "project", "cycle"]
OPEN = ("triage", "backlog", "unstarted", "started")
MAX_FACT_HITS = 16
MAX_IDENTIFIERS = 5


@dataclass(frozen=True, slots=True)
class IssueFilters:
    item: ItemType = "issue"
    identifiers: tuple[str, ...] = ()
    mine: bool = False
    assignee: str | None = None
    unassigned: bool = False
    creator: str | None = None
    state_types: tuple[str, ...] = ()
    state_name: str | None = None
    priorities: tuple[int, ...] = ()
    team: str | None = None
    project: str | None = None
    label: str | None = None
    active_cycle: bool = False
    due_after: date | None = None
    due_before: date | None = None
    done_after: date | None = None
    done_before: date | None = None
    explicit: bool = False  # the question names Linear itself
    # Whether "nothing matches" is a fact worth stating. Names read from free text
    # (a project, a label) may not be what the user meant, so those fall back instead.
    definite: bool = True

    def describe(self) -> str:
        """The filter in words, for the answer and the "nothing matches" reply."""
        parts: list[str] = [*self.identifiers]
        if self.mine:
            parts.append("assigned to you")
        if self.assignee:
            parts.append(f"assigned to {self.assignee}")
        if self.unassigned:
            parts.append("unassigned")
        if self.creator:
            parts.append(f"created by {self.creator}")
        if self.state_name:
            parts.append(f"in {self.state_name}")
        elif self.state_types:
            parts.append(_STATE_WORDS.get(self.state_types, " or ".join(self.state_types)))
        if self.priorities:
            parts.append(" or ".join(_PRIORITY_NAMES[p] for p in self.priorities) + " priority")
        for word, value in (("team", self.team), ("project", self.project), ("label", self.label)):
            if value:
                parts.append(f"{word} {value}")
        if self.active_cycle:
            parts.append("in the current cycle")
        for verb, after, before in (
            ("due", self.due_after, self.due_before),
            ("finished", self.done_after, self.done_before),
        ):
            if after and before:
                parts.append(f"{verb} {after:%d %b} to {before:%d %b}")
            elif before:
                parts.append(f"{verb} by {before:%d %b}")
            elif after:
                parts.append(f"{verb} from {after:%d %b}")
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class IssueFacts:
    """``total`` counts every visible match; ``hits`` are the first of them. ``indexed`` is
    how many visible documents carry facts: 0 means nothing can be concluded."""

    total: int
    hits: list[ScoredChunk]
    indexed: int


_PRIORITY_NAMES = {0: "no", 1: "urgent", 2: "high", 3: "medium", 4: "low"}
_STATE_WORDS: dict[tuple[str, ...], str] = {
    OPEN: "open",
    ("started",): "in progress",
    ("backlog",): "in the backlog",
    ("unstarted",): "not started",
    ("completed",): "done",
    ("completed", "canceled"): "closed",
    ("canceled",): "cancelled",
    ("triage",): "in triage",
}

_IDENT = re.compile(r"\b([A-Za-z][A-Za-z0-9]{1,6}-\d{1,6})\b")
# Looks like an identifier, isn't one.
_NOT_IDENT = re.compile(
    r"^(utf|iso|sha|gpt|covid|rfc|adr|md|tls|http|ipv|q|fy|cve|aes|usb|h|p|v|bge)-", re.I
)
_LINEAR = re.compile(r"\blinear\b", re.I)
_OTHER_APP = re.compile(r"\b(github|repo(?:sitory)?|pull requests?|prs?|jira|notion)\b", re.I)
_TOPIC = re.compile(
    r"\b(issues?|tickets?|tasks?|bugs?|to-?dos?|backlog|sprints?|cycles?|story|stories)\b", re.I
)
_PROJECTS = re.compile(
    r"\b(?:what|which|list|show|all|our|how many|active|current)\b[^?.]*\bprojects\b", re.I
)
_CYCLES = re.compile(r"\b(?:current|active|this)\s+(?:sprint|cycle)\b", re.I)
_MINE = re.compile(
    r"\b(?:assigned to me|my\s+(?:\w+[\s-]){0,3}?(?:issues?|tickets?|tasks?|bugs?|work|plate|"
    r"to-?dos?|backlog)|(?:do|should|must|can) i\s+(?:\w+\s+){0,3}?(?:work|do|finish|have)|"
    r"am i (?:working|assigned)|i(?:'m| am) (?:working|assigned)|on my plate|i have to do)\b",
    re.I,
)
_LISTY = re.compile(
    r"\b(list|show|how many|count|number of|which|what|any|all|who|give me|are there)\b", re.I
)
_STATES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"\b(in[- ]progress|being worked on|underway|started|wip)\b", re.I), ("started",)),
    (re.compile(r"\b(not started|unstarted|to-?do)\b", re.I), ("unstarted",)),
    (re.compile(r"\b(cancel(?:l)?ed)\b", re.I), ("canceled",)),
    (re.compile(r"\bclosed\b", re.I), ("completed", "canceled")),
    (re.compile(r"\b(done|complet(?:e|ed)|finish(?:ed)?|shipped|resolved)\b", re.I),
     ("completed",)),
    (re.compile(r"\btriage\b", re.I), ("triage",)),
    (re.compile(r"\bbacklog\b", re.I), ("backlog",)),
    (re.compile(r"\b(open|outstanding|pending|unfinished|remaining|unresolved|active)\b", re.I),
     OPEN),
)  # fmt: skip
_NOT_DONE = re.compile(
    r"\b(?:not|isn'?t|aren'?t|n'?t)\s+(?:yet\s+)?(?:done|complete|finished)", re.I
)
_IN_REVIEW = re.compile(r"\bin review\b", re.I)
_BLOCKED = re.compile(r"\bblocked\b", re.I)
_PRIORITY = (
    (re.compile(r"\burgent\b", re.I), (1,)),
    (
        re.compile(r"\b(high(?:est)?[- ]priority|priority (?:is )?high|top priority)\b", re.I),
        (1, 2),
    ),
    (re.compile(r"\b(medium[- ]priority)\b", re.I), (3,)),
    (re.compile(r"\b(low[- ]priority)\b", re.I), (4,)),
)
_NAME = r"([A-Za-z][\w'.-]*(?:\s+[A-Z][\w'.-]*)?)"
_ASSIGNED = re.compile(rf"\bassigned to\s+(?!me\b|anyone\b|nobody\b|no one\b|whom?\b){_NAME}", re.I)
_OWNED = re.compile(
    r"\b(?-i:([A-Z][\w-]*(?:\s+[A-Z][\w-]*)?))['\u2019]s\s+(?:\w+\s+){0,2}?"
    r"(?:issues?|tickets?|tasks?|bugs?|work|backlog)\b",
    re.I,
)
_OWNS = re.compile(r"\bdoes\s+(?-i:([A-Z][\w-]*(?:\s+[A-Z][\w-]*)?))\s+(?:own|have)\b", re.I)
_WORKING = re.compile(
    r"\b(?:is|are|does|did)\s+(?-i:([A-Z][\w-]*(?:\s+[A-Z][\w-]*)?))\s+"
    r"(?:currently\s+)?(working on|finish|complete|close|doing)\b",
    re.I,
)
_CREATED = re.compile(rf"\b(?:created|reported|filed|opened) by\s+{_NAME}", re.I)
_CREATED_ME = re.compile(
    r"\b(?:created|reported|filed|opened) by me\b|\bi (?:created|filed)\b", re.I
)
_UNASSIGNED = re.compile(
    r"\b(unassigned|no assignee|without an? (?:assignee|owner)|assigned to (?:nobody|no one))\b",
    re.I,
)
_PROJECT = re.compile(r"\b(?:the|in|for|on)\s+([\w&'.-]+(?:\s+[\w&'.-]+){0,3}?)\s+project\b", re.I)
_TEAM = re.compile(r"\b(?:the|in|for)\s+([\w&'-]+(?:\s+[\w&'-]+)?)\s+team\b", re.I)
_LABEL = re.compile(r"\blabel(?:l?ed)?\s+(?:as\s+)?[\"']?([\w-]+)", re.I)
_BUGS = re.compile(r"\bbugs?\b", re.I)
_OVERDUE = re.compile(r"\b(overdue|past due|late|missed (?:its|their|the) deadline)\b", re.I)
_DUE = re.compile(r"\b(due|deadlines?)\b", re.I)
_FILLER = {"the", "this", "that", "our", "my", "a", "an", "which", "what", "current", "each"}


def issue_filters(question: str, today: date) -> IssueFilters | None:
    """The filter this question asks for, or None when a filter can't answer it."""
    q = " ".join(question.split())
    explicit = bool(_LINEAR.search(q))
    if _OTHER_APP.search(q) and not explicit:
        return None
    idents = tuple(dict.fromkeys(i.upper() for i in _IDENT.findall(q) if not _NOT_IDENT.match(i)))[
        :MAX_IDENTIFIERS
    ]
    if idents:
        # Never "definite": an unknown code is probably not an issue, so fall back.
        return IssueFilters(identifiers=idents, explicit=explicit, definite=False)
    if _PROJECTS.search(q):
        return _projects(q, explicit)
    f = replace(_people(q), explicit=explicit)
    topic = explicit or bool(_TOPIC.search(q)) or f.mine or f.assignee is not None
    if not topic:
        return None
    f = _dates(_states(_places(q, f), q), q, today)
    if _CYCLES.search(q):
        f = replace(f, active_cycle=True)
    faceted = f != IssueFilters(explicit=explicit)
    if not faceted and not (_LISTY.search(q) and (_TOPIC.search(q) or _LINEAR.search(q))):
        return None
    if not faceted and not _plain_list(q):
        return None
    person_or_due = f.mine or f.assignee or f.unassigned or f.priorities or f.due_before
    if person_or_due and not (f.state_types or f.state_name or f.active_cycle):
        f = replace(f, state_types=OPEN)  # "my issues" means the ones still to do
    named = explicit or bool(_TOPIC.search(q))
    if f.project or f.team or f.label or not named:
        f = replace(f, definite=False)
    return f


def _plain_list(q: str) -> bool:
    """ "List my Linear issues", "how many tickets do we have": nothing but the list itself.
    "What issues did the login rewrite cause?" has a subject, so similarity answers it."""
    rest = re.sub(
        r"\b(list|show|me|how|many|count|number|of|which|what|any|all|give|are|is|there|the|do|we|"
        r"i|have|in|on|our|from|linear|please|can|you|issues?|tickets?|tasks?|bugs?|latest|recent|"
        r"exist|total|currently|right|now|to-?dos?|get|see|my)\b", " ", q, flags=re.I,
    )  # fmt: skip
    return not re.sub(r"[^\w]", "", rest)


def _people(q: str) -> IssueFilters:
    f = IssueFilters(mine=bool(_MINE.search(q)), unassigned=bool(_UNASSIGNED.search(q)))
    if not f.mine and not f.unassigned:
        m = _ASSIGNED.search(q) or _OWNED.search(q) or _OWNS.search(q) or _WORKING.search(q)
        if m:
            f = replace(f, assignee=_clean_name(m.group(1)))
            if m.re is _WORKING:
                working = m.group(2).lower() in ("working on", "doing")
                f = replace(f, state_types=("started",) if working else ("completed",))
    m = _CREATED.search(q)
    if m and m.group(1).lower() != "me":
        f = replace(f, creator=_clean_name(m.group(1)))
    return f


def _clean_name(raw: str) -> str | None:
    words = [w.strip("'.?") for w in raw.split()]
    # "assigned to alex in the CRM project": keep a second word only if it's a name.
    kept = [w for i, w in enumerate(words) if i == 0 or w[:1].isupper()]
    name = " ".join(kept[:2])
    return name if name and name.lower() not in _FILLER else None


def _places(q: str, f: IssueFilters) -> IssueFilters:
    for pattern, key in ((_PROJECT, "project"), (_TEAM, "team")):
        m = pattern.search(q)
        if m:
            words = [w for w in m.group(1).split() if w.lower() not in _FILLER]
            if words:
                f = replace(f, **{key: " ".join(words)})
    m = _LABEL.search(q)
    if m:
        return replace(f, label=m.group(1))
    return replace(f, label="bug") if _BUGS.search(q) else f


def _states(f: IssueFilters, q: str) -> IssueFilters:
    for pattern, priorities in _PRIORITY:
        if pattern.search(q):
            f = replace(f, priorities=priorities)
            break
    if _IN_REVIEW.search(q):
        return replace(f, state_name="review")
    if _BLOCKED.search(q):
        return replace(f, state_name="blocked")
    if _NOT_DONE.search(q):
        return replace(f, state_types=OPEN)
    if f.state_types:
        return f
    for pattern, types in _STATES:
        if pattern.search(q):
            return replace(f, state_types=types)
    return f


def _dates(f: IssueFilters, q: str, today: date) -> IssueFilters:
    span = _span(q, today)
    if _OVERDUE.search(q):
        return replace(f, due_before=today - timedelta(days=1), state_types=OPEN)
    if _DUE.search(q):
        start, end = span or (None, None)
        if start is None and end is None:
            return f
        return replace(f, due_after=start, due_before=end)
    if span and set(f.state_types) & {"completed", "canceled"}:
        return replace(f, done_after=span[0], done_before=span[1])
    return f


def _span(q: str, today: date) -> tuple[date, date] | None:
    """The period the words name, computed rather than modelled."""
    low = q.lower()
    monday = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    next_first = (first + timedelta(days=32)).replace(day=1)
    named = {
        "today": (today, today),
        "tomorrow": (today + timedelta(days=1), today + timedelta(days=1)),
        "yesterday": (today - timedelta(days=1), today - timedelta(days=1)),
        "this week": (monday, monday + timedelta(days=6)),
        "next week": (monday + timedelta(days=7), monday + timedelta(days=13)),
        "last week": (monday - timedelta(days=7), monday - timedelta(days=1)),
        "this month": (first, next_first - timedelta(days=1)),
        "next month": (
            next_first, (next_first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        ),
        "last month": ((first - timedelta(days=1)).replace(day=1), first - timedelta(days=1)),
    }  # fmt: skip
    for words, span in named.items():
        if re.search(rf"\b{words}\b", low):
            return span
    if re.search(r"\b(soon|upcoming)\b", low):
        return today, today + timedelta(days=7)
    m = re.search(r"\b(?:next|in the next|within)\s+(\d{1,2})\s+(day|week)s?\b", low)
    if m:
        return today, today + timedelta(days=int(m.group(1)) * (7 if m.group(2) == "week" else 1))
    m = re.search(r"\b(?:last|past)\s+(\d{1,2})\s+(day|week)s?\b", low)
    if m:
        return today - timedelta(days=int(m.group(1)) * (7 if m.group(2) == "week" else 1)), today
    return None


def _projects(q: str, explicit: bool) -> IssueFilters:
    types: tuple[str, ...] = ()
    if re.search(r"\b(active|current|in[- ]progress|ongoing)\b", q, re.I):
        types = ("started",)
    elif re.search(r"\b(done|completed?|finished)\b", q, re.I):
        types = ("completed",)
    return IssueFilters(item="project", state_types=types, explicit=explicit, definite=explicit)


def facts_line(f: IssueFilters, facts: IssueFacts, shown: int) -> str:
    """The server-computed count the model must use instead of counting sources."""
    noun = f"Linear {f.item}{'' if facts.total == 1 else 's'}"
    what = f.describe()
    line = f"{facts.total} {noun} match{'es' if facts.total == 1 else ''}"
    if what:
        line += f" ({what})"
    return line + (f"; the first {shown} are below." if shown < facts.total else ".")


def none_match(f: IssueFilters) -> str:
    what = f.describe()
    return f"No Linear {f.item}s match{f': {what}' if what else ''}."
