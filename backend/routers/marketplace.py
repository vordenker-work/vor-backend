import logging
from datetime import datetime, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core import database, schemas
from core.auth_deps import get_current_recruiter, get_current_student
from core.database import get_db
from models import models
from services.recruiter_access import (
    get_owned_application,
    get_owned_job,
    recruiter_owns_job_filter,
)
from services.ws_manager import ws_manager

logger = logging.getLogger("marketplace_router")
router = APIRouter(prefix="/api/v1", tags=["Marketplace"])

SEED_JOBS = [
    (
        "Staff Frontend Architect",
        "Vercel",
        "$160k - $210k",
        "San Francisco, CA (Remote)",
        "We are looking for an exceptional Staff Frontend Architect to lead the future of web deployment UI. You will work on optimizing rendering paths, improving component design models, and shaping next-generation SaaS features.\n\n### Requirements:\n- 7+ years of building web applications\n- Expertise in React internals and Next.js routers\n- Passion for micro-interactions and performance optimization\n- Strong experience writing clean CSS animations",
        ["React", "Next.js", "TypeScript", "CSS"],
    ),
    (
        "Rust Systems Engineer",
        "Anthropic",
        "$180k - $240k",
        "San Francisco, CA (Onsite)",
        "Anthropic is looking for a Rust systems engineer to lead core latency reduction teams. You will work directly at the interface of CUDA pipelines, compiler tooling, and web clients to ensure fast, real-time responses.\n\n### Key Tasks:\n- Build low-latency interfaces in native Rust\n- Integrate WebAssembly backends into the browser UI\n- Optimize memory models and core algorithms",
        ["Rust", "WebAssembly", "Systems"],
    ),
    (
        "DevOps & Cloud Engineer",
        "Stripe",
        "$140k - $175k",
        "Dublin, Ireland (Remote)",
        "Join Stripe's Core Infrastructure team to engineer resilient cloud pipelines. This role handles large scaling configurations, automated validation loops, and ensures absolute site reliability for millions of transactions.\n\n### Your Profile:\n- Strong knowledge of AWS cloud services and Terraform configurations\n- Competence in writing production shell files and Go scripts\n- Deep commitment to cloud security best practices",
        ["AWS", "Terraform", "Go", "Linux"],
    ),
    (
        "Product Engineer",
        "Linear",
        "$130k - $160k",
        "Remote (Global)",
        "We are seeking a senior designer/engineer hybrid to craft smooth project management flows. Linear's interface is celebrated for its low latency, high utility, and beautiful typography. You will build core client interactions.\n\n### Specifications:\n- Outstanding mastery of React, CSS variables, and layout systems\n- Deep visual styling eye: spacing, font scale, micro-interactions\n- Ability to work autonomously in global teams",
        ["React", "TypeScript", "CSS"],
    ),
    (
        "Systems Engineer (Node/TS)",
        "Supabase",
        "$110k - $145k",
        "Singapore (Hybrid)",
        "Supabase seeks systems devs to work on PostgreSQL client libraries and serverless functions infrastructure. Help open source developers launch products in minutes with reliable server templates and instant API backends.",
        ["TypeScript", "Node.js", "PostgreSQL"],
    ),
    (
        "Interactive UI/UX Designer",
        "Figma",
        "$150k - $185k",
        "New York, NY (Hybrid)",
        "Help build the canvas of the web. Figma is recruiting creative engineers to push the boundaries of multiplayer design systems. Experience in web canvas, matrix operations, and rich gesture animations is strongly preferred.",
        ["Figma", "Canvas", "TypeScript"],
    ),
]


def seed_demo_jobs_if_empty() -> None:
    db = database.SessionLocal()
    try:
        if db.query(models.Job).count() == 0:
            for title, company, salary, location, description, skills in SEED_JOBS:
                db.add(
                    models.Job(
                        title=title,
                        company=company,
                        salary=salary,
                        location=location,
                        description=description,
                        skills=skills,
                        posted_by="system",
                        status="active",
                    )
                )
            db.commit()
            logger.info("Seeded %d starter jobs.", len(SEED_JOBS))
    except Exception as exc:
        db.rollback()
        logger.warning("Skipping starter job seed: %s", exc)
    finally:
        db.close()


