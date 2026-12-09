"""Record events (the audit trail) and turn the ones people care about into notifications."""

from pydantic import BaseModel
from sqlalchemy.orm import Session

from concord.contracts import STAGE_LABELS, EventType, StageChanged, WorkflowStatus
from concord.models import Event, Notification, Workflow


def emit(
    session: Session,
    event_type: EventType,
    *,
    workflow: Workflow | None,
    payload: BaseModel,
    actor_id: int | None = None,
) -> Event:
    """Record an event (audit trail) and, when it matters to a person, a notification.

    Args:
        session: Open session (caller commits).
        event_type: What happened.
        workflow: The workflow it concerns (None for global events).
        payload: The event's typed details (a contracts.py model).
        actor_id: Who did it; None means the system.

    Returns:
        The new Event row.
    """
    event = Event(
        workflow_id=workflow.id if workflow else None,
        type=event_type.value,
        actor_id=actor_id,
        payload=payload.model_dump(mode="json"),
    )
    session.add(event)
    session.flush()

    message = _notification_text(event_type, workflow, payload)
    if message and workflow is not None:
        title, body = message
        session.add(
            Notification(
                user_id=workflow.owner_id,
                event_id=event.id,
                workflow_id=workflow.id,
                title=title,
                body=body,
            )
        )
    return event


def _notification_text(
    event_type: EventType, workflow: Workflow | None, payload: BaseModel
) -> tuple[str, str] | None:
    """Title and body for the owner's notification, or None when the event isn't one.

    Only stage changes notify: needs review, failed, complete, or moved to a new stage.
    """
    if workflow is None or event_type != EventType.STAGE_CHANGED:
        return None
    assert isinstance(payload, StageChanged)
    name = workflow.protocol_number
    detail = payload.detail or ""
    if payload.to_status == WorkflowStatus.NEEDS_REVIEW:
        return f"{name} needs your review", detail
    if payload.to_status == WorkflowStatus.FAILED:
        return f"{name}: {STAGE_LABELS[payload.to_stage]} failed", detail
    if payload.to_status == WorkflowStatus.COMPLETE:
        return f"{name} is complete", detail
    if payload.to_stage != payload.from_stage:
        return f"{name} moved to {STAGE_LABELS[payload.to_stage]}", detail
    return None
