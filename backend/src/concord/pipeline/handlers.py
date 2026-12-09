"""Phase 1 job handlers. Each runs inside one database transaction in the worker.

    phase1.build_field_spec  -> FIELD_SPEC needs_review (a person confirms)
                                or straight to EXTRACTION when a confirmed spec exists
    phase1.extract           -> protocol rules + lab feed rules stored, then CONSISTENCY_CHECK
    phase1.check_consistency -> tickets (needs_review), or the validated dataset

If a handler raises, its whole transaction rolls back and the job is retried, so
handlers never leave half-written results. Each handler first checks the workflow
is still at its stage; a job for a workflow that moved on is skipped.
"""

import json
import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from concord import queue
from concord.config import get_settings
from concord.contracts import (
    ArtifactKind,
    ConsistencyCompleted,
    EventType,
    ExtractionCompleted,
    FieldSpecConfirmed,
    FieldSpecDrafted,
    FieldStatus,
    FileKind,
    JobType,
    Rule,
    Stage,
    TicketOpened,
    TicketReason,
    ValueSource,
    WorkflowJob,
    WorkflowStatus,
)
from concord.events import emit
from concord.llm import get_llm
from concord.models import ExtractedRule, Ticket, ValidatedField, Workflow, utcnow
from concord.pipeline.consistency import Outcome, compare_field
from concord.pipeline.dataset import complete_phase1, save_artifact
from concord.pipeline.extraction import extract_protocol_rules
from concord.pipeline.field_spec import build_field_spec, template_fingerprint
from concord.pipeline.lab_feed import check_lab_feed
from concord.pipeline.protocol import get_parser
from concord.pipeline.search import PassageIndex, searchable
from concord.pipeline.spec_store import find_confirmed, load_spec, proceed_to_extraction, save_spec
from concord.pipeline.stages import transition
from concord.pipeline.templates import read_templates
from concord.storage import get_storage

log = logging.getLogger(__name__)


def _workflow_at(session: Session, workflow_id: int, stage: Stage) -> Workflow | None:
    """Load the workflow if it is still at `stage` and running; None means skip the job.

    Args:
        session: Open session.
        workflow_id: From the job payload.
        stage: The stage this job type works on.

    Returns:
        The workflow, or None when it was deleted or has moved on (a stale job).
    """
    wf = session.get(Workflow, workflow_id)
    if wf is None or wf.stage != stage or wf.status != WorkflowStatus.RUNNING:
        log.info("Skipping job for workflow %s: not running at stage %s", workflow_id, stage)
        return None
    return wf


def _path(wf: Workflow, kind: FileKind):  # noqa: ANN202 - returns pathlib.Path
    """Local path of one of the workflow's uploaded files."""
    f = wf.file(kind)
    if f is None:  # start_run checks this; only possible if a file row was deleted since
        raise RuntimeError(f"The {kind.value} file is missing.")
    return get_storage().path(f.storage_key)


# ---------------------------------------------------------------- 1. field spec


def handle_build_field_spec(session: Session, payload: WorkflowJob) -> None:
    """Get a field spec for the workflow's templates: reuse a confirmed one, or draft one.

    Order of preference:
      1. This workflow's own confirmed spec, if the templates have not changed
         (a re-run after a protocol fix) -> straight to extraction.
      2. A spec confirmed by another workflow with byte-identical templates
         -> copied, counted as confirmed, straight to extraction.
      3. Otherwise read the templates and let the LLM draft one -> a person reviews it.

    Args:
        session: Open session; committed by the worker on success.
        payload: Which workflow.
    """
    wf = _workflow_at(session, payload.workflow_id, Stage.FIELD_SPEC)
    if wf is None:
        return
    crf, sap = wf.file(FileKind.CRF_TEMPLATE), wf.file(FileKind.SAP_TEMPLATE)
    assert crf is not None and sap is not None
    fingerprint = template_fingerprint(crf.sha256, sap.sha256)

    # 1. Same templates as this workflow's confirmed spec.
    if wf.spec_fingerprint == fingerprint and wf.spec_confirmed_at and wf.fields:
        proceed_to_extraction(
            session,
            wf,
            detail=f"Templates unchanged; reusing the confirmed field spec "
            f"({len(wf.fields)} fields).",
        )
        return

    # 2. Another workflow already confirmed a spec for these exact templates.
    other = find_confirmed(session, fingerprint, exclude_id=wf.id)
    if other is not None:
        save_spec(session, wf, load_spec(other), origin="reused")
        wf.spec_fingerprint = fingerprint
        wf.spec_confirmed_at = utcnow()
        wf.spec_confirmed_by = other.spec_confirmed_by
        wf.spec_reused_from = other.id
        emit(
            session,
            EventType.FIELD_SPEC_CONFIRMED,
            workflow=wf,
            payload=FieldSpecConfirmed(
                fields=len(wf.fields),
                template_fingerprint=fingerprint,
                reused_from_workflow_id=other.id,
            ),
        )
        proceed_to_extraction(
            session,
            wf,
            detail=f"Same templates as {other.protocol_number} (workflow {other.id}); "
            f"reusing its confirmed field spec ({len(wf.fields)} fields).",
        )
        return

    # 3. Draft a new spec with the LLM; a person confirms it through the API.
    s = get_settings()
    items = read_templates(_path(wf, FileKind.CRF_TEMPLATE), _path(wf, FileKind.SAP_TEMPLATE))
    specs = build_field_spec(items, get_llm(), batch_size=s.spec_batch_size)
    save_spec(session, wf, specs, origin="llm")
    wf.spec_fingerprint = fingerprint
    wf.spec_confirmed_at = None
    wf.spec_confirmed_by = None
    wf.spec_reused_from = None
    emit(
        session,
        EventType.FIELD_SPEC_DRAFTED,
        workflow=wf,
        payload=FieldSpecDrafted(fields=len(specs), template_fingerprint=fingerprint),
    )
    detail = (
        f"{len(specs)} lab-rule fields found in the templates. Review and confirm the field spec."
        if specs
        else "No lab-rule fields were found in the templates. Add them by hand, then confirm."
    )
    transition(
        session, wf, stage=Stage.FIELD_SPEC, status=WorkflowStatus.NEEDS_REVIEW, detail=detail
    )


