"""Request and response bodies for the HTTP API (what the frontend sends and receives)."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from concord.contracts import (
    ArtifactKind,
    FieldOrigin,
    FieldSpec,
    FieldStatus,
    FileKind,
    ResolutionAction,
    Rule,
    Stage,
    TemplateSource,
    TicketReason,
    TicketStatus,
    ValueSource,
    WorkflowStatus,
)


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserOut(ORM):
    id: int
    email: str
    name: str


class WorkflowCreate(BaseModel):
    protocol_number: str = Field(min_length=1, max_length=64, examples=["GAS-019"])
    title: str = Field(min_length=1, max_length=500)
    sponsor: str | None = None
    phase: str | None = Field(default=None, examples=["Phase II"])


class FileOut(ORM):
    id: int
    kind: FileKind
    filename: str
    content_type: str | None
    size_bytes: int
    sha256: str
    uploaded_by: int
    uploaded_at: datetime


class WorkflowOut(ORM):
    id: int
    protocol_number: str
    title: str
    sponsor: str | None
    phase: str | None
    stage: Stage
    status: WorkflowStatus
    run_no: int
    owner: UserOut
    files: list[FileOut]
    missing_files: list[FileKind]
    open_tickets: int
    can_rerun: bool = Field(description="Phase 1 can be run again now (e.g. after a re-upload).")
    spec_confirmed_at: datetime | None
    spec_reused_from: int | None
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------- field spec


class FieldSpecOut(ORM):
    key: str
    label: str
    description: str
    found_in: FieldOrigin
    protocol_location: str
    source_template: TemplateSource | None
    template_location: str
    parameter: str
    loinc_code: str | None
    search_terms: list[str]
    timepoint: str
    origin: str = Field(description="llm, edited or reused")


class FieldSpecView(BaseModel):
    """The field spec plus whether it is confirmed."""

    fields: list[FieldSpecOut]
    confirmed_at: datetime | None
    confirmed_by: int | None
    reused_from_workflow_id: int | None
    fingerprint: str | None


class FieldSpecUpdate(BaseModel):
    """Replace the whole draft field spec (add, edit, remove fields)."""

    fields: list[FieldSpec]


# ---------------------------------------------------------------- extraction and tickets


class ExtractedRuleOut(ORM):
    id: int
    run_no: int
    field_key: str
    source: ValueSource
    rule: Rule
    evidence: dict[str, Any]
    verified: bool
    note: str


class RuleEntry(BaseModel):
    """One rule on a ticket, with where it came from."""

    rule: Rule
    evidence: dict[str, Any]
    verified: bool = True
    note: str = ""


class Difference(BaseModel):
    pair: int | None
    part: str
    protocol: str | None
    lab: str | None


class TicketOut(ORM):
    id: int
    workflow_id: int
    run_no: int
    field_key: str
    reason: TicketReason
    protocol_rules: list[RuleEntry]
    lab_rules: list[RuleEntry]
    differences: list[Difference]
    previous_ticket_id: int | None
    status: TicketStatus
    action: ResolutionAction | None
    resolved_rules: list[Rule] | None
    resolution_reason: str | None
    resolved_by: int | None
    resolved_at: datetime | None
    opened_at: datetime

    @computed_field
    @property
    def code(self) -> str:
        """Short reference shown in the UI, e.g. TCK-0042."""
        return f"TCK-{self.id:04d}"


class ResolveTicket(BaseModel):
    action: ResolutionAction
    reason: str = Field(min_length=3, description="Why; recorded in the audit trail.")
    rules: list[Rule] | None = Field(
        default=None, description="Required when action is 'correct': the field's rules."
    )

    @model_validator(mode="after")
    def _rules_for_correct(self) -> "ResolveTicket":
        """`correct` needs at least one rule."""
        if self.action == ResolutionAction.CORRECT and not self.rules:
            raise ValueError("rules are required when action is 'correct'")
        return self


class FieldOut(ORM):
    """A validated field (Phase 1 output)."""

    field_key: str
    run_no: int
    rules: list[Rule] | None
    status: FieldStatus
    source: ValueSource
    evidence: dict[str, Any]
    ticket_id: int | None
    updated_at: datetime


class ArtifactOut(ORM):
    id: int
    run_no: int
    kind: ArtifactKind
    filename: str
    size_bytes: int
    sha256: str
    created_at: datetime


# ---------------------------------------------------------------- activity and notifications


class EventOut(ORM):
    id: int
    workflow_id: int | None
    type: str
    actor_id: int | None
    payload: dict[str, Any]
    created_at: datetime


class NotificationOut(ORM):
    id: int
    workflow_id: int | None
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class MarkRead(BaseModel):
    ids: list[int] | None = Field(default=None, description="Omit to mark all as read.")
