"""verification

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-28 10:43:33.049971

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "canonical_members",
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("canonical_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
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
            ["canonical_id"],
            ["jobs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    with op.batch_alter_table("canonical_members", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_canonical_members_canonical_id"),
            ["canonical_id"],
            unique=False,
        )

    op.create_table(
        "duplicate_pairs",
        sa.Column("left_id", sa.Integer(), nullable=False),
        sa.Column("right_id", sa.Integer(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("reasons", sa.String(), nullable=False),
        sa.Column("review", sa.String(), nullable=True),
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
        sa.CheckConstraint("left_id < right_id"),
        sa.ForeignKeyConstraint(
            ["left_id"],
            ["jobs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["right_id"],
            ["jobs.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("left_id", "right_id"),
    )
    with op.batch_alter_table("duplicate_pairs", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_duplicate_pairs_level"), ["level"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_duplicate_pairs_right_id"), ["right_id"], unique=False
        )

    op.create_table(
        "job_verifications",
        sa.Column("scan_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("previous", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("evidence", sa.String(), nullable=False),
        sa.Column("listed_at", sa.DateTime(), nullable=True),
        sa.Column("due", sa.DateTime(), nullable=True),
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
        sa.CheckConstraint("score BETWEEN 0 AND 100"),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scan_history.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scan_id", "job_id"),
    )
    with op.batch_alter_table("job_verifications", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_job_verifications_due"), ["due"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_job_verifications_job_id"), ["job_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_job_verifications_state"), ["state"], unique=False
        )

    with op.batch_alter_table("vacancy_extractions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("origin", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("observed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("vacancy_extractions", schema=None) as batch_op:
        batch_op.drop_column("observed_at")
        batch_op.drop_column("origin")

    with op.batch_alter_table("job_verifications", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_verifications_state"))
        batch_op.drop_index(batch_op.f("ix_job_verifications_job_id"))
        batch_op.drop_index(batch_op.f("ix_job_verifications_due"))

    op.drop_table("job_verifications")
    with op.batch_alter_table("duplicate_pairs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_duplicate_pairs_right_id"))
        batch_op.drop_index(batch_op.f("ix_duplicate_pairs_level"))

    op.drop_table("duplicate_pairs")
    with op.batch_alter_table("canonical_members", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_canonical_members_canonical_id"))

    op.drop_table("canonical_members")
