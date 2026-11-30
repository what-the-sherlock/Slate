"""Linear writes and live lookups for agent actions (ADR-0046).

* ``LinearLookup`` is the agent's read-only ``linear_lookup`` tool: teams, members, labels,
  workflow states, projects, and issues similar to a title (to avoid duplicates). The ids
  it returns are the only ones a proposal may use.
* ``LinearExecutor`` creates an issue **once**: ``issueCreate`` takes the issue id from
  us (the action's id), so a resend can't make a second issue. The write is sent once
  (``idempotent=False``); a lost reply is OutcomeUnknown and ``find`` looks the issue up
  by that same id. Success is reported only after a re-read.

Only api.linear.app is called. Logs carry codes and counts, never titles or text.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.adapters.linear.graphql import NAME, LinearGraphQL
from core.adapters.oauth.jsonutil import obj, objs, text
from core.domain.actions import (
    Action,
    ActionKind,
    ExecutionResult,
    LinearIssueCreate,
    Preflight,
)
from core.domain.agent import ToolOutcome, ToolSpec
from core.domain.auth import Identity
from core.domain.errors import (
    AppError,
    ConnectorError,
    NotFound,
    OutcomeUnknown,
    ValidationFailed,
)
from core.ports.actions import ActionAccess

LOOKUP_LIMIT = 50


def _s(raw: object) -> str:
    return text(raw) or ""


# ---------------------------------------------------------------- lookup tool

LOOKUP_SPEC = ToolSpec(
    "linear_lookup",
    "Look up the user's Linear workspace: teams, users (members), labels, states, "
    "projects, or issues similar to a title (check for duplicates before proposing one).",
    {
        "type": "object",
        "properties": {
            "what": {
                "type": "string",
                "enum": ["teams", "users", "labels", "states", "projects", "issues"],
            },
            "query": {"type": ["string", "null"], "description": "Name or title to match"},
            "team_id": {"type": ["string", "null"], "description": "For labels and states"},
        },
        "required": ["what", "query", "team_id"],
        "additionalProperties": False,
    },
)

_QUERIES: dict[str, str] = {
    "teams": "query { teams(first: 50) { nodes { id name key } } }",
    "users": "query { users(first: 100) { nodes { id name displayName email active } } }",
    "labels": (
        "query($filter: IssueLabelFilter) { issueLabels(first: 100, filter: $filter) "
        "{ nodes { id name } } }"
    ),
    "states": (
        "query($filter: WorkflowStateFilter) { workflowStates(first: 50, filter: $filter) "
        "{ nodes { id name type } } }"
    ),
    "projects": "query { projects(first: 50) { nodes { id name state } } }",
    "issues": (
        "query($q: String!) { searchIssues(term: $q, first: 5) "
        "{ nodes { id identifier title url state { name } } } }"
    ),
}


class _LookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    what: Literal["teams", "users", "labels", "states", "projects", "issues"]
    query: str | None = Field(default=None, max_length=200)
    team_id: str | None = Field(default=None, max_length=128)


class LinearLookup:
    """The agent's ``linear_lookup`` (read-only: works with the default ``read`` scope)."""

    provider = "linear"

    def __init__(self, access: ActionAccess, gql: LinearGraphQL | None = None) -> None:
        self._access = access
        self._gql = gql or LinearGraphQL()

    @property
    def spec(self) -> ToolSpec:
        return LOOKUP_SPEC

    async def run(self, identity: Identity, arguments: str) -> ToolOutcome:
        try:
            raw = json.loads(arguments or "{}")
            args = _LookupArgs.model_validate({k: v for k, v in obj(raw).items() if v is not None})
        except (ValueError, ValidationError) as e:
            raise ValidationFailed("Invalid arguments for linear_lookup.") from e
        if args.what == "issues" and not args.query:
            raise ValidationFailed("Give a title to search issues for.")
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, "linear", "read"
        )
        token = await self._access.access_token(cid)
        variables: dict[str, Any] = {}
        if args.what in ("labels", "states") and args.team_id:
            variables["filter"] = {"team": {"id": {"eq": args.team_id}}}
        if args.what == "issues":
            variables["q"] = args.query
        data = await self._gql.run(token, _QUERIES[args.what], variables)
        return _outcome(args, data)


