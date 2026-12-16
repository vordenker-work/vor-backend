# FP2 Architecture Decisions & Database Migration Guide

This document records the backend architectural decisions introduced for FP2 and the production adoption procedure for Alembic migrations.

## 1. Architectural Decisions

### Alembic as the sole schema manager
- `Base.metadata.create_all()` was removed from `backend/main.py` lifespan startup, and no runtime `ALTER TABLE` helpers are used.
- `0001_baseline` matches the six tables emitted by the models at `042fdeb`. The live schema must be checked separately. Python defaults in those models are not PostgreSQL defaults.
- Subsequent revisions:
  - `0002_fp2_recruiter_job`: nullable `recruiters.company_name`, `company_location`, `company_website`; PostgreSQL `TEXT[]` `jobs.skills` (default `{}`); indexes on `jobs.recruiter_id` and `job_applications.job_id`.
  - `0003_fp2_cv_snapshots`: `student_cvs.projects` (`''`), `student_cvs.is_published` (`false` by default), `job_applications.cv_snapshot` (nullable `JSONB`), and `job_applications.cv_submitted_at`.

  - `0004_reconcile_preview`: repairs JSON `null` snapshots and removes 23 extra PostgreSQL column defaults from early FP2 installations. Existing preview databases should upgrade, never re-stamp.

### PostgreSQL `TEXT[]` with SQLite test compatibility
- `jobs.skills` uses a small `StringList` SQLAlchemy `TypeDecorator` (`backend/models/column_types.py`) that compiles to PostgreSQL `TEXT[]` in production/PostgreSQL tests and `JSON` on SQLite.
- `JsonDocument` compiles to PostgreSQL `JSONB` and SQLite `JSON`; UUID primary/foreign keys use SQLAlchemy's built-in cross-dialect `Uuid(as_uuid=True)`.
- The API represents `skills` as a JSON array (`list[str]`), matching `VorAppKit`'s `JobPosting.skills` decoder.

### Centralised recruiter ownership enforcement
- `backend/services/recruiter_access.py` provides the single ownership rule across list, detail, and mutation endpoints (`recruiter_owns_job_filter`, `is_job_owner`, `get_owned_job`, `get_owned_application`).
- Ownership checks `job.recruiter_id == recruiter.id`, falling back to case-insensitive `job.posted_by == recruiter.email` only when `recruiter_id IS NULL` (legacy rows).
- `GET /api/v1/recruiter/jobs` and `GET /api/v1/recruiter/jobs/{id}` return recruiter-owned vacancies with aggregated `total_applications`, `new_applications`, and `interview_count`.

### CV privacy, explicit publication, and immutable application snapshots
- Synthetic CV generation (`_extract_student_telemetry_cv` and `100000 + idx` IDs) has been removed. Private `StudentContext` telemetry is never exposed to recruiters.
- `GET /api/v1/cvs` requires recruiter authentication and returns only `student_cvs` rows with `is_published = TRUE`.
- Existing CVs default to `is_published = FALSE` during migration `0003_fp2_cv_snapshots`.
- Reads, edits and attachments require a matching `student_id`. An orphan is not discoverable or claimable by email. Reconcile missing or conflicting ownership manually against verified account history before relinking; keep unresolved records private. A conflicting save returns 409.
- Applying to a job (`POST /api/v1/jobs/{id}/apply`) does not require a CV. Clients may optionally attach a CV (`attach_cv: true` or explicit `cv_snapshot`), which is frozen in `job_applications.cv_snapshot` at submission time. Historical applications keep `cv_snapshot = NULL` and are never retroactively backfilled.

### Idempotent application submissions
- Re-submitting an application for the same `(user_email, job_id)` returns `200 OK` with `already_applied: true` and does not overwrite `cv_snapshot`, `cv_submitted_at`, `applied_at`, or recruitment `status`.

### Backwards compatibility
- Older clients omitting newly added fields do not erase stored values (`PUT /api/v1/recruiters/me`, `PUT /api/v1/jobs/{id}`, `POST /api/v1/cvs` check Pydantic `model_fields_set`).
- `GET /api/v1/jobs` and `GET /api/v1/applications/me` (`list[int]`) remain unchanged for `VorAppKit`.

