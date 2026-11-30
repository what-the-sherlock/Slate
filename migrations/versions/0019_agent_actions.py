"""Agent actions (ADR-0046): plans, proposed actions, their event timeline and questions.

* ``action_plans`` groups what one agent turn prepared. It belongs to a membership
  (leaving the workspace deletes it) and to a chat (purging the chat deletes it).
* ``actions`` holds one proposal: a typed payload, its SHA-256 (approval binds to it), a
  version bumped by every edit, and a provider idempotency key (UNIQUE) so a write is
  sent at most once. Status changes go through the domain state machine; the CHECKs here
  only keep values in range.
* ``action_events`` is the append-only timeline and audit trail: hashes, statuses and
  error codes, never content.
* ``questions`` are the agent's clarifying questions (the ChoiceCard).

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = (
    "'text.prepare', 'linear.issue.create', 'linear.issue.update', 'gmail.draft.create',"
    " 'gmail.draft.send', 'calendar.event.create', 'discord.message.send'"
)
_STATUSES = (
    "'proposed', 'executing', 'succeeded', 'failed', 'unknown', 'rejected', 'expired',"
    " 'superseded'"
)
_EVENTS = (
    "'propose', 'edit', 'claim', 'reject', 'expire', 'supersede', 'preflight_failed',"
    " 'succeed', 'fail', 'lose', 'verified_found', 'verified_missing', 'retry'"
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE action_plans (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workspace_id uuid NOT NULL,
            user_id      uuid NOT NULL,
            session_id   uuid REFERENCES chat_sessions(id) ON DELETE CASCADE,
            message_id   uuid REFERENCES messages(id) ON DELETE SET NULL,
            title        text NOT NULL DEFAULT '' CHECK (length(title) <= 255),
            status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'cancelled')),
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id, user_id)
                REFERENCES memberships (workspace_id, user_id) ON DELETE CASCADE
        );
        CREATE INDEX action_plans_session_idx ON action_plans (session_id);
        CREATE INDEX action_plans_owner_idx ON action_plans (workspace_id, user_id, created_at);

        CREATE TABLE actions (
            id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            plan_id         uuid NOT NULL REFERENCES action_plans(id) ON DELETE CASCADE,
            workspace_id    uuid NOT NULL,
            user_id         uuid NOT NULL,
            kind            text NOT NULL CHECK (kind IN ({_KINDS})),
            risk            text NOT NULL CHECK (risk IN ('prepare', 'write', 'notify', 'send')),
            status          text NOT NULL DEFAULT 'proposed' CHECK (status IN ({_STATUSES})),
            stale           boolean NOT NULL DEFAULT false,
            stale_reason    text,
            ordinal         smallint NOT NULL DEFAULT 0 CHECK (ordinal BETWEEN 0 AND 20),
            depends_on      uuid[] NOT NULL DEFAULT '{{}}',
            payload         jsonb,
            payload_hash    bytea NOT NULL CHECK (length(payload_hash) = 32),
            version         integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            evidence        jsonb NOT NULL DEFAULT '[]'::jsonb,
            assumptions     jsonb NOT NULL DEFAULT '[]'::jsonb,
            missing         text[] NOT NULL DEFAULT '{{}}',
            flags           jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            connection_id   uuid REFERENCES connections(id) ON DELETE SET NULL,
            preconditions   jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            idempotency_key text NOT NULL UNIQUE CHECK (length(idempotency_key) <= 200),
            approved_hash   bytea,
            approved_version integer,
            approved_at     timestamptz,
            attempts        smallint NOT NULL DEFAULT 0,
            result          jsonb,
            error_code      text,
            error           text CHECK (length(error) <= 500),
            expires_at      timestamptz NOT NULL,
            executed_at     timestamptz,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id, user_id)
                REFERENCES memberships (workspace_id, user_id) ON DELETE CASCADE,
            CHECK (status NOT IN ('executing', 'succeeded', 'unknown')
                   OR approved_hash IS NOT NULL)
        );
        CREATE INDEX actions_plan_idx ON actions (plan_id, ordinal);
        CREATE INDEX actions_pending_idx ON actions (workspace_id, user_id, updated_at)
            WHERE status IN ('proposed', 'failed', 'unknown');
        CREATE INDEX actions_unknown_idx ON actions (updated_at) WHERE status = 'unknown';

        CREATE TABLE action_events (
            id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            action_id    uuid NOT NULL REFERENCES actions(id) ON DELETE CASCADE,
            workspace_id uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            actor_id     uuid REFERENCES users(id) ON DELETE SET NULL,
            event        text NOT NULL CHECK (event IN ({_EVENTS})),
            from_status  text CHECK (from_status IN ({_STATUSES})),
            to_status    text NOT NULL CHECK (to_status IN ({_STATUSES})),
            payload_hash bytea,
            detail       jsonb NOT NULL DEFAULT '{{}}'::jsonb,
            created_at   timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX action_events_action_idx ON action_events (action_id, id);

        CREATE TABLE questions (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            plan_id      uuid NOT NULL REFERENCES action_plans(id) ON DELETE CASCADE,
            workspace_id uuid NOT NULL,
            user_id      uuid NOT NULL,
            prompt       text NOT NULL CHECK (length(prompt) BETWEEN 1 AND 500),
            options      jsonb NOT NULL DEFAULT '[]'::jsonb,
            allow_custom boolean NOT NULL DEFAULT true,
            answer       jsonb,
            answered_at  timestamptz,
            expires_at   timestamptz NOT NULL,
            created_at   timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (workspace_id, user_id)
                REFERENCES memberships (workspace_id, user_id) ON DELETE CASCADE
        );
        CREATE INDEX questions_plan_idx ON questions (plan_id, created_at);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE questions;
        DROP TABLE action_events;
        DROP TABLE actions;
        DROP TABLE action_plans;
        """
    )