# ---------------------------------------------------------------- 2. extraction


def handle_extract(session: Session, payload: WorkflowJob) -> None:
    """Protocol PDF -> JSON -> rules per field (LLM, verified); lab feed CSV -> rules.

    Steps:
      1. Read the lab feed (deterministic; it was validated at upload).
      2. Convert the protocol with Docling; save the JSON as an artifact.
      3. Index its passages; for each field, search + LLM extraction + verification.
      4. Store every rule (this run's earlier attempt, if any, is replaced).
      5. Move to the consistency check.

    Args:
        session: Open session; committed by the worker on success.
        payload: Which workflow.
    """
    wf = _workflow_at(session, payload.workflow_id, Stage.EXTRACTION)
    if wf is None:
        return
    s = get_settings()
    specs = load_spec(wf)

    # 1. Lab feed.
    lab = check_lab_feed(_path(wf, FileKind.LAB_FEED))

    # 2. Protocol PDF -> structured JSON (kept for the audit trail) -> passages.
    parsed = get_parser().parse(_path(wf, FileKind.PROTOCOL))
    save_artifact(
        session,
        wf,
        ArtifactKind.PROTOCOL_JSON,
        f"{wf.protocol_number}_protocol_run{wf.run_no}.json",
        json.dumps(parsed.document, ensure_ascii=False).encode(),
    )

    # 3. Find and extract each field's rules.
    llm = get_llm()
    passages = searchable(parsed.passages, s.search_exclude_sections)
    index = PassageIndex(passages, llm if s.embed_model else None)
    found = extract_protocol_rules(specs, index, llm, top_k=s.extract_top_k)

    # 4. Store (replace anything from a failed earlier attempt of this run).
    session.execute(
        delete(ExtractedRule).where(
            ExtractedRule.workflow_id == wf.id, ExtractedRule.run_no == wf.run_no
        )
    )
    for f in found:
        session.add(
            ExtractedRule(
                workflow_id=wf.id,
                run_no=wf.run_no,
                field_key=f.field_key,
                source=ValueSource.PROTOCOL,
                rule=f.rule.model_dump(mode="json"),
                evidence=f.evidence,
                verified=f.verified,
                note=f.note,
            )
        )
    for row in lab.rows:
        session.add(
            ExtractedRule(
                workflow_id=wf.id,
                run_no=wf.run_no,
                field_key=row.field_key,
                source=ValueSource.LAB_FEED,
                rule=row.rule.model_dump(mode="json"),
                evidence={"line": row.line},
            )
        )

    unverified = sum(not f.verified for f in found)
    emit(
        session,
        EventType.EXTRACTION_COMPLETED,
        workflow=wf,
        payload=ExtractionCompleted(
            run_no=wf.run_no,
            fields_requested=len(specs),
            protocol_passages=len(parsed.passages),
            protocol_rules=len(found) - unverified,
            protocol_rules_unverified=unverified,
            lab_rules=len(lab.rows),
        ),
    )
    # 5. Next stage.
    transition(
        session,
        wf,
        stage=Stage.CONSISTENCY_CHECK,
        status=WorkflowStatus.RUNNING,
        detail=f"{len(found) - unverified} protocol rules and {len(lab.rows)} lab feed rules "
        f"extracted for {len(specs)} fields.",
    )
    queue.enqueue(
        session, JobType.CHECK_CONSISTENCY, WorkflowJob(workflow_id=wf.id), workflow_id=wf.id
    )


# ---------------------------------------------------------------- 3. consistency check


