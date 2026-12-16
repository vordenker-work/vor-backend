import os
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Application modules create their engines at import time.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SEED_DEMO_JOBS"] = "false"

from core import database
from main import app
from models import models
from routers import ws as ws_router
from services.ws_manager import ws_manager

REPO_ROOT = Path(__file__).resolve().parents[1]


def build_alembic_config(database_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def create_ephemeral_postgres_db(admin_url: str, prefix: str) -> tuple[str, str]:
    db_name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()

    target_url = make_url(admin_url).set(database=db_name)
    return db_name, target_url.render_as_string(hide_password=False)


def drop_ephemeral_postgres_db(admin_url: str, db_name: str) -> None:
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) "
                    "FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": db_name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture(scope="session")
def postgres_admin_url() -> str:
    url = os.getenv("TEST_POSTGRES_ADMIN_URL")
    if not url:
        pytest.fail(
            "TEST_POSTGRES_ADMIN_URL is required so PostgreSQL migration and "
            "integration tests are never silently skipped."
        )
    return url


@pytest.fixture(scope="session")
def postgres_test_engine(postgres_admin_url: str):
    db_name, db_url = create_ephemeral_postgres_db(postgres_admin_url, "fp2_api")
    engine = create_engine(db_url)
    try:
        command.upgrade(build_alembic_config(db_url), "head")
        yield engine
    finally:
        engine.dispose()
        drop_ephemeral_postgres_db(postgres_admin_url, db_name)


@pytest.fixture(params=["sqlite", "postgres"])
def db_session_factory(request, postgres_test_engine, monkeypatch):
    if request.param == "sqlite":
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(bind=engine)
        testing_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    else:
        engine = postgres_test_engine
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE student_cvs, job_applications, jobs, "
                    "recruiters, student_context, students RESTART IDENTITY CASCADE"
                )
            )
        testing_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[database.get_db] = override_get_db
    monkeypatch.setattr(database, "SessionLocal", testing_session)
    monkeypatch.setattr(ws_router, "SessionLocal", testing_session)
    ws_manager.connections.clear()

    try:
        yield testing_session
    finally:
        ws_manager.connections.clear()
        app.dependency_overrides.clear()
        if request.param == "sqlite":
            engine.dispose()


@pytest.fixture()
def client(db_session_factory):
    with TestClient(app) as test_client:
        yield test_client
