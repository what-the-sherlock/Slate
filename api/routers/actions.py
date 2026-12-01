"""Agent actions (ADR-0046): the approvals inbox, edits, approval and execution.

Every route is scoped to the signed-in user's own actions (another user's id is a 404).
Mutations need CSRF and a verified email. Approving executes inline: one provider call
and a verifying re-read, well inside the function limit; an outcome that can't be
confirmed comes back as ``unknown`` and the worker settles it.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from api.deps import Container, get_container
from api.schemas.actions import (
    ActionDetailOut,
    ActionEventOut,
    ActionOut,
    AnswerBody,
    ApproveActionBody,
    ApproveBody,
    ApprovePlanBody,
    ConfirmOut,
    EditActionBody,
    PlanOut,
    QuestionOut,
    RetryBody,
    SentOut,
    SessionActionsOut,
)
from api.security import CurrentIdentity, MutatingIdentity
from core.domain.errors import UpstreamUnavailable
from core.domain.ids import ChatSessionId
from core.services.actions import ActionService, Approval

router = APIRouter(tags=["actions"])


def _service(container: Annotated[Container, Depends(get_container)]) -> ActionService:
    if container.agent_actions is None:
        raise UpstreamUnavailable("Actions aren't configured on this server.")
    return container.agent_actions


Actions = Annotated[ActionService, Depends(_service)]
Now = Annotated[Container, Depends(get_container)]


@router.get(
    "/actions", summary="Your pending actions, newest first", response_model=list[ActionOut]
)
async def pending(
    identity: CurrentIdentity, actions: Actions, container: Now,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ActionOut]:  # fmt: skip
    now = container.clock.now()
    return [ActionOut.of(a, now) for a in await actions.pending(identity, limit=limit)]


@router.get(
    "/actions/{action_id}", summary="One action with its timeline", response_model=ActionDetailOut
)
async def detail(
    action_id: UUID, identity: CurrentIdentity, actions: Actions, container: Now
) -> ActionDetailOut:
    [action] = await actions.view(identity, [await actions.get(identity, action_id)])
    events = await actions.events(identity, action_id)
    return ActionDetailOut(
        action=ActionOut.of(action, container.clock.now()),
        events=[ActionEventOut.of(e) for e in events],
    )


@router.patch(
    "/actions/{action_id}",
    summary="Edit a proposal (a new version; any earlier approval no longer applies)",
    response_model=ActionOut,
)
async def edit(
    action_id: UUID, body: EditActionBody, identity: MutatingIdentity, actions: Actions,
    container: Now,
) -> ActionOut:  # fmt: skip
    changed = await actions.edit(identity, action_id, body.version, body.changes)
    return ActionOut.of(changed, container.clock.now())


@router.post(
    "/actions/{action_id}/approve",
    summary="Approve and execute exactly this version, once",
    response_model=ActionOut,
)
async def approve(
    action_id: UUID, body: ApproveActionBody, identity: MutatingIdentity, actions: Actions,
    container: Now,
) -> ActionOut:  # fmt: skip
    done = await actions.approve(
        identity,
        Approval(action_id, body.version, bytes.fromhex(body.payload_hash), body.confirmation),
    )
    return ActionOut.of(done, container.clock.now())


@router.post(
    "/actions/{action_id}/approve-and-send",
    summary="Save an email draft and send it (needs a confirmation from /confirm)",
    response_model=SentOut,
)
async def approve_and_send(
    action_id: UUID, body: ApproveActionBody, identity: MutatingIdentity, actions: Actions,
    container: Now,
) -> SentOut:  # fmt: skip
    draft, send = await actions.approve_and_send(
        identity,
        Approval(action_id, body.version, bytes.fromhex(body.payload_hash), body.confirmation),
    )
    now = container.clock.now()
    return SentOut(draft=ActionOut.of(draft, now), send=ActionOut.of(send, now) if send else None)


@router.post(
    "/actions/{action_id}/confirm",
    summary="Confirm sending: a token usable after the Undo window, for exactly this version",
    response_model=ConfirmOut,
)
async def confirm(
    action_id: UUID, body: ApproveBody, identity: MutatingIdentity, actions: Actions
) -> ConfirmOut:
    token, wait = await actions.confirm(
        identity, Approval(action_id, body.version, bytes.fromhex(body.payload_hash))
    )
    return ConfirmOut(confirmation=token, wait_s=wait)


@router.post("/actions/{action_id}/reject", summary="Cancel a proposal", response_model=ActionOut)
async def reject(
    action_id: UUID, identity: MutatingIdentity, actions: Actions, container: Now
) -> ActionOut:
    return ActionOut.of(await actions.reject(identity, action_id), container.clock.now())


@router.post(
    "/actions/{action_id}/send",
    summary="Prepare sending a saved Gmail draft (a separate action that needs its own approval)",
    response_model=ActionOut,
)
async def prepare_send(
    action_id: UUID, identity: MutatingIdentity, actions: Actions, container: Now
) -> ActionOut:
    sent = await actions.propose_send(identity, action_id)
    [view] = await actions.view(identity, [sent])
    return ActionOut.of(view, container.clock.now())


@router.post(
    "/actions/{action_id}/retry",
    summary="Run a failed action again (same idempotency key)",
    response_model=ActionOut,
)
async def retry(
    action_id: UUID, identity: MutatingIdentity, actions: Actions, container: Now,
    body: RetryBody | None = None,
) -> ActionOut:  # fmt: skip
    done = await actions.retry(identity, action_id, body.confirmation if body else None)
    return ActionOut.of(done, container.clock.now())


@router.post(
    "/plans/{plan_id}/approve",
    summary="Approve all: each step by its own version and hash, in order, stopping at a failure",
    response_model=list[ActionOut],
)
async def approve_plan(
    plan_id: UUID, body: ApprovePlanBody, identity: MutatingIdentity, actions: Actions,
    container: Now,
) -> list[ActionOut]:  # fmt: skip
    mine = {a.id for a in await actions.plan_actions(identity, plan_id)}
    steps = [
        Approval(s.action_id, s.version, bytes.fromhex(s.payload_hash))
        for s in body.steps
        if s.action_id in mine
    ]
    await actions.approve_plan(identity, steps)
    now = container.clock.now()
    return [ActionOut.of(a, now) for a in await actions.plan_actions(identity, plan_id)]


@router.post(
    "/plans/{plan_id}/cancel", summary="Cancel every pending step", response_model=list[ActionOut]
)
async def cancel_plan(
    plan_id: UUID, identity: MutatingIdentity, actions: Actions, container: Now
) -> list[ActionOut]:
    now = container.clock.now()
    return [ActionOut.of(a, now) for a in await actions.cancel_plan(identity, plan_id)]


@router.post(
    "/questions/{question_id}/answer",
    summary="Answer the agent's question (once)",
    response_model=QuestionOut,
)
async def answer(
    question_id: UUID, body: AnswerBody, identity: MutatingIdentity, actions: Actions
) -> QuestionOut:
    return QuestionOut.of(await actions.answer(identity, question_id, body.choice_ids, body.custom))


@router.get(
    "/chat/sessions/{session_id}/actions",
    summary="A chat's plans, actions and questions (pending cards survive a reload)",
    response_model=SessionActionsOut,
)
async def session_actions(
    session_id: UUID, identity: CurrentIdentity, actions: Actions, container: Now
) -> SessionActionsOut:
    plans, found, questions = await actions.for_session(identity, ChatSessionId(session_id))
    now = container.clock.now()
    return SessionActionsOut(
        plans=[PlanOut.of(p) for p in plans],
        actions=[ActionOut.of(a, now) for a in found],
        questions=[QuestionOut.of(q) for q in questions],
    )
