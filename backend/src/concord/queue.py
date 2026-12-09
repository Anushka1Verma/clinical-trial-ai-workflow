"""A small job queue stored in the database.

The API enqueues jobs in the same transaction as the state change that causes them,
so a job is never lost or orphaned. The worker claims one job at a time with a
conditional UPDATE, which is safe with several workers on SQLite or Postgres.
(On Postgres, `SELECT ... FOR UPDATE SKIP LOCKED` is a later optimisation.)
"""

from datetime import timedelta

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from concord.config import get_settings
from concord.contracts import JobStatus, JobType
from concord.models import Job, utcnow


def enqueue(
    session: Session,
    job_type: JobType,
    payload: BaseModel,
    *,
    workflow_id: int | None = None,
    delay_seconds: float = 0,
) -> Job:
    """Add a job to the queue (in the caller's transaction, so it commits with the change).

    Args:
        session: Open session (caller commits).
        job_type: Which handler runs it.
        payload: Its input (validated again by the worker).
        workflow_id: The workflow it belongs to, if any.
        delay_seconds: Do not run before this many seconds from now.

    Returns:
        The new Job row.
    """
    job = Job(
        type=job_type.value,
        payload=payload.model_dump(mode="json"),
        workflow_id=workflow_id,
        max_attempts=get_settings().job_max_attempts,
        run_after=utcnow() + timedelta(seconds=delay_seconds),
    )
    session.add(job)
    session.flush()
    return job


def claim_next(session: Session) -> Job | None:
    """Mark the oldest due job as running and return it, or None if nothing is due."""
    for _ in range(5):  # another worker may win the race; try the next candidate
        now = utcnow()
        candidate = session.scalar(
            select(Job.id)
            .where(Job.status == JobStatus.QUEUED, Job.run_after <= now)
            .order_by(Job.id)
            .limit(1)
        )
        if candidate is None:
            return None
        result = session.execute(
            update(Job)
            .where(Job.id == candidate, Job.status == JobStatus.QUEUED)
            .values(status=JobStatus.RUNNING, locked_at=now, attempts=Job.attempts + 1)
        )
        session.commit()
        if result.rowcount == 1:
            return session.get(Job, candidate)
    return None


def mark_succeeded(session: Session, job_id: int) -> None:
    """Record that a job finished successfully."""
    job = session.get(Job, job_id)
    if job is not None:
        job.status = JobStatus.SUCCEEDED
        job.finished_at = utcnow()
        job.last_error = None


def mark_failed(
    session: Session, job_id: int, error: str, *, permanent: bool = False
) -> Job | None:
    """Requeue with backoff, or give up. Returns the job if it gave up.

    Args:
        session: Open session (caller commits).
        job_id: The job that failed.
        error: The error message (stored, truncated to 4000 chars).
        permanent: Give up now; retrying cannot help (bad file, wrong API key, no credits).

    Returns:
        The job when it will not be retried, else None.
    """
    job = session.get(Job, job_id)
    if job is None:
        return None
    job.last_error = error[:4000]
    if not permanent and job.attempts < job.max_attempts:
        job.status = JobStatus.QUEUED
        job.run_after = utcnow() + timedelta(seconds=2**job.attempts * 5)
        return None
    job.status = JobStatus.FAILED
    job.finished_at = utcnow()
    return job
