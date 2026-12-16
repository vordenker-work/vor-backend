"""Normalise missing snapshots and reconcile pre-release PostgreSQL installs."""

from alembic import op
import sqlalchemy as sa

revision = "0004_reconcile_preview"
down_revision = "0003_fp2_cv_snapshots"

# The first development image mistakenly promoted these ORM defaults to DDL.
PREVIEW_DEFAULTS = {
    "students": {"student_year"},
    "student_context": {"ai_status"},
    "recruiters": {"title", "bio", "skills"},
    "jobs": {"posted_by", "status", "logo", "gpa", "languages", "other_reqs"},
    "job_applications": {"student_name", "student_major", "student_year", "status"},
    "student_cvs": {"major", "university", "gpa", "skills", "languages", "bio", "avatar", "certificates"},
}


def upgrade() -> None:
    op.execute("UPDATE job_applications SET cv_snapshot = NULL WHERE cv_snapshot = 'null'")
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        inspector = sa.inspect(bind)
        for table, names in PREVIEW_DEFAULTS.items():
            for column in inspector.get_columns(table):
                if column["name"] in names and column["default"] is not None:
                    op.alter_column(table, column["name"], server_default=None)


def downgrade() -> None:
    # Corrected 0003 already permits SQL NULL and has no preview defaults.
    pass
