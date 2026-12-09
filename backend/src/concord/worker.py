"""Background worker: claims jobs from the database and runs their handlers.

Run it next to the API:  python -m concord.worker
Run a single pass:       python -m concord.worker --once
"""

import argparse
import logging
import time

from sqlalchemy.orm import Session, sessionmaker

from concord import db, queue
from concord.config import get_settings
from concord.contracts import EventType, JobFailed, JobType, WorkflowStatus
from concord.events import emit
from concord.llm import LLMError
from concord.models import Workflow
from concord.pipeline.handlers import HANDLERS
from concord.pipeline.lab_feed import LabFeedError
from concord.pipeline.protocol import ProtocolParseError
from concord.pipeline.stages import transition
from concord.pipeline.templates import TemplateError

log = logging.getLogger("concord.worker")


def is_permanent(exc: Exception) -> bool:
    """Errors that retrying cannot fix: bad input files, or the LLM account/key/model is wrong.

    Args:
        exc: The exception a handler raised.

    Returns:
        True to fail the job (and the workflow) at once instead of retrying.
    """
    if isinstance(exc, LabFeedError | ProtocolParseError | TemplateError):
        return True
    return isinstance(exc, LLMError) and exc.status_code in {401, 402, 403, 404}


def run_once(factory: sessionmaker[Session] | None = None) -> bool:
    """Run one due job. Returns False when there was nothing to do."""
    factory = factory or db.session_factory()
    with factory() as session:
        job = queue.claim_next(session)
        if job is None:
            return False
        job_id, job_type, payload = job.id, job.type, dict(job.payload)

    log.info("Running job %s (%s)", job_id, job_type)
    try:
        handler, payload_model = HANDLERS[JobType(job_type)]
        with factory() as session:
            handler(session, payload_model.model_validate(payload))
            queue.mark_succeeded(session, job_id)
            session.commit()
    except Exception as exc:  # noqa: BLE001 - any handler error is recorded on the job
        log.exception("Job %s failed", job_id)
        with factory() as session:
            gave_up = queue.mark_failed(
                session, job_id, f"{type(exc).__name__}: {exc}", permanent=is_permanent(exc)
            )
            if gave_up is not None and gave_up.workflow_id is not None:
                wf = session.get(Workflow, gave_up.workflow_id)
                if wf is not None:
                    emit(
                        session,
                        EventType.JOB_FAILED,
                        workflow=wf,
                        payload=JobFailed(
                            job_id=gave_up.id,
                            job_type=gave_up.type,
                            attempts=gave_up.attempts,
                            error=gave_up.last_error or "",
                        ),
                    )
                    transition(
                        session,
                        wf,
                        stage=wf.stage,
                        status=WorkflowStatus.FAILED,
                        detail=f"Stopped after {gave_up.attempts} attempt(s): {exc}",
                    )
            session.commit()
    return True


def run_until_idle(max_jobs: int = 100) -> int:
    """Run due jobs until none are left. Used by tests and `--once`."""
    count = 0
    while count < max_jobs and run_once():
        count += 1
    return count


def main() -> None:
    """Command line entry: `python -m concord.worker` polls forever; `--once` drains the queue."""
    parser = argparse.ArgumentParser(description="Concord background worker")
    parser.add_argument("--once", action="store_true", help="run due jobs, then exit")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    if args.once:
        log.info("Ran %d job(s)", run_until_idle())
        return
    poll = get_settings().worker_poll_seconds
    log.info("Worker started, polling every %.1fs", poll)
    try:
        while True:
            if not run_once():
                time.sleep(poll)
    except KeyboardInterrupt:
        log.info("Worker stopped")


if __name__ == "__main__":
    main()