def _normalize_skills(raw_skills: list[str] | None) -> list[str]:
    if not raw_skills:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_skills:
        text = str(item).strip()
        if not text:
            continue
        key = text.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    return cleaned


def _job_to_response(job: models.Job) -> schemas.JobResponse:
    return schemas.JobResponse(
        id=job.id,
        title=job.title,
        company=job.company,
        description=job.description,
        salary=job.salary,
        location=job.location,
        posted_by=job.posted_by,
        status=job.status,
        logo=job.logo,
        gpa=job.gpa,
        languages=job.languages,
        other_reqs=job.other_reqs,
        skills=list(job.skills or []),
        created_at=job.created_at,
    )


def _job_to_recruiter_summary(
    job: models.Job,
    counts: tuple[int, int, int],
) -> schemas.RecruiterJobSummary:
    total_apps, new_apps, interviews = counts
    return schemas.RecruiterJobSummary(
        **_job_to_response(job).model_dump(),
        total_applications=total_apps,
        new_applications=new_apps,
        interview_count=interviews,
    )


def _application_counts_by_job(
    db: Session,
    job_ids: list[int],
) -> dict[int, tuple[int, int, int]]:
    if not job_ids:
        return {}
    rows = (
        db.query(
            models.JobApplication.job_id,
            func.count(models.JobApplication.id),
            func.sum(case((models.JobApplication.status == "applied", 1), else_=0)),
            func.sum(case((models.JobApplication.status == "interview", 1), else_=0)),
        )
        .filter(models.JobApplication.job_id.in_(job_ids))
        .group_by(models.JobApplication.job_id)
        .all()
    )
    return {
        job_id: (int(total or 0), int(new_count or 0), int(interview_count or 0))
        for job_id, total, new_count, interview_count in rows
    }


def _cv_to_response(cv: models.StudentCV) -> schemas.CVResponse:
    return schemas.CVResponse(
        id=cv.id,
        student_id=cv.student_id,
        name=cv.name,
        email=cv.email,
        major=cv.major,
        university=cv.university,
        gpa=cv.gpa,
        skills=cv.skills,
        languages=cv.languages,
        projects=cv.projects,
        bio=cv.bio,
        avatar=cv.avatar,
        certificates=cv.certificates,
        is_published=cv.is_published,
        source="cv_builder",
    )


def _snapshot_from_student_cv(cv: models.StudentCV) -> dict[str, Any]:
    return {
        "name": cv.name,
        "email": cv.email,
        "major": cv.major,
        "university": cv.university,
        "gpa": cv.gpa,
        "skills": cv.skills,
        "languages": cv.languages,
        "projects": cv.projects,
        "bio": cv.bio,
        "certificates": cv.certificates,
    }


def _find_student_cv(db: Session, student: models.Student) -> models.StudentCV | None:
    # An email can be reused after an account is deleted. Orphans need manual reconciliation.
    return db.query(models.StudentCV).filter_by(student_id=student.id).first()


