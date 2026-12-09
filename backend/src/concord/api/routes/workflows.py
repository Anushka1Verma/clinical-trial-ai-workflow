"""Workflows: create, start/re-run Phase 1, and read its results."""

import json
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from concord.api.deps import DB, CurrentUser, load_workflow
from concord.contracts import EventType, WorkflowCreated, WorkflowStatus
from concord.errors import NotFound
from concord.events import emit
from concord.models import Artifact, Event, ExtractedRule, ValidatedField, Workflow
from concord.pipeline.dataset import build_dataset, latest_dataset, open_ticket_count
from concord.pipeline.runs import missing_files, start_run
from concord.pipeline.stages import can_rerun
from concord.schemas import (
    ArtifactOut,
    EventOut,
    ExtractedRuleOut,
    FieldOut,
    FileOut,
    UserOut,
    WorkflowCreate,
    WorkflowOut,
)
from concord.storage import get_storage

router = APIRouter(tags=["workflows"])


def to_out(db: Session, wf: Workflow) -> WorkflowOut:
    """A workflow as the frontend sees it (with derived counts and flags)."""
    return WorkflowOut(
        id=wf.id,
        protocol_number=wf.protocol_number,
        title=wf.title,
        sponsor=wf.sponsor,
        phase=wf.phase,
        stage=wf.stage,
        status=wf.status,
        run_no=wf.run_no,
        owner=UserOut.model_validate(wf.owner),
        files=[FileOut.model_validate(f) for f in wf.files],
        missing_files=missing_files(wf),
        open_tickets=open_ticket_count(db, wf),
        can_rerun=can_rerun(wf),
        spec_confirmed_at=wf.spec_confirmed_at,
        spec_reused_from=wf.spec_reused_from,
        created_at=wf.created_at,
        updated_at=wf.updated_at,
    )


@router.get("/workflows", response_model=list[WorkflowOut])
def list_workflows(db: DB, status: WorkflowStatus | None = None) -> list[WorkflowOut]:
    """All workflows, most recently changed first (optionally only one status)."""
    q = select(Workflow).order_by(Workflow.updated_at.desc())
    if status is not None:
        q = q.where(Workflow.status == status)
    return [to_out(db, wf) for wf in db.scalars(q)]


@router.post("/workflows", response_model=WorkflowOut, status_code=status.HTTP_201_CREATED)
def create_workflow(body: WorkflowCreate, db: DB, user: CurrentUser) -> WorkflowOut:
    """Create a workflow (stage: files). Upload the protocol and lab feed next; the CRF
    and SAP templates are optional."""
    wf = Workflow(**body.model_dump(), owner_id=user.id)
    db.add(wf)
    db.flush()
    emit(
        db,
        EventType.WORKFLOW_CREATED,
        workflow=wf,
        actor_id=user.id,
        payload=WorkflowCreated(protocol_number=wf.protocol_number, title=wf.title),
    )
    db.commit()
    db.refresh(wf)
    return to_out(db, wf)


@router.get("/workflows/{workflow_id}", response_model=WorkflowOut)
def get_workflow(workflow_id: int, db: DB) -> WorkflowOut:
    """One workflow with its files, missing files, open ticket count and re-run flag."""
    return to_out(db, load_workflow(db, workflow_id))


@router.post(
    "/workflows/{workflow_id}/start",
    response_model=WorkflowOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_phase1(workflow_id: int, db: DB, user: CurrentUser) -> WorkflowOut:
    """Start Phase 1 once the protocol and lab feed are uploaded. The work runs in the worker.

    422 when files are missing; 409 when it has already started.
    """
    wf = load_workflow(db, workflow_id)
    start_run(db, wf, actor_id=user.id, rerun=False)
    db.commit()
    return to_out(db, wf)


@router.post(
    "/workflows/{workflow_id}/rerun",
    response_model=WorkflowOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def rerun_phase1(workflow_id: int, db: DB, user: CurrentUser) -> WorkflowOut:
    """Run Phase 1 again, e.g. after uploading a corrected protocol or lab feed.

    Open tickets are superseded. If the protocol and templates are unchanged, the
    confirmed field spec is reused and the run goes straight to extraction; if the
    protocol changed, fields are found again and the confirmed ones carried over for
    review. 409 while something runs or once Phase 2 has started.
    """
    wf = load_workflow(db, workflow_id)
    start_run(db, wf, actor_id=user.id, rerun=True)
    db.commit()
    return to_out(db, wf)


@router.get("/workflows/{workflow_id}/fields", response_model=list[FieldOut])
def validated_fields(workflow_id: int, db: DB) -> list[ValidatedField]:
    """Validated fields so far (matched, corrected or bypassed)."""
    load_workflow(db, workflow_id)
    return list(
        db.scalars(
            select(ValidatedField)
            .where(ValidatedField.workflow_id == workflow_id)
            .order_by(ValidatedField.field_key)
        )
    )


@router.get("/workflows/{workflow_id}/extracted", response_model=list[ExtractedRuleOut])
def extracted_rules(workflow_id: int, db: DB, run: int | None = None) -> list[ExtractedRule]:
    """Raw rules from both sources for a run (default: the current run)."""
    wf = load_workflow(db, workflow_id)
    return list(
        db.scalars(
            select(ExtractedRule)
            .where(ExtractedRule.workflow_id == wf.id, ExtractedRule.run_no == (run or wf.run_no))
            .order_by(ExtractedRule.field_key, ExtractedRule.source, ExtractedRule.id)
        )
    )


@router.get("/workflows/{workflow_id}/dataset")
def dataset(workflow_id: int, db: DB) -> dict[str, Any]:
    """The validated dataset (Phase 1 output), as written when Phase 1 completed.

    404 until Phase 1 has completed at least once.
    """
    wf = load_workflow(db, workflow_id)
    artifact = latest_dataset(db, wf)
    if artifact is None:
        raise NotFound("Phase 1 has not completed yet; see /dataset/preview.")
    return json.loads(get_storage().path(artifact.storage_key).read_text(encoding="utf-8"))


@router.get("/workflows/{workflow_id}/dataset/preview")
def dataset_preview(workflow_id: int, db: DB) -> dict[str, Any]:
    """The dataset as it stands now, with unresolved fields shown as 'pending'."""
    return build_dataset(db, load_workflow(db, workflow_id))


@router.get("/workflows/{workflow_id}/artifacts", response_model=list[ArtifactOut])
def list_artifacts(workflow_id: int, db: DB) -> list[Artifact]:
    """Files the pipeline produced (protocol JSON, validated datasets), newest first."""
    load_workflow(db, workflow_id)
    return list(
        db.scalars(
            select(Artifact).where(Artifact.workflow_id == workflow_id).order_by(Artifact.id.desc())
        )
    )


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: int, db: DB) -> FileResponse:
    """Download a produced file."""
    a = db.get(Artifact, artifact_id)
    if a is None:
        raise NotFound(f"Artifact {artifact_id} not found.")
    return FileResponse(
        get_storage().path(a.storage_key), filename=a.filename, media_type="application/json"
    )


@router.get("/workflows/{workflow_id}/events", response_model=list[EventOut])
def activity(workflow_id: int, db: DB) -> list[Event]:
    """The workflow's audit trail, newest first."""
    load_workflow(db, workflow_id)
    return list(
        db.scalars(select(Event).where(Event.workflow_id == workflow_id).order_by(Event.id.desc()))
    )
