"""matching

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-28 11:08:25.471273

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: Union[str, Sequence[str], None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "candidate_profiles",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    with op.batch_alter_table("candidate_profiles", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_candidate_profiles_archived"), ["archived"], unique=False
        )

    op.create_table(
        "cv_versions",
        sa.Column("profile_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column("preferences", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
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
            ["profile_id"], ["candidate_profiles.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("profile_id", "number"),
    )
    with op.batch_alter_table("cv_versions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_cv_versions_digest"), ["digest"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_cv_versions_profile_id"), ["profile_id"], unique=False
        )

    op.create_table(
        "job_requirements",
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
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
        sa.UniqueConstraint("fingerprint"),
    )
    with op.batch_alter_table("job_requirements", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_job_requirements_job_id"), ["job_id"], unique=False
        )

    op.create_table(
        "match_history",
        sa.Column("revision_id", sa.Integer(), nullable=False),
        sa.Column("requirement_id", sa.Integer(), nullable=False),
        sa.Column("match_id", sa.Integer(), nullable=False),
        sa.Column("scan_id", sa.Integer(), nullable=False),
        sa.Column("config", sa.String(), nullable=False),
        sa.Column("coverage", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(["match_id"], ["job_matches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["requirement_id"],
            ["job_requirements.id"],
        ),
        sa.ForeignKeyConstraint(
            ["revision_id"], ["cv_versions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scan_history.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("match_id"),
        sa.UniqueConstraint("revision_id", "requirement_id", "config"),
    )
    with op.batch_alter_table("match_history", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_match_history_requirement_id"),
            ["requirement_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_match_history_revision_id"), ["revision_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_match_history_scan_id"), ["scan_id"], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("match_history", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_match_history_scan_id"))
        batch_op.drop_index(batch_op.f("ix_match_history_revision_id"))
        batch_op.drop_index(batch_op.f("ix_match_history_requirement_id"))

    op.drop_table("match_history")
    with op.batch_alter_table("job_requirements", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_requirements_job_id"))

    op.drop_table("job_requirements")
    with op.batch_alter_table("cv_versions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_cv_versions_profile_id"))
        batch_op.drop_index(batch_op.f("ix_cv_versions_digest"))

    op.drop_table("cv_versions")
    with op.batch_alter_table("candidate_profiles", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_candidate_profiles_archived"))

    op.drop_table("candidate_profiles")
