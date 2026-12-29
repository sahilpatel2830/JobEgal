"""workflow

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-28 12:48:57.028136

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: Union[str, Sequence[str], None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "workflow_stages",
        sa.Column("parent_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("child_key", sa.String(), nullable=False),
        sa.Column("scan_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("started", sa.DateTime(), nullable=True),
        sa.Column("finished", sa.DateTime(), nullable=True),
        sa.Column("summary", sa.String(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["scan_history.id"],
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scan_history.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("child_key"),
        sa.UniqueConstraint("parent_id", "name"),
        sa.UniqueConstraint("scan_id"),
    )
    with op.batch_alter_table("workflow_stages", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_workflow_stages_status"), ["status"], unique=False
        )

    op.create_table(
        "personal_tracking",
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("notes", sa.String(), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    with op.batch_alter_table("personal_tracking", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_personal_tracking_state"), ["state"], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("personal_tracking", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_personal_tracking_state"))

    op.drop_table("personal_tracking")
    with op.batch_alter_table("workflow_stages", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_workflow_stages_status"))

    op.drop_table("workflow_stages")
