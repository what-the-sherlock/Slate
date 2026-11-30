"""More agent action kinds (ADR-0046): Linear comments, and calendar reschedule and cancel.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = (
    "'text.prepare', 'linear.issue.create', 'linear.issue.update', 'gmail.draft.create',"
    " 'gmail.draft.send', 'calendar.event.create', 'discord.message.send'"
)
_NEW = "'linear.comment.create', 'calendar.event.update', 'calendar.event.cancel'"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE actions DROP CONSTRAINT actions_kind_check;
        ALTER TABLE actions ADD CONSTRAINT actions_kind_check CHECK (kind IN ({_OLD}, {_NEW}));
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DELETE FROM actions WHERE kind IN ({_NEW});
        ALTER TABLE actions DROP CONSTRAINT actions_kind_check;
        ALTER TABLE actions ADD CONSTRAINT actions_kind_check CHECK (kind IN ({_OLD}));
        """
    )
