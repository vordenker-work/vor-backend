"""Add CV projects, publication visibility, and application CV snapshots.

Revision ID: 0003_fp2_cv_snapshots
Revises: 0002_fp2_recruiter_job
Create Date: 2026-12-16 00:02:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0003_fp2_cv_snapshots"
down_revision: Union[str, Sequence[str], None] = "0002_fp2_recruiter_job"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "student_cvs",
        sa.Column("projects", sa.Text(), nullable=False, server_default=""),
    )
    # Existing CVs default to private until a student explicitly opts in.
    op.add_column(
        "student_cvs",
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_student_cvs_is_published", "student_cvs", ["is_published"])

    snapshot_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    # Historical applications intentionally remain NULL; never backfill from student_cvs.
    op.add_column("job_applications", sa.Column("cv_snapshot", snapshot_type, nullable=True))
    op.add_column("job_applications", sa.Column("cv_submitted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("job_applications", "cv_submitted_at")
    op.drop_column("job_applications", "cv_snapshot")
    op.drop_index("ix_student_cvs_is_published", table_name="student_cvs")
    op.drop_column("student_cvs", "is_published")
    op.drop_column("student_cvs", "projects")