def _entry(row: ExtractedRule) -> dict[str, Any]:
    """How an extracted rule is shown on a ticket."""
    return {"rule": row.rule, "evidence": row.evidence, "verified": row.verified, "note": row.note}


def handle_check_consistency(session: Session, payload: WorkflowJob) -> None:
    """Compare protocol and lab feed rules field by field; open tickets or finish Phase 1.

    For every field of the spec:
      - both sources hold the same rules  -> a MATCHED validated field;
      - anything differs or is missing    -> a ticket listing exactly what differs.
    No tickets -> the validated dataset is written and the workflow moves to CRF generation.

    Args:
        session: Open session; committed by the worker on success.
        payload: Which workflow.
    """
    wf = _workflow_at(session, payload.workflow_id, Stage.CONSISTENCY_CHECK)
    if wf is None:
        return
    specs = load_spec(wf)
    rows = session.scalars(
        select(ExtractedRule).where(
            ExtractedRule.workflow_id == wf.id, ExtractedRule.run_no == wf.run_no
        )
    ).all()
    protocol: dict[str, list[ExtractedRule]] = defaultdict(list)
    lab: dict[str, list[ExtractedRule]] = defaultdict(list)
    for r in rows:
        (protocol if r.source == ValueSource.PROTOCOL else lab)[r.field_key].append(r)

    # Start clean for this run (a retried job must not double up).
    session.execute(delete(ValidatedField).where(ValidatedField.workflow_id == wf.id))
    session.execute(delete(Ticket).where(Ticket.workflow_id == wf.id, Ticket.run_no == wf.run_no))

    # The latest ticket per field from earlier runs, so reviewers see what was decided before.
    previous: dict[str, int] = {}
    for t in session.scalars(
        select(Ticket)
        .where(Ticket.workflow_id == wf.id, Ticket.run_no < wf.run_no)
        .order_by(Ticket.id)
    ):
        previous[t.field_key] = t.id

    matched = 0
    opened: list[Ticket] = []
    for spec in specs:
        p_rows = protocol.get(spec.key, [])
        l_rows = lab.get(spec.key, [])
        verified = [Rule.model_validate(r.rule) for r in p_rows if r.verified]
        lab_rules = [Rule.model_validate(r.rule) for r in l_rows]
        result = compare_field(spec.key, verified, lab_rules)

        if result.outcome == Outcome.MATCH:
            matched += 1
            session.add(
                ValidatedField(
                    workflow_id=wf.id,
                    run_no=wf.run_no,
                    field_key=spec.key,
                    rules=[r.model_dump(mode="json") for r in verified],
                    status=FieldStatus.MATCHED,
                    source=ValueSource.BOTH,
                    evidence={
                        "protocol": [r.evidence for r in p_rows if r.verified],
                        "lab_feed": [r.evidence for r in l_rows],
                    },
                )
            )
            continue

        ticket = Ticket(
            workflow_id=wf.id,
            run_no=wf.run_no,
            field_key=spec.key,
            reason=TicketReason(result.outcome.value),
            protocol_rules=[_entry(r) for r in p_rows],  # unverified ones too, flagged
            lab_rules=[_entry(r) for r in l_rows],
            differences=[d.to_dict() for d in result.differences],
            previous_ticket_id=previous.get(spec.key),
        )
        session.add(ticket)
        opened.append(ticket)
    session.flush()

    unknown = sorted(set(lab) - {s.key for s in specs})
    for t in opened:
        emit(
            session,
            EventType.TICKET_OPENED,
            workflow=wf,
            payload=TicketOpened(ticket_id=t.id, field_key=t.field_key, reason=t.reason),
        )
    emit(
        session,
        EventType.CONSISTENCY_COMPLETED,
        workflow=wf,
        payload=ConsistencyCompleted(
            run_no=wf.run_no,
            matched=matched,
            tickets_opened=len(opened),
            unknown_lab_field_keys=unknown,
        ),
    )

    if opened:
        n = len(opened)
        transition(
            session,
            wf,
            stage=Stage.CONSISTENCY_CHECK,
            status=WorkflowStatus.NEEDS_REVIEW,
            detail=f"{matched} of {len(specs)} fields agree; {n} need review "
            f"(mismatched or missing rules).",
        )
    else:
        complete_phase1(
            session,
            wf,
            detail=f"All {len(specs)} fields agree between the protocol and the lab feed. "
            "Validated dataset ready for CRF generation.",
        )


# Job type -> (handler, payload model). Phase 2 and 3 register their handlers here.
HANDLERS: dict[JobType, tuple[Callable[[Session, Any], None], type[BaseModel]]] = {
    JobType.BUILD_FIELD_SPEC: (handle_build_field_spec, WorkflowJob),
    JobType.EXTRACT: (handle_extract, WorkflowJob),
    JobType.CHECK_CONSISTENCY: (handle_check_consistency, WorkflowJob),
}
