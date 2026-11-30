"""ActionStore over Postgres (ADR-0046, migration 0019).

Every user-facing query filters workspace *and* user. ``change`` is one compare-and-set:

    UPDATE actions SET ... WHERE id = :id AND workspace_id = :ws AND user_id = :u
      AND status = :expect [AND version = :v] [AND payload_hash = :h]
      [AND expires_at > :now] [AND NOT stale]
    RETURNING ...

and inserts its ``action_events`` row in the same transaction (a CTE), so the timeline
can't miss a move. Columns that ``Change.set`` may write are whitelisted here.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text

from core.adapters.postgres.uow import UnitOfWork
from core.domain.actions import (
    Action,
    ActionEvent,
    ActionKind,
    ChoiceOption,
    Event,
    Plan,
    Question,
    RiskTier,
    Status,
)
from core.domain.ids import ChatSessionId, MessageId, UserId, WorkspaceId
from core.ports.actions import Change, NewAction

_COLS = (
    "id, plan_id, workspace_id, user_id, kind, risk, status, stale, stale_reason, ordinal,"
    " depends_on, payload, payload_hash, version, evidence, assumptions, missing, flags,"
    " connection_id, preconditions, idempotency_key, result, error_code, error, attempts,"
    " expires_at, approved_hash, approved_version, approved_at, executed_at, created_at,"
    " updated_at"
)
# Column -> SQL cast for the values Change.set may write.
_SETTABLE: dict[str, str] = {
    "payload": "jsonb", "payload_hash": "bytea", "version": "int", "missing": "text[]",
    "flags": "jsonb", "risk": "text", "stale": "boolean", "stale_reason": "text",
    "error_code": "text", "error": "text", "approved_hash": "bytea",
    "approved_version": "int", "approved_at": "timestamptz", "attempts": "smallint",
    "connection_id": "uuid", "result": "jsonb", "executed_at": "timestamptz",
}  # fmt: skip
_JSON = frozenset({"payload", "flags", "result"})
_PLAN_COLS = "id, workspace_id, user_id, session_id, message_id, title, status, created_at"
_Q_COLS = "id, plan_id, prompt, options, allow_custom, answer, answered_at, expires_at, created_at"


class PostgresActionStore:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def create_plan(
        self, ws: WorkspaceId, user: UserId, *, session_id: ChatSessionId | None,
        message_id: MessageId | None, title: str,
    ) -> Plan:  # fmt: skip
        sql = (
            "INSERT INTO action_plans (workspace_id, user_id, session_id, message_id, title)"  # noqa: S608
            f" VALUES (:ws, :u, :s, :m, :t) RETURNING {_PLAN_COLS}"
        )
        params = {"ws": ws, "u": user, "s": session_id, "m": message_id, "t": title}
        async with self._uow() as s:
            row = (await s.execute(text(sql), params)).mappings().one()
        return _plan(row)

    async def attach_message(
        self, ws: WorkspaceId, user: UserId, plan_id: UUID, message_id: MessageId
    ) -> None:
        async with self._uow() as s:
            await s.execute(
                text(
                    "UPDATE action_plans SET message_id = :m, updated_at = now()"
                    " WHERE id = :id AND workspace_id = :ws AND user_id = :u"
                ),
                {"m": message_id, "id": plan_id, "ws": ws, "u": user},
            )

    async def add(self, action: NewAction) -> Action:
        a = action
        sql = (
            "WITH ins AS (INSERT INTO actions (id, plan_id, workspace_id, user_id, kind, risk,"  # noqa: S608
            " ordinal, depends_on, payload, payload_hash, evidence, assumptions, missing, flags,"
            " connection_id, preconditions, idempotency_key, expires_at)"
            " VALUES (:id, :plan, :ws, :u, :kind, :risk, :ord, CAST(:deps AS uuid[]),"
            " CAST(:payload AS jsonb), :hash, CAST(:evidence AS jsonb),"
            " CAST(:assumptions AS jsonb), CAST(:missing AS text[]), CAST(:flags AS jsonb),"
            " :conn, CAST(:pre AS jsonb), :key, :exp)"
            f" RETURNING {_COLS}),"
            " ev AS (INSERT INTO action_events (action_id, workspace_id, actor_id, event,"
            " to_status, payload_hash) SELECT id, workspace_id, user_id, 'propose', status,"
            " payload_hash FROM ins)"
            " SELECT * FROM ins"
        )
        params = {
            "id": a.id, "plan": a.plan_id, "ws": a.workspace_id, "u": a.user_id,
            "kind": a.kind.value, "risk": a.risk.value, "ord": a.ordinal,
            "deps": [str(d) for d in a.depends_on], "payload": json.dumps(a.payload),
            "hash": a.payload_hash, "evidence": json.dumps(a.evidence),
            "assumptions": json.dumps(a.assumptions), "missing": list(a.missing),
            "flags": json.dumps(a.flags), "conn": a.connection_id,
            "pre": json.dumps(a.preconditions), "key": a.idempotency_key, "exp": a.expires_at,
        }  # fmt: skip
        async with self._uow() as s:
            row = (await s.execute(text(sql), params)).mappings().one()
        return _action(row)

    async def get(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> Action | None:
        sql = f"SELECT {_COLS} FROM actions WHERE id = :id AND workspace_id = :ws AND user_id = :u"  # noqa: S608
        async with self._uow() as s:
            row = (
                (await s.execute(text(sql), {"id": action_id, "ws": ws, "u": user}))
                .mappings()
                .first()
            )
        return _action(row) if row else None

    async def by_id(self, action_id: UUID) -> Action | None:
        sql = f"SELECT {_COLS} FROM actions WHERE id = :id"  # noqa: S608
        async with self._uow() as s:
            row = (await s.execute(text(sql), {"id": action_id})).mappings().first()
        return _action(row) if row else None

    async def change(
        self, ws: WorkspaceId, user: UserId, action_id: UUID, c: Change
    ) -> Action | None:
        sets = ["status = :to", "updated_at = now()"]
        params: dict[str, Any] = {
            "id": action_id, "ws": ws, "u": user, "expect": c.expect.value, "to": c.to.value,
            "event": c.event.value, "actor": c.actor, "detail": json.dumps(c.detail),
        }  # fmt: skip
        for i, (col, value) in enumerate(sorted(c.set.items())):
            cast = _SETTABLE.get(col)
            if cast is None:
                raise ValueError(f"actions.{col} can't be changed")
            key = f"v{i}"
            sets.append(f"{col} = CAST(:{key} AS {cast})")
            params[key] = _bind(col, value)
        where = ["id = :id", "workspace_id = :ws", "user_id = :u", "status = :expect"]
        if c.version is not None:
            where.append("version = :version")
            params["version"] = c.version
        if c.payload_hash is not None:
            where.append("payload_hash = :hash")
            params["hash"] = c.payload_hash
        if c.unexpired_at is not None:
            where.append("expires_at > :now")
            params["now"] = c.unexpired_at
        if c.not_stale:
            where.append("NOT stale")
        sql = (
            f"WITH up AS (UPDATE actions SET {', '.join(sets)}"  # noqa: S608 (whitelisted)
            f" WHERE {' AND '.join(where)} RETURNING {_COLS}),"
            " ev AS (INSERT INTO action_events (action_id, workspace_id, actor_id, event,"
            " from_status, to_status, payload_hash, detail)"
            " SELECT id, workspace_id, CAST(:actor AS uuid), CAST(:event AS text),"
            " CAST(:expect AS text), status, payload_hash,"
            " CAST(:detail AS jsonb) FROM up)"
            " SELECT * FROM up"
        )
        async with self._uow() as s:
            row = (await s.execute(text(sql), params)).mappings().first()
        return _action(row) if row else None

    async def plan(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> Plan | None:
        sql = (
            f"SELECT {_PLAN_COLS} FROM action_plans"  # noqa: S608
            " WHERE id = :id AND workspace_id = :ws AND user_id = :u"
        )
        async with self._uow() as s:
            row = (
                (await s.execute(text(sql), {"id": plan_id, "ws": ws, "u": user}))
                .mappings()
                .first()
            )
        return _plan(row) if row else None

    async def plan_actions(self, ws: WorkspaceId, user: UserId, plan_id: UUID) -> list[Action]:
        sql = (
            f"SELECT {_COLS} FROM actions WHERE plan_id = :p"  # noqa: S608
            " AND workspace_id = :ws AND user_id = :u ORDER BY ordinal, created_at"
        )
        async with self._uow() as s:
            rows = (
                (await s.execute(text(sql), {"p": plan_id, "ws": ws, "u": user})).mappings().all()
            )
        return [_action(r) for r in rows]

    async def pending(self, ws: WorkspaceId, user: UserId, *, limit: int) -> list[Action]:
        sql = (
            f"SELECT {_COLS} FROM actions WHERE workspace_id = :ws AND user_id = :u"  # noqa: S608
            " AND status IN ('proposed', 'failed', 'unknown')"
            " ORDER BY updated_at DESC LIMIT :n"
        )
        async with self._uow() as s:
            rows = (
                (await s.execute(text(sql), {"ws": ws, "u": user, "n": min(limit, 100)}))
                .mappings()
                .all()
            )
        return [_action(r) for r in rows]

    async def for_session(
        self, ws: WorkspaceId, user: UserId, session_id: ChatSessionId
    ) -> tuple[list[Plan], list[Action], list[Question]]:
        params = {"ws": ws, "u": user, "s": session_id}
        own = "workspace_id = :ws AND user_id = :u"
        plans_sql = (
            f"SELECT {_PLAN_COLS} FROM action_plans WHERE {own} AND session_id = :s"  # noqa: S608
            " ORDER BY created_at"
        )
        in_plans = f"plan_id IN (SELECT id FROM action_plans WHERE {own} AND session_id = :s)"  # noqa: S608
        actions_sql = (
            f"SELECT {_COLS} FROM actions WHERE {own} AND {in_plans}"  # noqa: S608
            " ORDER BY created_at, ordinal"
        )
        q_sql = f"SELECT {_Q_COLS} FROM questions WHERE {own} AND {in_plans} ORDER BY created_at"  # noqa: S608
        async with self._uow() as s:
            plans = (await s.execute(text(plans_sql), params)).mappings().all()
            actions = (await s.execute(text(actions_sql), params)).mappings().all()
            questions = (await s.execute(text(q_sql), params)).mappings().all()
        return (
            [_plan(r) for r in plans],
            [_action(r) for r in actions],
            [_question(r) for r in questions],
        )

    async def events(self, ws: WorkspaceId, user: UserId, action_id: UUID) -> list[ActionEvent]:
        sql = (
            "SELECT e.id, e.action_id, e.event, e.from_status, e.to_status, e.detail,"
            " e.created_at FROM action_events e JOIN actions a ON a.id = e.action_id"
            " WHERE e.action_id = :id AND a.workspace_id = :ws AND a.user_id = :u"
            " ORDER BY e.id"
        )
        async with self._uow() as s:
            rows = (
                (await s.execute(text(sql), {"id": action_id, "ws": ws, "u": user}))
                .mappings()
                .all()
            )
        return [
            ActionEvent(
                id=int(r["id"]),
                action_id=r["action_id"],
                event=Event(r["event"]),
                from_status=Status(r["from_status"]) if r["from_status"] else None,
                to_status=Status(r["to_status"]),
                detail=dict(r["detail"] or {}),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def add_question(
        self, ws: WorkspaceId, user: UserId, plan_id: UUID, *, prompt: str,
        options: Sequence[ChoiceOption], allow_custom: bool, expires_at: datetime,
    ) -> Question:  # fmt: skip
        sql = (
            "INSERT INTO questions (plan_id, workspace_id, user_id, prompt, options,"  # noqa: S608
            " allow_custom, expires_at)"
            " SELECT :p, :ws, :u, :prompt, CAST(:opts AS jsonb), :custom, :exp"
            " WHERE EXISTS (SELECT 1 FROM action_plans WHERE id = :p AND workspace_id = :ws"
            " AND user_id = :u)"
            f" RETURNING {_Q_COLS}"
        )
        opts = [{"id": o.id, "label": o.label, "detail": o.detail} for o in options]
        params = {
            "p": plan_id, "ws": ws, "u": user, "prompt": prompt, "opts": json.dumps(opts),
            "custom": allow_custom, "exp": expires_at,
        }  # fmt: skip
        async with self._uow() as s:
            row = (await s.execute(text(sql), params)).mappings().one()
        return _question(row)

    async def question(self, ws: WorkspaceId, user: UserId, question_id: UUID) -> Question | None:
        sql = (
            f"SELECT {_Q_COLS} FROM questions"  # noqa: S608
            " WHERE id = :id AND workspace_id = :ws AND user_id = :u"
        )
        async with self._uow() as s:
            row = (
                (await s.execute(text(sql), {"id": question_id, "ws": ws, "u": user}))
                .mappings()
                .first()
            )
        return _question(row) if row else None

    async def answer_question(
        self, ws: WorkspaceId, user: UserId, question_id: UUID, answer: dict[str, object],
        now: datetime,
    ) -> Question | None:  # fmt: skip
        sql = (
            "UPDATE questions SET answer = CAST(:a AS jsonb), answered_at = :now"  # noqa: S608
            " WHERE id = :id AND workspace_id = :ws AND user_id = :u"
            " AND answered_at IS NULL AND expires_at > :now"
            f" RETURNING {_Q_COLS}"
        )
        params = {"a": json.dumps(answer), "now": now, "id": question_id, "ws": ws, "u": user}
        async with self._uow() as s:
            row = (await s.execute(text(sql), params)).mappings().first()
        return _question(row) if row else None

    async def expire_due(self, now: datetime) -> int:
        sql = (
            "WITH up AS (UPDATE actions SET status = 'expired', updated_at = now()"
            " WHERE status = 'proposed' AND expires_at <= :now"
            " RETURNING id, workspace_id, payload_hash),"
            " ev AS (INSERT INTO action_events (action_id, workspace_id, event, from_status,"
            " to_status, payload_hash) SELECT id, workspace_id, 'expire', 'proposed',"
            " 'expired', payload_hash FROM up)"
            " SELECT count(*) FROM up"
        )
        async with self._uow() as s:
            return int((await s.execute(text(sql), {"now": now})).scalar_one())

    async def mark_stuck(self, before: datetime) -> list[Action]:
        sql = (
            "WITH up AS (UPDATE actions SET status = 'unknown', updated_at = now(),"  # noqa: S608
            " error_code = 'outcome-unknown' WHERE status = 'executing' AND updated_at < :before"
            f" RETURNING {_COLS}),"
            " ev AS (INSERT INTO action_events (action_id, workspace_id, event, from_status,"
            " to_status, payload_hash) SELECT id, workspace_id, 'lose', 'executing',"
            " 'unknown', payload_hash FROM up) SELECT * FROM up"
        )
        async with self._uow() as s:
            rows = (await s.execute(text(sql), {"before": before})).mappings().all()
        return [_action(r) for r in rows]

    async def clear_payloads(self, before: datetime) -> int:
        sql = (
            "UPDATE actions SET payload = NULL, evidence = '[]'::jsonb,"
            " assumptions = '[]'::jsonb"
            " WHERE payload IS NOT NULL AND updated_at < :before"
            " AND status IN ('succeeded', 'rejected', 'expired', 'superseded')"
        )
        async with self._uow() as s:
            result = await s.execute(text(sql), {"before": before})
        return int(getattr(result, "rowcount", 0) or 0)


def _bind(col: str, value: object) -> object:
    if col in _JSON:
        return None if value is None else json.dumps(value)
    if col == "missing":
        items: list[object] = list(value) if isinstance(value, (list, tuple)) else []  # pyright: ignore[reportUnknownArgumentType]
        return [str(v) for v in items]
    return value


def _action(r: Any) -> Action:  # reason: RowMapping values are Any
    return Action(
        id=r["id"], plan_id=r["plan_id"], workspace_id=WorkspaceId(r["workspace_id"]),
        user_id=UserId(r["user_id"]), kind=ActionKind(r["kind"]), risk=RiskTier(r["risk"]),
        status=Status(r["status"]), stale=bool(r["stale"]), stale_reason=r["stale_reason"],
        ordinal=int(r["ordinal"]), depends_on=tuple(r["depends_on"] or ()),
        payload=r["payload"], payload_hash=bytes(r["payload_hash"]), version=int(r["version"]),
        evidence=list(r["evidence"] or []), assumptions=list(r["assumptions"] or []),
        missing=list(r["missing"] or []), flags=dict(r["flags"] or {}),
        connection_id=r["connection_id"], preconditions=dict(r["preconditions"] or {}),
        idempotency_key=r["idempotency_key"], result=r["result"], error_code=r["error_code"],
        error=r["error"], attempts=int(r["attempts"]), expires_at=r["expires_at"],
        approved_hash=bytes(r["approved_hash"]) if r["approved_hash"] is not None else None,
        approved_version=r["approved_version"], approved_at=r["approved_at"],
        executed_at=r["executed_at"], created_at=r["created_at"], updated_at=r["updated_at"],
    )  # fmt: skip


def _plan(r: Any) -> Plan:  # reason: RowMapping values are Any
    return Plan(
        id=r["id"], workspace_id=WorkspaceId(r["workspace_id"]), user_id=UserId(r["user_id"]),
        session_id=r["session_id"], message_id=r["message_id"], title=r["title"],
        status=r["status"], created_at=r["created_at"],
    )  # fmt: skip


def _question(r: Any) -> Question:  # reason: RowMapping values are Any
    raw: list[dict[str, Any]] = list(r["options"] or [])
    return Question(
        id=r["id"], plan_id=r["plan_id"], prompt=r["prompt"],
        options=tuple(
            ChoiceOption(id=str(o.get("id", "")), label=str(o.get("label", "")),
                         detail=str(o.get("detail", "")))
            for o in raw
        ),
        allow_custom=bool(r["allow_custom"]), answer=r["answer"], answered_at=r["answered_at"],
        expires_at=r["expires_at"], created_at=r["created_at"],
    )  # fmt: skip
