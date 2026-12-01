"""Agent action request and response bodies (ADR-0046).

``payload_hash`` travels as lowercase hex. An approval must send back the version and hash
the user saw; any edit in between changes both, and the approval is refused (409).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from core.domain.actions import Action, ActionEvent, Plan, Question

_HEX64 = r"^[0-9a-f]{64}$"


class ActionOut(BaseModel):
    id: UUID
    plan_id: UUID
    kind: str = Field(examples=["linear.issue.create"])
    risk: Literal["prepare", "write", "notify", "send"]
    status: Literal[
        "proposed", "executing", "succeeded", "failed", "unknown", "rejected", "expired",
        "superseded",
    ]  # fmt: skip
    stale: bool
    stale_reason: str | None
    ordinal: int
    depends_on: list[UUID]
    payload: dict[str, object] | None = Field(
        description="The proposal's fields; null once cleared (30 days after it ended)"
    )
    payload_hash: str = Field(description="SHA-256 hex; send it back to approve")
    version: int
    evidence: list[dict[str, object]]
    assumptions: list[str]
    missing: list[str] = Field(description="Fields to fill before it can be approved")
    flags: dict[str, object] = Field(
        description="unsupported: facts found in no source; suggested_recipients: addresses"
        " from document text, not added; needs_capability / needs_connection"
    )
    result: dict[str, object] | None
    error_code: str | None
    error: str | None
    blocked: str | None = Field(description="Why it can't be approved now, or null")
    expires_at: datetime
    approved_at: datetime | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, a: Action, now: datetime) -> ActionOut:
        return cls(
            id=a.id, plan_id=a.plan_id, kind=a.kind.value, risk=a.risk.value,
            status=a.status.value, stale=a.stale, stale_reason=a.stale_reason,
            ordinal=a.ordinal, depends_on=list(a.depends_on), payload=a.payload,
            payload_hash=a.payload_hash.hex(), version=a.version, evidence=a.evidence,
            assumptions=a.assumptions, missing=a.missing, flags=a.flags, result=a.result,
            error_code=a.error_code, error=a.error,
            blocked=a.approvable(now) if a.status.value == "proposed" else None,
            expires_at=a.expires_at, approved_at=a.approved_at, executed_at=a.executed_at,
            created_at=a.created_at, updated_at=a.updated_at,
        )  # fmt: skip


class ActionEventOut(BaseModel):
    event: str
    from_status: str | None
    to_status: str
    detail: dict[str, object]
    created_at: datetime

    @classmethod
    def of(cls, e: ActionEvent) -> ActionEventOut:
        return cls(
            event=e.event.value,
            from_status=e.from_status.value if e.from_status else None,
            to_status=e.to_status.value,
            detail=e.detail,
            created_at=e.created_at,
        )


class ActionDetailOut(BaseModel):
    action: ActionOut
    events: list[ActionEventOut]


class ChoiceOptionOut(BaseModel):
    id: str
    label: str
    detail: str = ""


class QuestionOut(BaseModel):
    id: UUID
    plan_id: UUID
    prompt: str
    options: list[ChoiceOptionOut]
    allow_custom: bool
    answer: dict[str, object] | None
    answered_at: datetime | None
    expires_at: datetime
    created_at: datetime

    @classmethod
    def of(cls, q: Question) -> QuestionOut:
        return cls(
            id=q.id, plan_id=q.plan_id, prompt=q.prompt,
            options=[ChoiceOptionOut(id=o.id, label=o.label, detail=o.detail) for o in q.options],
            allow_custom=q.allow_custom, answer=q.answer, answered_at=q.answered_at,
            expires_at=q.expires_at, created_at=q.created_at,
        )  # fmt: skip


class PlanOut(BaseModel):
    id: UUID
    message_id: UUID | None
    title: str
    status: str
    created_at: datetime

    @classmethod
    def of(cls, p: Plan) -> PlanOut:
        return cls(
            id=p.id, message_id=p.message_id, title=p.title, status=p.status,
            created_at=p.created_at,
        )  # fmt: skip


class SessionActionsOut(BaseModel):
    plans: list[PlanOut]
    actions: list[ActionOut]
    questions: list[QuestionOut]


class EditActionBody(BaseModel):
    version: int = Field(ge=1)
    changes: dict[str, object] = Field(min_length=1, max_length=20)


class ApproveBody(BaseModel):
    version: int = Field(ge=1)
    payload_hash: str = Field(pattern=_HEX64)


class ApproveActionBody(ApproveBody):
    confirmation: str | None = Field(
        default=None, max_length=2000, description="Sending only: from POST .../confirm"
    )


class SentOut(BaseModel):
    draft: ActionOut
    send: ActionOut | None = Field(description="Null when the draft itself couldn't be saved")


class RetryBody(BaseModel):
    confirmation: str | None = Field(default=None, max_length=2000)


class ConfirmOut(BaseModel):
    confirmation: str
    wait_s: int = Field(description="The server refuses the approval before this has passed")


class PlanStep(ApproveBody):
    action_id: UUID


class ApprovePlanBody(BaseModel):
    steps: list[PlanStep] = Field(min_length=1, max_length=10)


class AnswerBody(BaseModel):
    choice_ids: list[str] = Field(default_factory=list[str], max_length=6)
    custom: str | None = Field(default=None, max_length=500)
