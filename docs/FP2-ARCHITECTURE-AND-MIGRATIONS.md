# FP2 Architecture Decisions & Database Migration Guide

This document records the backend architectural decisions introduced for FP2 and the production adoption procedure for Alembic migrations.

## 1. Architectural Decisions

### Alembic as the sole schema manager
- `Base.metadata.create_all()` was removed from `backend/main.py` lifespan startup, and no runtime `ALTER TABLE` helpers are used.
- `0001_baseline` captures the exact pre-FP2 (`v0.2.0`) production schema (`students`, `student_context`, `recruiters`, `jobs`, `job_applications`, `student_cvs`).
- FP2 schema changes are split into two focused revisions:
  - `0002_fp2_recruiter_job`: nullable `recruiters.company_name`, `company_location`, `company_website`; PostgreSQL `TEXT[]` `jobs.skills` (default `{}`); indexes on `jobs.recruiter_id` and `job_applications.job_id`.
  - `0003_fp2_cv_snapshots`: `student_cvs.projects` (`''`), `student_cvs.is_published` (`false` by default), `job_applications.cv_snapshot` (nullable `JSONB`), and `job_applications.cv_submitted_at`.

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

## 2. Production Database Adoption Procedure (`vor-server1`)

Do **not** run these steps against production until ready to deploy the FP2 release.

### Step 1: Take a full backup before touching anything
```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom > "backup_pre_fp2_$(date +%Y%m%d_%H%M%S).dump"
```

### Step 2: Verify the production schema matches `0001_baseline`
Confirm all six baseline tables exist and `alembic_version` does not exist yet:
```bash
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt"
```

### Step 3: Deploy the new backend image and stamp the baseline
```bash
docker compose build backend
docker compose run --rm backend alembic -c /app/alembic.ini stamp 0001_baseline
```

### Step 4: Apply FP2 migrations
```bash
docker compose run --rm backend alembic -c /app/alembic.ini upgrade head
docker compose run --rm backend alembic -c /app/alembic.ini current
```
Expected revision: `0003_fp2_cv_snapshots (head)`.

### Step 5: Verify data integrity and privacy defaults
```bash
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
SELECT
  (SELECT COUNT(*) FROM student_cvs WHERE is_published = TRUE) AS published_cvs,
  (SELECT COUNT(*) FROM job_applications WHERE cv_snapshot IS NOT NULL) AS backfilled_snapshots,
  (SELECT COUNT(*) FROM jobs WHERE skills IS NULL) AS null_job_skills;
"
```
All three counts must be `0` immediately after migration.

### Step 6: Restart the backend container
```bash
docker compose up -d backend
```

### Rollback procedure
If an issue is found immediately after migration (before new FP2 writes occur):
```bash
docker compose run --rm backend alembic -c /app/alembic.ini downgrade 0001_baseline
```
For full state restoration, restore the `pg_dump` backup taken in Step 1 into a clean database volume.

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

Start the isolated development API container and apply migrations:
```bash
docker compose -f docker-compose.dev.yaml up -d --build
docker compose -f docker-compose.dev.yaml exec backend alembic -c /app/alembic.ini upgrade head
```
