"""Changing existing Linear issues for agent actions (ADR-0046): update and comment.

* ``LinearIssue`` is the agent's ``linear_issue`` lookup: one issue's current values, the
  states its team allows, and ``updatedAt``. A proposal may only change an issue this
  returned, and carries those values as its "before" and its precondition.
* ``LinearUpdateExecutor`` sets the fields once. If the issue changed since it was read,
  nothing is written. The result is the issue re-read with every requested value in place.
* ``LinearCommentExecutor`` posts a comment under our id (the action's), so a resend can't
  post twice.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.adapters.linear.graphql import LinearGraphQL
from core.adapters.oauth.jsonutil import obj, objs, text
from core.domain.actions import (
    Action,
    ActionKind,
    ExecutionResult,
    LinearCommentCreate,
    LinearIssueUpdate,
    Preflight,
)
from core.domain.agent import ToolOutcome, ToolSpec
from core.domain.auth import Identity
from core.domain.errors import AppError, ConnectorError, NotFound, OutcomeUnknown, ValidationFailed
from core.ports.actions import ActionAccess

ISSUE = """query($id: String!) {
  issue(id: $id) {
    id identifier title url updatedAt priority priorityLabel dueDate
    state { id name } assignee { id name }
    team { id name states(first: 30) { nodes { id name type } } }
  }
}"""
UPDATE = """mutation($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) { success }
}"""
COMMENT = """mutation($input: CommentCreateInput!) {
  commentCreate(input: $input) { success }
}"""
FIND_COMMENT = "query($id: String!) { comment(id: $id) { id url issue { identifier } } }"
QUERIES = {"issue": ISSUE, "update": UPDATE, "comment": COMMENT, "find_comment": FIND_COMMENT}

SPEC = ToolSpec(
    "linear_issue",
    "Read one Linear issue as it is now (by identifier such as ENG-12): its id, status, "
    "assignee, priority, due date and the statuses its team allows. Call this before "
    "proposing an update or a comment.",
    {
        "type": "object",
        "properties": {"identifier": {"type": "string"}},
        "required": ["identifier"],
        "additionalProperties": False,
    },
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]{0,6}-\d{1,6}$")


class LinearIssue:
    provider = "linear"

    def __init__(self, access: ActionAccess, gql: LinearGraphQL | None = None) -> None:
        self._access = access
        self._gql = gql or LinearGraphQL()

    @property
    def spec(self) -> ToolSpec:
        return SPEC

    async def run(self, identity: Identity, arguments: str) -> ToolOutcome:
        try:
            args = _Args.model_validate(obj(json.loads(arguments or "{}")))
        except (ValueError, ValidationError) as e:
            raise ValidationFailed("Give one issue identifier, such as ENG-12.") from e
        cid = await self._access.connection_for(
            identity.workspace_id, identity.user_id, "linear", "read"
        )
        token = await self._access.access_token(cid)
        issue = obj((await self._gql.run(token, ISSUE, {"id": args.identifier})).get("issue"))
        issue_id = text(issue.get("id"))
        if issue_id is None:
            raise NotFound("Linear has no such issue.")
        states = objs(obj(obj(issue.get("team")).get("states")).get("nodes"))
        names = {str(s.get("id")): str(s.get("name")) for s in states}
        assignee = obj(issue.get("assignee"))
        if text(assignee.get("id")):
            names[str(assignee["id"])] = str(assignee.get("name"))
        record: dict[str, object] = {
            "identifier": text(issue.get("identifier")) or args.identifier,
            "updated_at": text(issue.get("updatedAt")) or "",
            "before": {
                "state_id": text(obj(issue.get("state")).get("name")),
                "assignee_id": text(assignee.get("name")) or "Unassigned",
                "priority": text(issue.get("priorityLabel")),
                "due_date": text(issue.get("dueDate")) or "None",
            },
            "title": text(issue.get("title")) or "",
        }
        result = {
            "id": issue_id, "identifier": record["identifier"], "title": record["title"],
            "now": record["before"], "states": [{"id": i, "name": names[i]} for i in names
                                                if i != assignee.get("id")],
        }  # fmt: skip
        return ToolOutcome(
            result, str(record["identifier"]), known_ids=frozenset({issue_id, *names}),
            names=names, records={issue_id: record},
        )  # fmt: skip


async def _read(gql: LinearGraphQL, token: str, issue_id: str) -> dict[str, Any] | None:
    try:
        issue = obj((await gql.run(token, ISSUE, {"id": issue_id})).get("issue"))
    except NotFound:
        return None
    return issue or None


def _unchanged(issue: Mapping[str, Any] | None, action: Action) -> Preflight:
    if issue is None:
        return Preflight.stale("That Linear issue no longer exists.")
    expected = str(action.preconditions.get("updated_at") or "")
    if not expected or text(issue.get("updatedAt")) != expected:
        return Preflight.stale("The issue changed in Linear since this was prepared.")
    return Preflight.passed()


class LinearUpdateExecutor:
    kinds = frozenset({ActionKind.LINEAR_ISSUE_UPDATE})

    def __init__(self, gql: LinearGraphQL | None = None) -> None:
        self._gql = gql or LinearGraphQL()

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        assert token is not None  # reason: Linear actions always resolve a connection
        return _unchanged(await _read(self._gql, token, _update(action).issue_id), action)

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        assert token is not None
        p = _update(action)
        change: dict[str, Any] = {}
        if p.state_id:
            change["stateId"] = p.state_id
        if p.assignee_id:
            change["assigneeId"] = p.assignee_id
        if p.priority is not None:
            change["priority"] = p.priority
        if p.due_date:
            change["dueDate"] = p.due_date.isoformat()
        data = await self._gql.run(
            token, UPDATE, {"id": p.issue_id, "input": change}, capability="issue.update"
        )
        if obj(data.get("issueUpdate")).get("success") is not True:
            raise ConnectorError("Linear didn't update it.", retryable=False, connector="Linear")
        try:
            found = await self.find(token, action)
        except AppError as e:  # already written
            raise OutcomeUnknown("Linear hasn't confirmed the update yet.") from e
        if found is None:
            raise OutcomeUnknown("Linear hasn't confirmed the update yet.")
        return found

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        p = _update(action)
        issue = await _read(self._gql, token, p.issue_id)
        if issue is None:
            return None
        applied = (
            (not p.state_id or obj(issue.get("state")).get("id") == p.state_id)
            and (not p.assignee_id or obj(issue.get("assignee")).get("id") == p.assignee_id)
            and (p.priority is None or issue.get("priority") == p.priority)
            and (not p.due_date or issue.get("dueDate") == p.due_date.isoformat())
        )
        if not applied:
            return None
        ident = text(issue.get("identifier")) or p.identifier
        return ExecutionResult(ident, text(issue.get("url")), f"Updated {ident}")


class LinearCommentExecutor:
    kinds = frozenset({ActionKind.LINEAR_COMMENT_CREATE})

    def __init__(self, gql: LinearGraphQL | None = None) -> None:
        self._gql = gql or LinearGraphQL()

    async def preflight(self, token: str | None, action: Action) -> Preflight:
        assert token is not None
        issue = await _read(self._gql, token, _comment(action).issue_id)
        # A comment adds to the issue, so a newer update doesn't make it wrong.
        return (
            Preflight.passed() if issue else Preflight.stale("That Linear issue no longer exists.")
        )

    async def execute(self, token: str | None, action: Action) -> ExecutionResult:
        assert token is not None
        p = _comment(action)
        data = await self._gql.run(
            token, COMMENT,
            {"input": {"id": str(action.id), "issueId": p.issue_id, "body": p.body}},
            capability="issue.create",  # its scopes include comments:create
        )  # fmt: skip
        if obj(data.get("commentCreate")).get("success") is not True:
            raise ConnectorError("Linear didn't add it.", retryable=False, connector="Linear")
        try:
            found = await self.find(token, action)
        except AppError as e:  # already written
            raise OutcomeUnknown("Linear hasn't confirmed the comment yet.") from e
        if found is None:
            raise OutcomeUnknown("Linear hasn't confirmed the comment yet.")
        return found

    async def find(self, token: str | None, action: Action) -> ExecutionResult | None:
        assert token is not None
        try:
            data = await self._gql.run(token, FIND_COMMENT, {"id": str(action.id)})
        except NotFound:
            return None
        c = obj(data.get("comment"))
        if text(c.get("id")) != str(action.id):
            return None
        ident = text(obj(c.get("issue")).get("identifier")) or _comment(action).identifier
        return ExecutionResult(str(action.id), text(c.get("url")), f"Commented on {ident}")


def _update(action: Action) -> LinearIssueUpdate:
    p = action.typed_payload()
    if not isinstance(p, LinearIssueUpdate):
        raise ValidationFailed("This isn't a Linear update.")
    return p


def _comment(action: Action) -> LinearCommentCreate:
    p = action.typed_payload()
    if not isinstance(p, LinearCommentCreate):
        raise ValidationFailed("This isn't a Linear comment.")
    return p
