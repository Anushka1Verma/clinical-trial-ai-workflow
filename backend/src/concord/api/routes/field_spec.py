"""Field spec review (edit + confirm) and the lab feed CSV template."""

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

from concord.api.deps import DB, CurrentUser, load_workflow
from concord.contracts import EventType, FieldSpecEdited, Stage, WorkflowStatus
from concord.errors import Conflict
from concord.events import emit
from concord.models import Workflow
from concord.pipeline.lab_feed import template_csv
from concord.pipeline.spec_store import confirm_spec, load_spec, save_spec
from concord.schemas import FieldSpecOut, FieldSpecUpdate, FieldSpecView

router = APIRouter(tags=["field spec"])


def _view(wf: Workflow) -> FieldSpecView:
    """The workflow's field spec with its confirmation state."""
    return FieldSpecView(
        fields=[FieldSpecOut.model_validate(f) for f in wf.fields],
        confirmed_at=wf.spec_confirmed_at,
        confirmed_by=wf.spec_confirmed_by,
        reused_from_workflow_id=wf.spec_reused_from,
        fingerprint=wf.spec_fingerprint,
    )


@router.get("/workflows/{workflow_id}/field-spec", response_model=FieldSpecView)
def get_field_spec(workflow_id: int, db: DB) -> FieldSpecView:
    """The fields Phase 1 will fill: found in the protocol by the LLM, plus any field
    only the optional CRF/SAP templates ask for."""
    return _view(load_workflow(db, workflow_id))


@router.put("/workflows/{workflow_id}/field-spec", response_model=FieldSpecView)
def update_field_spec(
    workflow_id: int, body: FieldSpecUpdate, db: DB, user: CurrentUser
) -> FieldSpecView:
    """Replace the draft field spec (add, edit or remove fields) before confirming it.

    409 unless the workflow is waiting for field spec review.
    """
    wf = load_workflow(db, workflow_id)
    if (wf.stage, wf.status) != (Stage.FIELD_SPEC, WorkflowStatus.NEEDS_REVIEW):
        raise Conflict("The field spec can only be edited while it is waiting for review.")
    save_spec(db, wf, body.fields, origin="edited")
    emit(
        db,
        EventType.FIELD_SPEC_EDITED,
        workflow=wf,
        actor_id=user.id,
        payload=FieldSpecEdited(fields=len(body.fields)),
    )
    db.commit()
    db.refresh(wf)
    return _view(wf)


@router.post("/workflows/{workflow_id}/field-spec/confirm", response_model=FieldSpecView)
def confirm_field_spec(workflow_id: int, db: DB, user: CurrentUser) -> FieldSpecView:
    """Confirm the field spec; extraction starts. It is reused for re-runs and for other
    workflows with the identical protocol and templates."""
    wf = load_workflow(db, workflow_id)
    confirm_spec(db, wf, user.id)
    db.commit()
    return _view(wf)


@router.get("/lab-feed/template.csv", response_class=PlainTextResponse)
def lab_feed_template() -> PlainTextResponse:
    """A blank lab feed CSV with the required columns and two example rows."""
    return PlainTextResponse(
        template_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="lab_feed_template.csv"'},
    )


@router.get("/workflows/{workflow_id}/lab-feed-template.csv", response_class=PlainTextResponse)
def workflow_lab_feed_template(workflow_id: int, db: DB) -> PlainTextResponse:
    """A lab feed CSV pre-filled with one row per field of this workflow's spec."""
    wf = load_workflow(db, workflow_id)
    return PlainTextResponse(
        template_csv(load_spec(wf) or None),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{wf.protocol_number}_lab_feed.csv"'
        },
    )
