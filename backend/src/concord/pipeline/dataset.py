"""The validated dataset: Phase 1's output and Phase 2's input.

When every field is either matched or resolved by a reviewer, the dataset is
written once as a JSON file (an Artifact, with its SHA-256 in the audit trail)
and the workflow moves on to CRF generation.
"""

import io
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from concord.contracts import (
    ArtifactKind,
    EventType,
    FieldStatus,
    Phase1Completed,
    Stage,
    TicketStatus,
    WorkflowStatus,
)
from concord.events import emit
from concord.models import Artifact, Ticket, User, ValidatedField, Workflow, utcnow
from concord.pipeline.stages import transition
from concord.storage import get_storage


def build_dataset(session: Session, wf: Workflow) -> dict[str, Any]:
    """Assemble the validated dataset for the workflow's current run.

    Args:
        session: Open session.
        wf: The workflow.

    Returns:
        JSON-ready dict: workflow info, source file hashes, one entry per field of the
        spec (status, source, rules or null when bypassed, evidence, ticket and the
        reviewer's decision), and a summary. Fields without a validated value yet
        appear with status "pending".
    """
    validated = {
        v.field_key: v
        for v in session.scalars(select(ValidatedField).where(ValidatedField.workflow_id == wf.id))
    }
    tickets = {t.id: t for t in wf.tickets}
    users = {u.id: u.name for u in session.scalars(select(User))}

    fields: list[dict[str, Any]] = []
    for spec in wf.fields:
        v = validated.get(spec.key)
        entry: dict[str, Any] = {
            "key": spec.key,
            "label": spec.label,
            "parameter": spec.parameter,
            "loinc_code": spec.loinc_code,
            "status": v.status.value if v else "pending",
            "source": v.source.value if v else None,
            "rules": v.rules if v else None,  # None = bypassed (the CRF leaves it blank)
            "evidence": v.evidence if v else {},
            "ticket": None,
            "resolution": None,
        }
        t = tickets.get(v.ticket_id) if v and v.ticket_id else None
        if t is not None:
            entry["ticket"] = f"TCK-{t.id:04d}"
            entry["resolution"] = {
                "action": t.action.value if t.action else None,
                "reason": t.resolution_reason,
                "by": users.get(t.resolved_by or -1),
                "at": t.resolved_at.isoformat() if t.resolved_at else None,
            }
        fields.append(entry)

    counts = {s.value: sum(f["status"] == s.value for f in fields) for s in FieldStatus}
    return {
        "workflow_id": wf.id,
        "protocol_number": wf.protocol_number,
        "title": wf.title,
        "run": wf.run_no,
        "generated_at": utcnow().isoformat(),
        "field_spec_fingerprint": wf.spec_fingerprint,
        "source_files": {
            f.kind.value: {"filename": f.filename, "sha256": f.sha256} for f in wf.files
        },
        "summary": counts | {"total": len(fields)},
        "fields": fields,
    }


def latest_dataset(session: Session, wf: Workflow) -> Artifact | None:
    """The most recently written validated dataset of the workflow, if any."""
    return session.scalar(
        select(Artifact)
        .where(Artifact.workflow_id == wf.id, Artifact.kind == ArtifactKind.VALIDATED_DATASET)
        .order_by(Artifact.id.desc())
        .limit(1)
    )


def save_artifact(
    session: Session, wf: Workflow, kind: ArtifactKind, filename: str, data: bytes
) -> Artifact:
    """Store bytes the pipeline produced and record them as an Artifact.

    Args:
        session: Open session (caller commits).
        wf: The workflow.
        kind: What it is.
        filename: Name used for downloads.
        data: The file content.

    Returns:
        The new Artifact row (with size and SHA-256).
    """
    storage = get_storage()
    key = storage.make_key(wf.id, kind, filename)
    size, sha256 = storage.save(key, io.BytesIO(data))
    artifact = Artifact(
        workflow_id=wf.id,
        run_no=wf.run_no,
        kind=kind,
        filename=filename,
        storage_key=key,
        size_bytes=size,
        sha256=sha256,
    )
    session.add(artifact)
    session.flush()
    return artifact


def complete_phase1(
    session: Session, wf: Workflow, *, detail: str, actor_id: int | None = None
) -> Artifact:
    """Write the validated dataset and move the workflow to CRF generation.

    Args:
        session: Open session (caller commits).
        wf: The workflow, at CONSISTENCY_CHECK with every field validated.
        detail: Sentence for the activity log / notification.
        actor_id: Who finished it (the last reviewer), or None for the system.

    Returns:
        The dataset Artifact.

    Raises:
        RuntimeError: Some field has no validated value (a bug: callers check first).
    """
    data = build_dataset(session, wf)
    pending = [f["key"] for f in data["fields"] if f["status"] == "pending"]
    if pending:
        raise RuntimeError(f"Fields not validated yet: {', '.join(pending)}")
    body = json.dumps(data, indent=2, ensure_ascii=False).encode()
    artifact = save_artifact(
        session,
        wf,
        ArtifactKind.VALIDATED_DATASET,
        f"{wf.protocol_number}_validated_dataset_run{wf.run_no}.json",
        body,
    )
    s = data["summary"]
    emit(
        session,
        EventType.PHASE1_COMPLETED,
        workflow=wf,
        actor_id=actor_id,
        payload=Phase1Completed(
            run_no=wf.run_no,
            matched=s["matched"],
            corrected=s["corrected"],
            bypassed=s["bypassed"],
            dataset_sha256=artifact.sha256,
        ),
    )
    transition(
        session,
        wf,
        stage=Stage.CRF_GENERATION,
        status=WorkflowStatus.WAITING,
        detail=detail,
        actor_id=actor_id,
    )
    return artifact


def open_ticket_count(session: Session, wf: Workflow) -> int:
    """Number of open tickets in the workflow's current run."""
    return (
        session.scalar(
            select(func.count())
            .select_from(Ticket)
            .where(
                Ticket.workflow_id == wf.id,
                Ticket.run_no == wf.run_no,
                Ticket.status == TicketStatus.OPEN,
            )
        )
        or 0
    )