def _outcome(args: _LookupArgs, data: Mapping[str, Any]) -> ToolOutcome:
    key = {
        "teams": "teams", "users": "users", "labels": "issueLabels",
        "states": "workflowStates", "projects": "projects", "issues": "searchIssues",
    }[args.what]  # fmt: skip
    nodes = objs(obj(data.get(key)).get("nodes"))
    needle = (args.query or "").lower()
    rows: list[dict[str, object]] = []
    names: dict[str, str] = {}
    trusted: set[str] = set()
    for n in nodes:
        name = _s(n.get("name")) or _s(n.get("displayName")) or _s(n.get("title"))
        if args.what == "users" and n.get("active") is False:
            continue
        if needle and args.what != "issues":
            hay = " ".join(_s(n.get(k)) for k in ("name", "displayName", "email", "key"))
            if needle not in hay.lower():
                continue
        row: dict[str, object] = {"id": _s(n.get("id")), "name": name}
        for extra in ("key", "email", "type", "identifier", "url", "state"):
            if n.get(extra) is not None:
                v = n.get(extra)
                row[extra] = _s(obj(v).get("name")) if extra == "state" else _s(v)
        rows.append(row)
        names[_s(n.get("id"))] = name
        if args.what == "users" and n.get("email"):
            trusted.add(_s(n.get("email")).lower())
        if len(rows) >= LOOKUP_LIMIT:
            break
    known: frozenset[str] = frozenset(names) if args.what != "issues" else frozenset()
    detail = f"{args.what}, {len(rows)} found"
    return ToolOutcome({args.what: rows}, detail, known_ids=known, trusted=frozenset(trusted),
                       names=names)  # fmt: skip


# ---------------------------------------------------------------- executor

_CREATE = """mutation($input: IssueCreateInput!) {
  issueCreate(input: $input) { success issue { id identifier url } }
}"""
_ISSUE = "query($id: String!) { issue(id: $id) { id identifier url title team { id } } }"
_TEAM = """query($id: String!) {
  team(id: $id) { id members(first: 250) { nodes { id active } } }
}"""


class LinearExecutor:
    kinds = frozenset({ActionKind.LINEAR_ISSUE_CREATE})

    def __init__(self, gql: LinearGraphQL | None = None) -> None:
        self._gql = gql or LinearGraphQL()

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        p = _payload(action)
        assert token is not None  # reason: Linear actions always resolve a connection
        try:
            data = await self._gql.run(token, _TEAM, {"id": p.team_id})
        except NotFound:
            return Preflight.stale("That Linear team no longer exists or you lost access.")
        team = obj(data.get("team"))
        if not team:
            return Preflight.stale("That Linear team no longer exists or you lost access.")
        if p.assignee_id:
            members = {
                _s(m.get("id")) for m in objs(obj(team.get("members")).get("nodes"))
                if m.get("active") is not False
            }  # fmt: skip
            if p.assignee_id not in members:
                who = p.assignee_name or "The assignee"
                return Preflight.stale(f"{who} is no longer in that team. Pick someone else.")
        return Preflight.passed()

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        p = _payload(action)
        assert token is not None
        issue_input: dict[str, Any] = {
            "id": str(action.id),  # our id: a resend can't create a second issue
            "teamId": p.team_id,
            "title": p.title,
            "description": p.description or None,
            "priority": p.priority,
        }
        if p.assignee_id:
            issue_input["assigneeId"] = p.assignee_id
        if p.label_ids:
            issue_input["labelIds"] = list(p.label_ids)
        if p.project_id:
            issue_input["projectId"] = p.project_id
        if p.due_date:
            issue_input["dueDate"] = p.due_date.isoformat()
        data = await self._gql.run(
            token, _CREATE, {"input": issue_input}, capability="issue.create"
        )
        created = obj(data.get("issueCreate"))
        if created.get("success") is not True:
            raise ConnectorError("Linear didn't create the issue.", retryable=False,
                                 connector=NAME)  # fmt: skip
        try:
            found = await self.find(token, action)
        except AppError as e:  # already written
            raise OutcomeUnknown("Linear hasn't confirmed the new issue yet.") from e
        if found is None:  # created but not readable yet: let the verify job settle it
            raise OutcomeUnknown("Linear hasn't confirmed the new issue yet.")
        return found

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        try:
            data = await self._gql.run(token, _ISSUE, {"id": str(action.id)})
        except NotFound:
            return None  # never created; any other error stays an error
        issue = obj(data.get("issue"))
        if not issue or _s(issue.get("id")) != str(action.id):
            return None
        ident = _s(issue.get("identifier"))
        return ExecutionResult(
            external_id=ident, url=_s(issue.get("url")) or None, summary=f"Created {ident}"
        )


def _payload(action: Action) -> LinearIssueCreate:
    p = action.typed_payload()
    if not isinstance(p, LinearIssueCreate):
        raise ValidationFailed("This isn't a Linear issue.")
    return p
