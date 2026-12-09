"""Starting Phase 1, and running it again after a source file was replaced."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from concord import queue
from concord.contracts import (
    REQUIRED_FILES,
    EventType,
    FileKind,
    JobType,
    RunStarted,
    Stage,
    TicketsSuperseded,
    TicketStatus,
    WorkflowJob,
    WorkflowStatus,
)
from concord.errors import Conflict, Invalid
from concord.events import emit
from concord.models import Ticket, Workflow
from concord.pipeline.stages import can_rerun, transition


def missing_files(wf: Workflow) -> list[FileKind]:
    """The required source files not uploaded yet (the protocol and the lab feed).

    The CRF and SAP templates are optional, so they are never "missing".
    """
    present = {f.kind for f in wf.files}
    return [k for k in REQUIRED_FILES if k not in present]


def supersede_open_tickets(session: Session, wf: Workflow, actor_id: int | None) -> list[int]:
    """Close the current run's open tickets as SUPERSEDED (a new run will re-check them).

    Args:
        session: Open session (caller commits).
        wf: The workflow.
        actor_id: Who started the new run.

    Returns:
        The ids of the tickets superseded.
    """
    open_tickets = list(
        session.scalars(
            select(Ticket).where(Ticket.workflow_id == wf.id, Ticket.status == TicketStatus.OPEN)
        )
    )
    for t in open_tickets:
        t.status = TicketStatus.SUPERSEDED
    ids = [t.id for t in open_tickets]
    if ids:
        emit(
            session,
            EventType.TICKETS_SUPERSEDED,
            workflow=wf,
            actor_id=actor_id,
            payload=TicketsSuperseded(run_no=wf.run_no, ticket_ids=ids),
        )
    return ids


def _start_detail(wf: Workflow) -> str:
    """The first run's activity line, saying which optional templates were given."""
    templates = [
        name
        for kind, name in ((FileKind.CRF_TEMPLATE, "CRF"), (FileKind.SAP_TEMPLATE, "SAP"))
        if wf.file(kind) is not None
    ]
    if templates:
        return f"Protocol, lab feed and {' and '.join(templates)} template uploaded."
    return "Protocol and lab feed uploaded (no templates; fields come from the protocol only)."


def start_run(session: Session, wf: Workflow, *, actor_id: int, rerun: bool) -> None:
    """Start Phase 1 (first time or again): new run number, then build the field spec.

    The field spec job reuses the confirmed spec when the protocol and templates have not
    changed (e.g. only the lab feed was fixed), so the re-run goes straight to extraction.
    When the protocol changed, the fields are found again and the previously confirmed
    ones are carried over, so the reviewer only checks what is new.

    Args:
        session: Open session (caller commits).
        wf: The workflow.
        actor_id: The person starting it.
        rerun: False for the first start (from FILES), True for a re-run.

    Raises:
        Conflict: The workflow is not in a state that allows this.
        Invalid: Source files are missing.
    """
    if rerun and not can_rerun(wf):
        raise Conflict(
            "Phase 1 can only be re-run when nothing is running and Phase 2 has not started."
        )
    if not rerun and wf.stage != Stage.FILES:
        raise Conflict("This workflow has already started.")
    missing = missing_files(wf)
    if missing:
        raise Invalid(f"Upload these files first: {', '.join(k.value for k in missing)}.")

    if rerun:
        supersede_open_tickets(session, wf, actor_id)
    wf.run_no += 1
    emit(
        session,
        EventType.RUN_STARTED,
        workflow=wf,
        actor_id=actor_id,
        payload=RunStarted(run_no=wf.run_no, rerun=rerun),
    )
    transition(
        session,
        wf,
        stage=Stage.FIELD_SPEC,
        status=WorkflowStatus.RUNNING,
        detail=f"Run {wf.run_no} started." if rerun else _start_detail(wf),
        actor_id=actor_id,
        rerun=rerun,
    )
    queue.enqueue(
        session, JobType.BUILD_FIELD_SPEC, WorkflowJob(workflow_id=wf.id), workflow_id=wf.id
    )
