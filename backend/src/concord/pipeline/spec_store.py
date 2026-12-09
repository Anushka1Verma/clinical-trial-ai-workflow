"""Save, load, reuse and confirm a workflow's field spec (database side of field_spec.py)."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from concord import queue
from concord.contracts import (
    EventType,
    FieldSpec,
    FieldSpecConfirmed,
    JobType,
    Stage,
    WorkflowJob,
    WorkflowStatus,
)
from concord.errors import Conflict, Invalid
from concord.events import emit
from concord.models import FieldDefinition, Workflow, utcnow
from concord.pipeline.stages import transition


def to_spec(row: FieldDefinition) -> FieldSpec:
    """A stored field definition as a FieldSpec."""
    return FieldSpec(
        key=row.key,
        label=row.label,
        description=row.description,
        found_in=row.found_in,
        protocol_location=row.protocol_location or "",
        source_template=row.source_template,
        template_location=row.template_location,
        parameter=row.parameter,
        loinc_code=row.loinc_code,
        search_terms=list(row.search_terms or []),
        timepoint=row.timepoint or "",
    )


def load_spec(wf: Workflow) -> list[FieldSpec]:
    """The workflow's current field spec, in review order."""
    return [to_spec(r) for r in wf.fields]


def save_spec(session: Session, wf: Workflow, specs: list[FieldSpec], origin: str) -> None:
    """Replace the workflow's field spec.

    Args:
        session: Open session (caller commits).
        wf: The workflow.
        specs: The new list; keys must be unique.
        origin: "llm" (drafted), "edited" (changed by a person) or "reused" (copied).

    Raises:
        Invalid: Two fields share a key.
    """
    keys = [s.key for s in specs]
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    if dupes:
        raise Invalid(f"Field keys must be unique: {', '.join(dupes)}.")
    session.execute(delete(FieldDefinition).where(FieldDefinition.workflow_id == wf.id))
    session.flush()
    for i, s in enumerate(specs):
        session.add(
            FieldDefinition(
                workflow_id=wf.id,
                position=i,
                key=s.key,
                label=s.label,
                description=s.description,
                found_in=s.found_in,
                protocol_location=s.protocol_location,
                source_template=s.source_template,
                template_location=s.template_location,
                parameter=s.parameter,
                loinc_code=s.loinc_code,
                search_terms=s.search_terms,
                timepoint=s.timepoint,
                origin=origin,
            )
        )
    session.flush()
    session.expire(wf, ["fields"])  # reload the relationship on next access


def find_confirmed(session: Session, fingerprint: str, exclude_id: int) -> Workflow | None:
    """Another workflow whose spec for the same inputs was confirmed by a person.

    Args:
        session: Open session.
        fingerprint: field_spec.spec_fingerprint of the protocol (+ templates, if any).
        exclude_id: The asking workflow (not a candidate for itself).

    Returns:
        The most recently confirmed such workflow, or None.
    """
    return session.scalar(
        select(Workflow)
        .where(
            Workflow.spec_fingerprint == fingerprint,
            Workflow.spec_confirmed_at.is_not(None),
            Workflow.id != exclude_id,
        )
        .order_by(Workflow.spec_confirmed_at.desc())
        .limit(1)
    )


def proceed_to_extraction(
    session: Session, wf: Workflow, *, detail: str, actor_id: int | None = None
) -> None:
    """Move from FIELD_SPEC to EXTRACTION and queue the extraction job."""
    transition(
        session,
        wf,
        stage=Stage.EXTRACTION,
        status=WorkflowStatus.RUNNING,
        detail=detail,
        actor_id=actor_id,
    )
    queue.enqueue(session, JobType.EXTRACT, WorkflowJob(workflow_id=wf.id), workflow_id=wf.id)


def confirm_spec(session: Session, wf: Workflow, user_id: int) -> None:
    """A person confirms the drafted field spec; extraction starts.

    Args:
        session: Open session (caller commits).
        wf: The workflow; must be at FIELD_SPEC / NEEDS_REVIEW.
        user_id: The reviewer (recorded in the audit trail).

    Raises:
        Conflict: The workflow is not waiting for spec confirmation.
        Invalid: The spec is empty.
    """
    if (wf.stage, wf.status) != (Stage.FIELD_SPEC, WorkflowStatus.NEEDS_REVIEW):
        raise Conflict("The field spec is not waiting for confirmation.")
    if not wf.fields:
        raise Invalid("The field spec is empty. Add at least one field before confirming.")
    wf.spec_confirmed_at = utcnow()
    wf.spec_confirmed_by = user_id
    wf.spec_reused_from = None
    emit(
        session,
        EventType.FIELD_SPEC_CONFIRMED,
        workflow=wf,
        actor_id=user_id,
        payload=FieldSpecConfirmed(fields=len(wf.fields), fingerprint=wf.spec_fingerprint or ""),
    )
    proceed_to_extraction(
        session,
        wf,
        detail=f"Field spec confirmed ({len(wf.fields)} fields). Extracting rules.",
        actor_id=user_id,
    )
