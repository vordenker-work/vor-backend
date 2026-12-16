from datetime import datetime, timezone
import uuid

from alembic import command
from sqlalchemy import create_engine, inspect, text

from conftest import (
    REPO_ROOT,
    build_alembic_config,
    create_ephemeral_postgres_db,
    drop_ephemeral_postgres_db,
)

LEGACY_SCHEMA = (REPO_ROOT / "tests/fixtures/legacy_042fdeb.sql").read_text()
SCHEMA_QUERY = (REPO_ROOT / "docs/schema.sql").read_text()


def schema(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql(SCHEMA_QUERY).all()


def test_fresh_install_upgrade_and_downgrade(postgres_admin_url: str):
    db_name, db_url = create_ephemeral_postgres_db(postgres_admin_url, "fp2_fresh")
    cfg = build_alembic_config(db_url)
    engine = create_engine(db_url)
    try:
        command.upgrade(cfg, "0001_baseline")
        baseline = schema(engine)
        command.upgrade(cfg, "head")
        fresh = schema(engine)
        command.check(cfg)

        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {
            "students",
            "student_context",
            "recruiters",
            "jobs",
            "job_applications",
            "student_cvs",
            "alembic_version",
        }.issubset(tables)

        with engine.connect() as conn:
            skills_udt = conn.execute(
                text(
                    "SELECT udt_name FROM information_schema.columns "
                    "WHERE table_name = 'jobs' AND column_name = 'skills'"
                )
            ).scalar_one()
            assert skills_udt == "_text"

            snapshot_udt = conn.execute(
                text(
                    "SELECT udt_name, is_nullable FROM information_schema.columns "
                    "WHERE table_name = 'job_applications' AND column_name = 'cv_snapshot'"
                )
            ).one()
            assert snapshot_udt == ("jsonb", "YES")

            recruiter_cols = {
                row[0]: row[1]
                for row in conn.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_name = 'recruiters' "
                        "AND column_name IN ('company_name', 'company_location', 'company_website')"
                    )
                ).all()
            }
            assert recruiter_cols == {
                "company_name": "YES",
                "company_location": "YES",
                "company_website": "YES",
            }

        command.downgrade(cfg, "base")
        remaining = set(inspect(engine).get_table_names()) - {"alembic_version"}
        assert remaining == set()

        with engine.begin() as conn:
            conn.exec_driver_sql(LEGACY_SCHEMA)
        assert schema(engine) == baseline
        command.stamp(cfg, "0001_baseline")
        command.upgrade(cfg, "head")
        assert schema(engine) == fresh
        command.check(cfg)
    finally:
        engine.dispose()
        drop_ephemeral_postgres_db(postgres_admin_url, db_name)


def test_upgrade_from_baseline_preserves_existing_data_and_privacy(postgres_admin_url: str):
    db_name, db_url = create_ephemeral_postgres_db(postgres_admin_url, "fp2_upgrade")
    cfg = build_alembic_config(db_url)
    engine = create_engine(db_url)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recruiter_id = uuid.uuid4()
    student_id = uuid.uuid4()

    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(LEGACY_SCHEMA)
            conn.execute(
                text(
                    "INSERT INTO recruiters "
                    "(id, email, password_hash, name, title, bio, skills, created_at, updated_at) "
                    "VALUES (:id, :email, 'hash', 'Recruiter One', 'HR', '', '', :now, :now)"
                ),
                {"id": recruiter_id, "email": "hr@example.com", "now": now},
            )
            job_id = conn.execute(
                text(
                    "INSERT INTO jobs "
                    "(recruiter_id, posted_by, title, company, description, salary, location, "
                    "status, logo, gpa, languages, other_reqs, created_at) "
                    "VALUES (:rid, 'hr@example.com', 'Frontend Intern', 'Nam Studio', "
                    "'Build accessible UI views', '5M VND', 'Da Nang', 'active', '', '3.0', '', '', :now) "
                    "RETURNING id"
                ),
                {"rid": recruiter_id, "now": now},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO students "
                    "(id, email, password_hash, username, display_name, major, student_year, created_at, updated_at) "
                    "VALUES (:id, 'student@example.com', 'hash', 'student1', 'Student One', 'CS', 3, :now, :now)"
                ),
                {"id": student_id, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO student_cvs "
                    "(student_id, email, name, major, university, gpa, skills, languages, bio, avatar, certificates, updated_at) "
                    "VALUES (:sid, 'student@example.com', 'Student One', 'CS', 'VKU', 3.5, "
                    "'React, TypeScript', 'IELTS 6.5', 'Bio text', '', '[]', :now)"
                ),
                {"sid": student_id, "now": now},
            )
            app_id = conn.execute(
                text(
                    "INSERT INTO job_applications "
                    "(job_id, student_id, user_email, student_name, student_major, student_year, status, applied_at) "
                    "VALUES (:jid, :sid, 'student@example.com', 'Student One', 'CS', 3, 'reviewing', :now) "
                    "RETURNING id"
                ),
                {"jid": job_id, "sid": student_id, "now": now},
            ).scalar_one()

        command.stamp(cfg, "0001_baseline")
        command.upgrade(cfg, "0003_fp2_cv_snapshots")
        with engine.begin() as conn:
            assert conn.scalar(text("SELECT cv_snapshot IS NULL FROM job_applications"))
            conn.exec_driver_sql("ALTER TABLE jobs ALTER COLUMN status SET DEFAULT 'active'")
            conn.exec_driver_sql("UPDATE job_applications SET cv_snapshot = 'null'::jsonb")
        command.upgrade(cfg, "head")
        command.check(cfg)

        with engine.connect() as conn:
            assert conn.scalar(text("SELECT cv_snapshot IS NULL FROM job_applications"))
            recruiter_row = conn.execute(
                text(
                    "SELECT company_name, company_location, company_website "
                    "FROM recruiters WHERE id = :id"
                ),
                {"id": recruiter_id},
            ).one()
            assert recruiter_row == (None, None, None)

            job_skills = conn.execute(
                text("SELECT skills FROM jobs WHERE id = :id"),
                {"id": job_id},
            ).scalar_one()
            assert job_skills == []

            cv_row = conn.execute(
                text("SELECT projects, is_published FROM student_cvs WHERE student_id = :sid"),
                {"sid": student_id},
            ).one()
            assert cv_row == ("", False)

            app_row = conn.execute(
                text(
                    "SELECT status, cv_snapshot, cv_submitted_at "
                    "FROM job_applications WHERE id = :aid"
                ),
                {"aid": app_id},
            ).one()
            assert app_row == ("reviewing", None, None)
    finally:
        engine.dispose()
        drop_ephemeral_postgres_db(postgres_admin_url, db_name)
