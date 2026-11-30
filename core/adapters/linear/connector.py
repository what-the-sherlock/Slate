"""Linear issues, projects and active cycles over GraphQL with an OAuth token (ADR-0033,
ADR-0047). Read-only (the ``read`` scope).

One issue is one document: identifier and title, a line of facts, the description, then its
comments. The same facts are stored structured in ``metadata["facts"]``, so "my open
issues" or "overdue" is a SQL filter with an exact count instead of a similarity guess.

A pass walks three stages (issues, projects, cycles):
* **Incremental** (hourly): issues and projects updated after the high-water mark.
* **Full** (first sync, then weekly): every issue that isn't finished, of any age, plus
  anything updated in the last 180 days; it ends with ``keep_only`` over the same scope, so
  deleted and archived items leave Slate and an old open backlog doesn't.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import httpx

from core.adapters.linear.graphql import HOSTS, NAME, LinearGraphQL
from core.adapters.oauth.api import ProviderApi
from core.adapters.oauth.jsonutil import iso, obj, objs, strs, text, when
from core.domain.connected import FetchedDocument, Page, cap_sections, clean_title
from core.domain.documents import Section

PER_PULL = 25
FULL_EVERY = timedelta(days=7)
FULL_WINDOW = timedelta(days=180)
MAX_SEEN = 20_000
CHECKPOINT_VERSION = 2  # 2: structured facts; older checkpoints do one full pass
FINISHED = ["completed", "canceled", "duplicate"]
STAGES = ("issues", "projects", "cycles")

ISSUES = """
query Issues($first: Int!, $after: String, $filter: IssueFilter) {
  viewer { id }
  issues(first: $first, after: $after, filter: $filter, orderBy: updatedAt) {
    nodes {
      id identifier title description url createdAt updatedAt priority priorityLabel
      dueDate estimate startedAt completedAt canceledAt
      state { name type } assignee { id name displayName email } creator { name }
      team { name key } project { name } cycle { number name startsAt endsAt }
      parent { identifier } labels(first: 20) { nodes { name } }
      comments(first: 30) {
        nodes { body createdAt user { name } } pageInfo { hasNextPage }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
PROJECTS = """
query Projects($first: Int!, $after: String, $filter: ProjectFilter) {
  projects(first: $first, after: $after, filter: $filter, orderBy: updatedAt) {
    nodes {
      id name description content url createdAt updatedAt progress startDate targetDate
      status { name type } lead { name } teams(first: 10) { nodes { name } }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""
CYCLES = """
query Cycles($first: Int!, $after: String) {
  cycles(first: $first, after: $after, filter: { isActive: { eq: true } }) {
    nodes { id number name description createdAt updatedAt startsAt endsAt progress
            team { name key } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
QUERIES = {"issues": ISSUES, "projects": PROJECTS, "cycles": CYCLES}


class LinearConnector:
    def __init__(self, client: httpx.AsyncClient | None = None, *, sleep: float = 1.0) -> None:
        self._gql = LinearGraphQL(ProviderApi(NAME, HOSTS, client, sleep=sleep))

    async def pull(self, token: str, checkpoint: Mapping[str, object], *, now: datetime) -> Page:
        cp = dict(checkpoint) if checkpoint.get("v") == CHECKPOINT_VERSION else {}
        last_full = when(cp.get("last_full"))
        full = cp.get("mode") == "full" or last_full is None or now - last_full >= FULL_EVERY
        # Fixed for the whole pass: a moving window would shift under the page cursor.
        since = when(cp.get("from")) or (
            now - FULL_WINDOW if full else when(cp.get("since")) or now - FULL_WINDOW
        )
        stage = str(cp.get("stage") or STAGES[0])
        stage = stage if stage in STAGES else STAGES[0]
        data = await self._gql.run(token, QUERIES[stage], self._variables(stage, cp, since, full))
        me = text(obj(data.get("viewer")).get("id"))
        block = obj(data.get(stage))
        seen = strs(cp.get("seen"))[:MAX_SEEN] if full else []
        newest = when(cp.get("newest"))
        docs: list[FetchedDocument] = []
        for node in objs(block.get("nodes")):
            doc = _document(stage, node, me)
            if doc is None:
                continue
            docs.append(doc)
            if full:
                seen.append(doc.external_id)
            if stage != "cycles" and doc.updated_at and (newest is None or doc.updated_at > newest):
                newest = doc.updated_at
        info = obj(block.get("pageInfo"))
        cursor = text(info.get("endCursor")) if info.get("hasNextPage") else None
        later = STAGES[STAGES.index(stage) + 1 :]
        if cursor is not None or later:
            return Page(
                tuple(docs),
                checkpoint={
                    "v": CHECKPOINT_VERSION, "mode": "full" if full else "incremental",
                    "stage": stage if cursor is not None else later[0], "cursor": cursor,
                    "from": iso(since), "since": cp.get("since"), "newest": iso(newest),
                    "last_full": cp.get("last_full"), "seen": seen,
                },
                done=False,
            )  # fmt: skip
        return Page(
            tuple(docs),
            checkpoint={
                "v": CHECKPOINT_VERSION, "mode": "incremental",
                "since": iso(newest) or iso(since) if full else iso(newest) or cp.get("since"),
                "last_full": now.isoformat() if full else cp.get("last_full"),
            },
            done=True,
            # A truncated list must never prune what it couldn't hold.
            keep_only=tuple(seen) if full and len(seen) < MAX_SEEN else None,
        )  # fmt: skip

    @staticmethod
    def _variables(
        stage: str, cp: Mapping[str, object], since: datetime, full: bool
    ) -> dict[str, Any]:
        out: dict[str, Any] = {"first": PER_PULL, "after": text(cp.get("cursor"))}
        changed = {"updatedAt": {"gt": since.isoformat()}}
        if stage == "issues":
            open_issues = {"state": {"type": {"nin": FINISHED}}}
            out["filter"] = {"or": [open_issues, changed]} if full else changed
        elif stage == "projects":
            out["filter"] = {} if full else changed
        return out


def _document(stage: str, node: Mapping[str, Any], me: str | None) -> FetchedDocument | None:
    if stage == "projects":
        return project_document(node)
    if stage == "cycles":
        return cycle_document(node)
    return linear_document(node, me)


def linear_document(node: Mapping[str, Any], me: str | None = None) -> FetchedDocument | None:
    """A Linear issue as a document (pure). ``me`` is the connected user's Linear id."""
    issue_id, ident = text(node.get("id")), text(node.get("identifier"))
    if issue_id is None or ident is None:
        return None
    title = clean_title(f"{ident}: {node.get('title') or ''}", ident)
    labels = [str(n.get("name")) for n in objs(obj(node.get("labels")).get("nodes"))]
    state, assignee = obj(node.get("state")), obj(node.get("assignee"))
    cycle, team = obj(node.get("cycle")), obj(node.get("team"))
    done = text(node.get("completedAt")) or text(node.get("canceledAt"))
    cycle_name = text(cycle.get("name")) or (
        f"Cycle {int(cycle['number'])}" if isinstance(cycle.get("number"), int | float) else None
    )
    mine = bool(me and text(assignee.get("id")) == me)
    facts: dict[str, object] = {
        "type": "issue", "identifier": ident,
        "state": text(state.get("name")), "state_type": text(state.get("type")),
        "priority": node.get("priority") if isinstance(node.get("priority"), int) else 0,
        "assignee": text(assignee.get("name")), "assignee_alias": text(assignee.get("displayName")),
        "assignee_email": text(assignee.get("email")), "mine": mine,
        "creator": _name(node.get("creator")), "team": text(team.get("name")),
        "team_key": text(team.get("key")), "project": _name(node.get("project")),
        "cycle": cycle_name, "cycle_start": text(cycle.get("startsAt")),
        "cycle_end": text(cycle.get("endsAt")), "labels": labels,
        "due": text(node.get("dueDate")), "completed": done,
        "created": text(node.get("createdAt")),
    }  # fmt: skip
    line = [
        _fact("Status", state.get("name")),
        _fact("Priority", node.get("priorityLabel")),
        f"Assignee: {assignee['name']}" + (" (the connected user)" if mine else "")
        if text(assignee.get("name"))
        else "Assignee: none",
        _fact("Team", team.get("name")),
        _fact("Project", _name(node.get("project"))),
        _fact("Cycle", cycle_name),
        f"Labels: {', '.join(labels)}" if labels else "",
        _fact("Due", node.get("dueDate")),
        f"Estimate: {node['estimate']:g}" if isinstance(node.get("estimate"), int | float) else "",
        _fact("Parent", obj(node.get("parent")).get("identifier")),
        _fact("Created by", _name(node.get("creator"))),
        _fact("Created", (text(node.get("createdAt")) or "")[:10]),
        _fact("Finished", (done or "")[:10]),
    ]
    head = " · ".join(f for f in line if f)
    body = str(node.get("description") or "").strip() or "(no description)"
    sections = [Section(title, f"{head}\n\n{body}")]
    comments = obj(node.get("comments"))
    for c in objs(comments.get("nodes")):
        words = str(c.get("body") or "").strip()
        if words:
            who = _name(c.get("user")) or "someone"
            day = (when(c.get("createdAt")) or datetime.min).date().isoformat()
            sections.append(Section(f"{title} > Comment by {who} on {day}", words))
    if obj(comments.get("pageInfo")).get("hasNextPage"):
        sections.append(Section(f"{title} > Comments", "More comments are in Linear."))
    return FetchedDocument(
        external_id=f"linear:{issue_id}",
        title=title,
        uri=text(node.get("url")) or "https://linear.app",
        sections=cap_sections(sections),
        mime="text/markdown",
        author=_name(node.get("creator")),
        created_at=when(node.get("createdAt")),
        updated_at=when(node.get("updatedAt")),
        metadata={"kind": "linear", "identifier": ident, "facts": facts},
    )


def project_document(node: Mapping[str, Any]) -> FetchedDocument | None:
    pid, name = text(node.get("id")), text(node.get("name"))
    if pid is None or name is None:
        return None
    status = obj(node.get("status"))
    teams = [str(n.get("name")) for n in objs(obj(node.get("teams")).get("nodes"))]
    line = [
        "Linear project",
        _fact("Status", status.get("name")),
        _fact("Lead", _name(node.get("lead"))),
        f"Teams: {', '.join(teams)}" if teams else "",
        _percent(node.get("progress")),
        _fact("Starts", node.get("startDate")),
        _fact("Target", node.get("targetDate")),
    ]
    body = "\n\n".join(
        p for p in (text(node.get("description")), text(node.get("content"))) if p
    ) or "(no description)"  # fmt: skip
    title = clean_title(f"Project: {name}", name)
    return FetchedDocument(
        external_id=f"linear:project:{pid}",
        title=title,
        uri=text(node.get("url")) or "https://linear.app",
        sections=cap_sections([Section(title, " · ".join(f for f in line if f) + f"\n\n{body}")]),
        mime="text/markdown",
        created_at=when(node.get("createdAt")),
        updated_at=when(node.get("updatedAt")),
        metadata={"kind": "linear", "facts": {
            "type": "project", "project": name, "state": text(status.get("name")),
            "state_type": text(status.get("type")), "assignee": _name(node.get("lead")),
            "due": text(node.get("targetDate")),
        }},
    )  # fmt: skip


def cycle_document(node: Mapping[str, Any]) -> FetchedDocument | None:
    cid, number = text(node.get("id")), node.get("number")
    if cid is None or not isinstance(number, int | float):
        return None
    team = obj(node.get("team"))
    name = text(node.get("name")) or f"Cycle {int(number)}"
    title = clean_title(f"{text(team.get('name')) or 'Team'}: {name}", name)
    line = [
        "Linear cycle (sprint), active",
        _fact("Team", team.get("name")),
        _fact("Starts", (text(node.get("startsAt")) or "")[:10]),
        _fact("Ends", (text(node.get("endsAt")) or "")[:10]),
        _percent(node.get("progress")),
    ]
    body = text(node.get("description")) or ""
    return FetchedDocument(
        external_id=f"linear:cycle:{cid}",
        title=title,
        uri="https://linear.app",
        sections=cap_sections([Section(title, " · ".join(f for f in line if f) + f"\n\n{body}")]),
        mime="text/markdown",
        created_at=when(node.get("createdAt")),
        updated_at=when(node.get("updatedAt")),
        metadata={"kind": "linear", "facts": {
            "type": "cycle", "cycle": name, "team": text(team.get("name")),
            "due": (text(node.get("endsAt")) or "")[:10] or None,
        }},
    )  # fmt: skip


def _fact(label: str, value: object) -> str:
    return f"{label}: {value}" if isinstance(value, str) and value else ""


def _percent(value: object) -> str:
    return f"Progress: {round(value * 100)}%" if isinstance(value, int | float) else ""


def _name(raw: object) -> str | None:
    return text(obj(raw).get("name"))
