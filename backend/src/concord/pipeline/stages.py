"""Which stage can follow which, and the one function that moves a workflow."""

from sqlalchemy.orm import Session

from concord.contracts import EventType, Stage, StageChanged, WorkflowStatus
from concord.errors import Conflict
from concord.events import emit
from concord.models import Workflow

NEXT_STAGE: dict[Stage, Stage | None] = {
    Stage.FILES: Stage.FIELD_SPEC,
    Stage.FIELD_SPEC: Stage.EXTRACTION,
    Stage.EXTRACTION: Stage.CONSISTENCY_CHECK,
    Stage.CONSISTENCY_CHECK: Stage.CRF_GENERATION,
    Stage.CRF_GENERATION: Stage.SAP_COMPUTATION,
    Stage.SAP_COMPUTATION: Stage.COMPLETE,
    Stage.COMPLETE: None,
}

# Phase 1 can be run again from any of these stages (e.g. after a corrected protocol
# is uploaded), as long as nothing is running. Once Phase 2 starts, it can't.
RERUNNABLE_STAGES = {
    Stage.FIELD_SPEC,
    Stage.EXTRACTION,
    Stage.CONSISTENCY_CHECK,
    Stage.CRF_GENERATION,
}


def can_rerun(wf: Workflow) -> bool:
    """Can Phase 1 be run again for this workflow right now?

    Args:
        wf: The workflow.

    Returns:
        True when it is in a Phase 1 stage (or waiting at the start of Phase 2) and
        no job is working on it.
    """
    if wf.stage not in RERUNNABLE_STAGES or wf.status == WorkflowStatus.RUNNING:
        return False
    # In CRF generation, only while Phase 2 has not started.
    return wf.stage != Stage.CRF_GENERATION or wf.status == WorkflowStatus.WAITING


def can_change_files(wf: Workflow) -> bool:
    """Can source files be uploaded or replaced now? (Before the first run, or when re-runnable.)"""
    return wf.stage == Stage.FILES or can_rerun(wf)


def transition(
    session: Session,
    workflow: Workflow,
    *,
    stage: Stage,
    status: WorkflowStatus,
    detail: str | None = None,
    actor_id: int | None = None,
    rerun: bool = False,
) -> None:
    """Move a workflow to a stage/status and record it (event + notification).

    Args:
        session: The open database session (the caller commits).
        workflow: The workflow to move.
        stage: The target stage: the current one, or the next one in NEXT_STAGE.
        status: The target status.
        detail: A sentence for the activity log and the notification body.
        actor_id: Who caused it (None = the system).
        rerun: Allow going back to FIELD_SPEC to run Phase 1 again.

    Raises:
        Conflict: The move is not allowed.
    """
    if rerun:
        if stage != Stage.FIELD_SPEC or not can_rerun(workflow):
            raise Conflict(f"Phase 1 cannot be re-run from {workflow.stage}/{workflow.status}.")
    elif stage != workflow.stage and NEXT_STAGE[workflow.stage] != stage:
        raise Conflict(f"Cannot move from {workflow.stage} to {stage}.")
    payload = StageChanged(
        from_stage=workflow.stage,
        to_stage=stage,
        from_status=workflow.status,
        to_status=status,
        detail=detail,
    )
    workflow.stage = stage
    workflow.status = status
    emit(session, EventType.STAGE_CHANGED, workflow=workflow, payload=payload, actor_id=actor_id)