@router.get("/jobs", response_model=list[schemas.JobResponse])
def list_jobs(db: Annotated[Session, Depends(get_db)]):
    jobs = db.query(models.Job).order_by(models.Job.id.desc()).all()
    return [_job_to_response(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=schemas.JobResponse)
def get_job(job_id: int, db: Annotated[Session, Depends(get_db)]):
    job = db.query(models.Job).filter(models.Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job listing not found.")
    return _job_to_response(job)


@router.get("/recruiter/jobs", response_model=list[schemas.RecruiterJobSummary])
def list_recruiter_jobs(
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    jobs = (
        db.query(models.Job)
        .filter(recruiter_owns_job_filter(current_recruiter))
        .order_by(models.Job.id.desc())
        .all()
    )
    counts = _application_counts_by_job(db, [job.id for job in jobs])
    return [_job_to_recruiter_summary(job, counts.get(job.id, (0, 0, 0))) for job in jobs]


@router.get("/recruiter/jobs/{job_id}", response_model=schemas.RecruiterJobSummary)
def get_recruiter_job(
    job_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    job = get_owned_job(db, job_id, current_recruiter)
    counts = _application_counts_by_job(db, [job.id])
    return _job_to_recruiter_summary(job, counts.get(job.id, (0, 0, 0)))


@router.post("/jobs", status_code=status.HTTP_201_CREATED)
def create_job(
    payload: schemas.JobPayload,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    job = models.Job(
        recruiter_id=current_recruiter.id,
        posted_by=current_recruiter.email,
        title=payload.title.strip(),
        company=payload.company.strip(),
        salary=payload.salary.strip(),
        location=payload.location.strip(),
        description=payload.description.strip(),
        logo=payload.logo,
        gpa=payload.gpa.strip(),
        languages=payload.languages.strip(),
        other_reqs=payload.other_reqs.strip(),
        skills=_normalize_skills(payload.skills),
        status="active",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return {
        "success": True,
        "message": "Job posted successfully",
        "job": _job_to_response(job),
    }


@router.put("/jobs/{job_id}")
def update_job(
    job_id: int,
    payload: schemas.JobPayload,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    job = get_owned_job(db, job_id, current_recruiter)

    job.title = payload.title.strip()
    job.company = payload.company.strip()
    job.salary = payload.salary.strip()
    job.location = payload.location.strip()
    job.description = payload.description.strip()
    if "logo" in payload.model_fields_set:
        job.logo = payload.logo
    job.gpa = payload.gpa.strip()
    job.languages = payload.languages.strip()
    job.other_reqs = payload.other_reqs.strip()

    # Preserve existing skills when older clients omit the skills field.
    if "skills" in payload.model_fields_set and payload.skills is not None:
        job.skills = _normalize_skills(payload.skills)

    db.commit()
    db.refresh(job)
    return {
        "success": True,
        "message": "Job listing updated successfully.",
        "job": _job_to_response(job),
    }


@router.delete("/jobs/{job_id}")
def delete_job(
    job_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    job = get_owned_job(db, job_id, current_recruiter)
    db.delete(job)
    db.commit()
    return {"success": True, "message": "Job listing deleted successfully."}


@router.patch("/jobs/{job_id}/status")
async def update_job_status(
    job_id: int,
    payload: schemas.JobStatusUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    job = get_owned_job(db, job_id, current_recruiter)
    job.status = payload.status
    db.commit()

    await ws_manager.broadcast(
        {"type": "job_status_update", "job_id": job_id, "status": payload.status}
    )
    return {"success": True, "message": f"Job status updated to {payload.status}."}


@router.post("/jobs/{job_id}/apply", status_code=status.HTTP_201_CREATED)
async def apply_to_job(
    job_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_student: Annotated[models.Student, Depends(get_current_student)],
    payload: schemas.JobApplyRequest | None = None,
):
    job = db.query(models.Job).filter(models.Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job listing not found.")

    # Duplicate submissions are idempotent: preserve original snapshot, applied_at, and status.
    existing = (
        db.query(models.JobApplication)
        .filter(
            models.JobApplication.user_email == current_student.email,
            models.JobApplication.job_id == job_id,
        )
        .first()
    )
    if existing:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "success": True,
                "already_applied": True,
                "application_id": existing.id,
                "message": "Job application already submitted.",
            },
        )

    if job.status == "closed":
        raise HTTPException(
            status_code=400,
            detail="This job listing is no longer accepting applications.",
        )

    display_name = (
        (payload.display_name if payload and payload.display_name else None)
        or current_student.display_name
        or current_student.username
        or current_student.email
    )
    major = (
        (payload.major if payload and payload.major is not None else None)
        or current_student.major
        or ""
    )
    student_year = (
        (payload.student_year if payload and payload.student_year else None)
        or current_student.student_year
        or 1
    )

    cv_snapshot: dict[str, Any] | None = None
    if payload and payload.cv_snapshot is not None:
        cv_snapshot = payload.cv_snapshot.model_dump()
    elif payload and payload.attach_cv:
        saved_cv = _find_student_cv(db, current_student)
        if not saved_cv:
            raise HTTPException(
                status_code=400,
                detail="No saved CV found to attach to this application.",
            )
        cv_snapshot = _snapshot_from_student_cv(saved_cv)

    now = datetime.now(timezone.utc)
    application = models.JobApplication(
        job_id=job_id,
        student_id=current_student.id,
        user_email=current_student.email,
        student_name=display_name,
        student_major=major,
        student_year=student_year,
        status="applied",
        cv_snapshot=cv_snapshot,
        cv_submitted_at=now if cv_snapshot is not None else None,
        applied_at=now,
    )
    db.add(application)
    try:
        db.commit()
        db.refresh(application)
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(models.JobApplication)
            .filter(
                models.JobApplication.user_email == current_student.email,
                models.JobApplication.job_id == job_id,
            )
            .first()
        )
        if existing:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={
                    "success": True,
                    "already_applied": True,
                    "application_id": existing.id,
                    "message": "Job application already submitted.",
                },
            )
        raise

    await ws_manager.send_to_user(
        "recruiter",
        job.recruiter_id,
        {
            "type": "notification",
            "application_id": application.id,
            "job_id": job.id,
            "message": f"Ứng viên {display_name} vừa ứng tuyển vào vị trí {job.title} tại {job.company}.",
            "applicant": {
                "name": display_name,
                "email": current_student.email,
                "major": major or "Chưa cập nhật",
                "student_year": student_year,
                "job_title": job.title,
                "job_company": job.company,
            },
        },
    )
    return {
        "success": True,
        "already_applied": False,
        "application_id": application.id,
        "message": "Job application registered.",
    }


@router.get("/applications/me", response_model=list[int])
def get_my_applications(
    db: Annotated[Session, Depends(get_db)],
    current_student: Annotated[models.Student, Depends(get_current_student)],
):
    rows = (
        db.query(models.JobApplication.job_id)
        .filter(models.JobApplication.user_email == current_student.email)
        .all()
    )
    return [row[0] for row in rows]


@router.get("/recruiter/applications", response_model=list[schemas.RecruiterApplicationItem])
def get_recruiter_applications(
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
    job_id: int | None = None,
):
    if job_id is not None:
        get_owned_job(db, job_id, current_recruiter)

    query = (
        db.query(models.JobApplication, models.Job)
        .join(models.Job, models.JobApplication.job_id == models.Job.id)
        .filter(recruiter_owns_job_filter(current_recruiter))
    )
    if job_id is not None:
        query = query.filter(models.JobApplication.job_id == job_id)

    rows = query.order_by(models.JobApplication.applied_at.desc()).all()
    return [
        schemas.RecruiterApplicationItem(
            application_id=app.id,
            student_email=app.user_email,
            job_id=app.job_id,
            applied_at=app.applied_at,
            student_major=app.student_major,
            student_year=app.student_year,
            student_name=app.student_name,
            application_status=app.status,
            job_title=job.title,
            job_company=job.company,
            has_cv_snapshot=app.cv_snapshot is not None,
        )
        for app, job in rows
    ]


@router.get(
    "/recruiter/applications/{application_id}",
    response_model=schemas.RecruiterApplicationDetail,
)
def get_recruiter_application_detail(
    application_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
    job_id: int | None = None,
):
    app = get_owned_application(db, application_id, current_recruiter, job_id=job_id)
    return schemas.RecruiterApplicationDetail(
        application_id=app.id,
        student_email=app.user_email,
        job_id=app.job_id,
        applied_at=app.applied_at,
        student_major=app.student_major,
        student_year=app.student_year,
        student_name=app.student_name,
        application_status=app.status,
        job_title=app.job.title,
        job_company=app.job.company,
        has_cv_snapshot=app.cv_snapshot is not None,
        cv_snapshot=app.cv_snapshot,
        cv_submitted_at=app.cv_submitted_at,
    )


@router.patch("/applications/{application_id}/status")
async def update_application_status(
    application_id: int,
    payload: schemas.ApplicationStatusUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    app = get_owned_application(db, application_id, current_recruiter)
    app.status = payload.status
    db.commit()

    await ws_manager.send_to_user(
        "student",
        app.student_id,
        {
            "type": "status_update",
            "application_id": application_id,
            "job_id": app.job_id,
            "status": payload.status,
            "message": (
                f"Trạng thái hồ sơ tại vị trí {app.job.title} "
                f"đã đổi thành: {payload.status}"
            ),
        },
    )
    return {"success": True, "message": "Application status updated."}


@router.get("/recruiter/notifications")
def get_recruiter_notifications(
    db: Annotated[Session, Depends(get_db)],
    current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    rows = (
        db.query(models.JobApplication, models.Job)
        .join(models.Job, models.JobApplication.job_id == models.Job.id)
        .filter(recruiter_owns_job_filter(current_recruiter))
        .order_by(models.JobApplication.applied_at.desc())
        .limit(10)
        .all()
    )
    notifications = []
    for app, job in rows:
        display_name = app.student_name or app.user_email
        notifications.append(
            {
                "application_id": app.id,
                "job_id": job.id,
                "message": f"Ứng viên {display_name} vừa ứng tuyển vào vị trí {job.title} tại {job.company}.",
                "timestamp": app.applied_at.strftime("%H:%M"),
                "applicant": {
                    "name": display_name,
                    "email": app.user_email,
                    "major": app.student_major or "Chưa cập nhật",
                    "student_year": app.student_year or 1,
                    "job_title": job.title,
                    "job_company": job.company,
                },
            }
        )
    return notifications


@router.post("/cvs", status_code=status.HTTP_201_CREATED)
def upsert_cv(
    payload: schemas.CVCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_student: Annotated[models.Student, Depends(get_current_student)],
):
    email = current_student.email.lower().strip()
    existing = _find_student_cv(db, current_student)
    conflicts = db.query(models.StudentCV.id).filter(func.lower(models.StudentCV.email) == email)
    if existing:
        conflicts = conflicts.filter(models.StudentCV.id != existing.id)
    if conflicts.first():
        raise HTTPException(status_code=409, detail="CV ownership needs to be verified before saving.")
    now = datetime.now(timezone.utc)

    if existing:
        existing.email = email
        existing.name = payload.name.strip()
        existing.major = payload.major.strip()
        existing.university = payload.university.strip()
        existing.gpa = payload.gpa
        existing.skills = payload.skills.strip()
        if "languages" in payload.model_fields_set:
            existing.languages = payload.languages.strip()
        existing.bio = payload.bio.strip()
        existing.avatar = payload.avatar
        existing.certificates = payload.certificates

        # Preserve newer fields when older clients omit them from POST /cvs.
        if "projects" in payload.model_fields_set and payload.projects is not None:
            existing.projects = payload.projects.strip()
        if "is_published" in payload.model_fields_set and payload.is_published is not None:
            existing.is_published = payload.is_published

        existing.updated_at = now
        cv = existing
    else:
        cv = models.StudentCV(
            student_id=current_student.id,
            email=email,
            name=payload.name.strip(),
            major=payload.major.strip(),
            university=payload.university.strip(),
            gpa=payload.gpa,
            skills=payload.skills.strip(),
            languages=payload.languages.strip(),
            projects=(payload.projects or "").strip(),
            bio=payload.bio.strip(),
            avatar=payload.avatar,
            certificates=payload.certificates,
            is_published=bool(payload.is_published) if payload.is_published is not None else False,
            updated_at=now,
        )
        db.add(cv)

    db.commit()
    db.refresh(cv)
    return {
        "success": True,
        "message": "CV synced successfully",
        "cv": _cv_to_response(cv),
    }


@router.get("/cvs/me", response_model=schemas.CVResponse)
def get_my_cv(
    db: Annotated[Session, Depends(get_db)],
    current_student: Annotated[models.Student, Depends(get_current_student)],
):
    cv = _find_student_cv(db, current_student)
    if not cv:
        raise HTTPException(status_code=404, detail="CV not found.")
    return _cv_to_response(cv)


@router.get("/cvs", response_model=list[schemas.CVResponse])
def list_published_cvs(
    db: Annotated[Session, Depends(get_db)],
    _current_recruiter: Annotated[models.Recruiter, Depends(get_current_recruiter)],
):
    published_cvs = (
        db.query(models.StudentCV)
        .filter(models.StudentCV.is_published.is_(True), models.StudentCV.student_id.is_not(None))
        .order_by(models.StudentCV.updated_at.desc())
        .all()
    )
    return [_cv_to_response(cv) for cv in published_cvs]
