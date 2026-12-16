"""Add recruiter company fields, job skills array, and recruiter/application indexes.

Revision ID: 0002_fp2_recruiter_job
Revises: 0001_baseline
Create Date: 2026-12-16 00:01:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002_fp2_recruiter_job"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("recruiters", sa.Column("company_name", sa.String(length=255), nullable=True))
    op.add_column("recruiters", sa.Column("company_location", sa.String(length=255), nullable=True))
    op.add_column("recruiters", sa.Column("company_website", sa.String(length=255), nullable=True))

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.add_column(
            "jobs",
            sa.Column(
                "skills",
                postgresql.ARRAY(sa.Text()),
                nullable=False,
                server_default=sa.text("'{}'::text[]"),
            ),
        )
    else:
        op.add_column(
            "jobs",
            sa.Column(
                "skills",
                sa.JSON(),
                nullable=False,
                server_default="[]",
            ),
        )

    op.create_index("ix_jobs_recruiter_id", "jobs", ["recruiter_id"])
    op.create_index("ix_job_applications_job_id", "job_applications", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_job_applications_job_id", table_name="job_applications")
    op.drop_index("ix_jobs_recruiter_id", table_name="jobs")
    op.drop_column("jobs", "skills")
    op.drop_column("recruiters", "company_website")
    op.drop_column("recruiters", "company_location")
    op.drop_column("recruiters", "company_name")
