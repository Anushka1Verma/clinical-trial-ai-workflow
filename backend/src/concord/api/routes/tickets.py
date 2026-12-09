"""Tickets: fields that need a person (mismatched or missing rules)."""

from fastapi import APIRouter
from sqlalchemy import select

from concord.api.deps import DB, CurrentUser, load_workflow
from concord.contracts import TicketStatus
from concord.errors import NotFound
from concord.models import Ticket
from concord.pipeline.review import resolve_ticket
from concord.schemas import ResolveTicket, TicketOut

router = APIRouter(tags=["tickets"])


def _load(db: DB, ticket_id: int) -> Ticket:
    """Load a ticket by id, or raise NotFound (404)."""
    t = db.get(Ticket, ticket_id)
    if t is None:
        raise NotFound(f"Ticket {ticket_id} not found.")
    return t


@router.get("/workflows/{workflow_id}/tickets", response_model=list[TicketOut])
def list_tickets(
    workflow_id: int,
    db: DB,
    status: TicketStatus | None = None,
    run: int | None = None,
    all_runs: bool = False,
) -> list[Ticket]:
    """Tickets of the current run (or `run=n`, or `all_runs=true`), optionally by status."""
    wf = load_workflow(db, workflow_id)
    q = select(Ticket).where(Ticket.workflow_id == wf.id).order_by(Ticket.id)
    if not all_runs:
        q = q.where(Ticket.run_no == (run or wf.run_no))
    if status is not None:
        q = q.where(Ticket.status == status)
    return list(db.scalars(q))


@router.get("/tickets/{ticket_id}", response_model=TicketOut)
def get_ticket(ticket_id: int, db: DB) -> Ticket:
    """One ticket: both sides' rules with evidence, and exactly what differs."""
    return _load(db, ticket_id)


@router.post("/tickets/{ticket_id}/resolve", response_model=TicketOut)
def resolve(ticket_id: int, body: ResolveTicket, db: DB, user: CurrentUser) -> Ticket:
    """Resolve a ticket (use protocol, use lab feed, correct with rules) or bypass it.

    Closing the last open ticket writes the validated dataset and moves the
    workflow to CRF generation.
    """
    ticket = resolve_ticket(
        db,
        _load(db, ticket_id),
        action=body.action,
        reason=body.reason,
        user=user,
        rules=body.rules,
    )
    db.commit()
    return ticket
