"""Manual review: a person resolves or bypasses a ticket.

    use_protocol  -> the field takes the protocol's verified rules
    use_lab_feed  -> the field takes the lab feed's rules
    correct       -> the reviewer enters the rules
    bypass        -> the field is left empty (the CRF leaves it blank)

Every decision needs a reason and is recorded in the audit trail. When the last
open ticket of the run is closed, the validated dataset is written and the workflow
moves to CRF generation. To fix a source file instead, upload the corrected file
and re-run Phase 1 (runs.start_run); open tickets are then superseded.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from concord.contracts import (
    EventType,
    FieldStatus,
    ResolutionAction,
    Rule,
    Stage,
    TicketResolved,
    TicketStatus,
    ValueSource,
    WorkflowStatus,
)
from concord.errors import Conflict, Invalid
from concord.events import emit
from concord.models import Ticket, User, ValidatedField, utcnow
from concord.pipeline.dataset import complete_phase1, open_ticket_count


def _rules_from(entries: list[dict], *, verified_only: bool) -> list[Rule]:
    """Rules stored on a ticket side (protocol_rules / lab_rules) as Rule objects."""
    return [
        Rule.model_validate(e["rule"])
        for e in entries
        if e.get("verified", True) or not verified_only
    ]


def resolve_ticket(
    session: Session,
    ticket: Ticket,
    *,
    action: ResolutionAction,
    reason: str,
    user: User,
    rules: list[Rule] | None = None,
) -> Ticket:
    """Close a ticket with a reviewer's decision and update the validated field.

    Args:
        session: Open session (caller commits).
        ticket: The ticket; must be open and belong to the workflow's current run.
        action: What to do (see module docstring).
        reason: Why; required, recorded in the audit trail.
        user: The reviewer.
        rules: The rules to use; required for `correct`, ignored otherwise.

    Returns:
        The updated ticket.

    Raises:
        Conflict: The ticket is not open, or the workflow is not waiting for review.
        Invalid: No reason, or the chosen source has no rules, or `correct` without rules.
    """
    wf = ticket.workflow
    if ticket.status != TicketStatus.OPEN:
        raise Conflict(f"Ticket TCK-{ticket.id:04d} is already {ticket.status.value}.")
    if (wf.stage, wf.status) != (Stage.CONSISTENCY_CHECK, WorkflowStatus.NEEDS_REVIEW):
        raise Conflict("This workflow is not waiting for review.")
    if not reason.strip():
        raise Invalid("A reason is required; it is recorded in the audit trail.")

    # Decide the field's rules from the action.
    if action == ResolutionAction.USE_PROTOCOL:
        chosen = _rules_from(ticket.protocol_rules, verified_only=True)
        source, status = ValueSource.PROTOCOL, FieldStatus.CORRECTED
        if not chosen:
            raise Invalid("The protocol has no verified rules for this field. Use 'correct'.")
    elif action == ResolutionAction.USE_LAB_FEED:
        chosen = _rules_from(ticket.lab_rules, verified_only=False)
        source, status = ValueSource.LAB_FEED, FieldStatus.CORRECTED
        if not chosen:
            raise Invalid("The lab feed has no rules for this field. Use 'correct'.")
    elif action == ResolutionAction.CORRECT:
        if not rules:
            raise Invalid("Enter at least one rule to correct this field.")
        chosen = list(rules)
        source, status = ValueSource.REVIEWER, FieldStatus.CORRECTED
    else:  # BYPASS: the CRF leaves this field blank
        chosen = None
        source, status = ValueSource.REVIEWER, FieldStatus.BYPASSED

    stored = [r.model_dump(mode="json") for r in chosen] if chosen is not None else None

    # Close the ticket.
    ticket.status = (
        TicketStatus.BYPASSED if action == ResolutionAction.BYPASS else TicketStatus.RESOLVED
    )
    ticket.action = action
    ticket.resolved_rules = stored
    ticket.resolution_reason = reason.strip()
    ticket.resolved_by = user.id
    ticket.resolved_at = utcnow()

    # Upsert the validated field.
    field = session.scalar(
        select(ValidatedField).where(
            ValidatedField.workflow_id == ticket.workflow_id,
            ValidatedField.field_key == ticket.field_key,
        )
    )
    if field is None:
        field = ValidatedField(workflow_id=ticket.workflow_id, field_key=ticket.field_key)
        session.add(field)
    field.run_no = ticket.run_no
    field.rules = stored
    field.status = status
    field.source = source
    field.ticket_id = ticket.id
    field.evidence = {
        "protocol": [e["evidence"] for e in ticket.protocol_rules],
        "lab_feed": [e["evidence"] for e in ticket.lab_rules],
    }

    emit(
        session,
        EventType.TICKET_RESOLVED,
        workflow=wf,
        actor_id=user.id,
        payload=TicketResolved(
            ticket_id=ticket.id,
            field_key=ticket.field_key,
            action=action,
            rules=chosen,
            reason=ticket.resolution_reason,
        ),
    )
    session.flush()

    # Last open ticket closed -> Phase 1 is done.
    if open_ticket_count(session, wf) == 0:
        complete_phase1(
            session,
            wf,
            detail="All discrepancies resolved. Validated dataset ready for CRF generation.",
            actor_id=user.id,
        )
    return ticket