### Authenticated, targeted WebSockets
- `/ws` requires a valid JWT (via `Authorization: Bearer` header or `?token=` query parameter) and verifies the account exists in the database. Unauthenticated connections and `?email=` spoofing are closed with `1008`.
- Private events (`notification` to the owning recruiter, `status_update` to the applicant student) are routed strictly by `(role, user_id)` in `ws_manager.send_to_user`. Applicant, status, and CV broadcasts have been removed.

---

## 2. Production adoption

Keep the existing `.env`, storage bind mount and project name. Confirm `DATABASE_URL`
points at the same `db:5432` database as `POSTGRES_DB`. Keep the previous images and
both Git revisions for rollback. Disable `SEED_DEMO_JOBS`. Create the external
network once (`docker network create vor-fp2-prod`) and set `FP2_NETWORK=vor-fp2-prod`
in **both** projects. Only FastAPI joins both networks. Remove obsolete host upstream
overrides; the web containers use `http://backend:8000`.

For **empty** or **already versioned** databases, `docker compose up -d --build`
runs a one-shot migration before starting FastAPI. Never stamp these databases.
For an **unversioned installation**, complete the steps below before running `up`.

### Backup and restore rehearsal

Schedule a write pause. Stop all other writers and leave PostgreSQL running.
From the backend checkout use Bash, stopping on any error. Keep dumps outside Git.

```bash
set -euo pipefail
umask 077
backup_dir=$(mktemp -d "$HOME/fp2-backup.XXXXXXXX")
docker compose build migrate backend
docker compose stop backend
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$backup_dir/pre-fp2.dump"
live_sql() {
    docker compose exec -T db sh -c 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}
live_sql < docs/schema.sql > "$backup_dir/live.schema"
live_sql < docs/counts.sql > "$backup_dir/live.counts"
bash scripts/rehearse-adoption.sh "$backup_dir"
```

The rehearsal restores the dump into an isolated PostgreSQL 16 container, compares
live and restored columns, defaults, constraints and indexes against a fresh baseline,
checks row counts, then stamps and upgrades **the restored copy**. Investigate any
difference before proceeding. Retain a protected copy of the verified backup.

### First live stamp and upgrade

Only after a successful rehearsal, with writers still paused, in the same shell:

```bash
docker compose run --rm --no-deps migrate alembic -c /app/alembic.ini stamp 0001_baseline
docker compose run --rm --no-deps migrate
docker compose run --rm --no-deps migrate alembic -c /app/alembic.ini check
live_sql < docs/counts.sql > "$backup_dir/upgraded.counts"
diff -u "$backup_dir/live.counts" "$backup_dir/upgraded.counts"
live_sql < docs/verify-adoption.sql
docker compose up -d backend
```

Rebuild and start `vor-web` on the same external network. Verify `/health`,
`/api/v1/jobs`, login and a recruiter-owned vacancy before reopening traffic.
Recreate Nginx after changing the backend container address.

### Rollback

Keep writers paused on failure. Prefer reverting the application images with the
additive columns intact, using the previous Compose files. If restoration is necessary,
restore the verified archive into a **new** database, compare counts, and switch the
previous application to it. Preserve the original database. After new writes, reconcile
them before switching. Downgrading to the baseline drops FP2 columns including CVs.
Never downgrade to `base` on an adopted database: it drops all six tables.

---

## 3. Isolated Local Development & Test Commands

Start the isolated development PostgreSQL container (port `5433`, separate volume `fp2_dev_pg_data`, shared Docker network `vor-fp2-net`):
```bash
docker compose -f docker-compose.dev.yaml up -d db
```

Run the full PostgreSQL migration and PostgreSQL + SQLite API integration suite:
```bash
TEST_POSTGRES_ADMIN_URL=postgresql://vor_dev:vor_dev_pass@127.0.0.1:5433/postgres \
  .venv/bin/pytest -v
```

Build the development API, migrate the development database, then start the API:
```bash
docker compose -f docker-compose.dev.yaml build backend
docker compose -f docker-compose.dev.yaml run --rm backend alembic -c /app/alembic.ini upgrade head
docker compose -f docker-compose.dev.yaml up -d backend
```
