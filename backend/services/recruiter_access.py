from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from models import models


def recruiter_owns_job_filter(recruiter: models.Recruiter):
    # Legacy rows created before recruiter_id existed fall back to case-insensitive email match.
    recruiter_email = recruiter.email.lower().strip()
    return (models.Job.recruiter_id == recruiter.id) | (
        models.Job.recruiter_id.is_(None)
        & (func.lower(models.Job.posted_by) == recruiter_email)
    )


def is_job_owner(job: models.Job, recruiter: models.Recruiter) -> bool:
    if job.recruiter_id is not None:
        return job.recruiter_id == recruiter.id
    return job.posted_by.lower().strip() == recruiter.email.lower().strip()


def get_owned_job(
    db: Session,
    job_id: int,
    recruiter: models.Recruiter,
) -> models.Job:
    job = db.query(models.Job).filter(models.Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job listing not found.")
    if not is_job_owner(job, recruiter):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access this job.",
        )
    return job


def get_owned_application(
    db: Session,
    application_id: int,
    recruiter: models.Recruiter,
    *,
    job_id: int | None = None,
) -> models.JobApplication:
    application = (
        db.query(models.JobApplication)
        .options(joinedload(models.JobApplication.job))
        .filter(models.JobApplication.id == application_id)
        .first()
    )
    if not application or not application.job:
        raise HTTPException(status_code=404, detail="Application not found.")
    if job_id is not None and application.job_id != job_id:
        raise HTTPException(status_code=404, detail="Application not found for this job.")
    if not is_job_owner(application.job, recruiter):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access this application.",
        )
    return application
