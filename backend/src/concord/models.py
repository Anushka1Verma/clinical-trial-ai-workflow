"""Database tables.

Rules, evidence and differences are stored as JSON columns: they are always read
and written whole, and their shape is defined by the Pydantic models in contracts.py.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from concord.contracts import (
    ArtifactKind,
    FieldOrigin,
    FieldStatus,
    FileKind,
    JobStatus,
    ResolutionAction,
    Stage,
    TemplateSource,
    TicketReason,
    TicketStatus,
    ValueSource,
    WorkflowStatus,
)
from concord.db import Base


def utcnow() -> datetime:
    """The current time in UTC (all timestamps are stored timezone-aware)."""
    return datetime.now(UTC)


def enum_col(enum_cls: type[StrEnum]) -> Enum:
    """A column type that stores an enum as its plain string value.

    Args:
        enum_cls: The StrEnum whose values the column holds.

    Returns:
        A SQLAlchemy Enum type (not a native DB enum, so it is portable across SQLite
        and Postgres and readable in the raw table).
    """
    return Enum(
        enum_cls,
        native_enum=False,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


def ts(**kwargs: Any) -> Any:
    """A timezone-aware timestamp column."""
    return mapped_column(DateTime(timezone=True), **kwargs)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = ts(default=utcnow)


class Workflow(Base):
    """One trial workflow (a tab in the frontend)."""

    __tablename__ = "workflows"

    id: Mapped[int] = mapped_column(primary_key=True)
    protocol_number: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(500))
    sponsor: Mapped[str | None] = mapped_column(String(255))
    phase: Mapped[str | None] = mapped_column(String(32))
    stage: Mapped[Stage] = mapped_column(enum_col(Stage), default=Stage.FILES)
    status: Mapped[WorkflowStatus] = mapped_column(
        enum_col(WorkflowStatus), default=WorkflowStatus.DRAFT, index=True
    )
    # Each start / re-run of Phase 1 gets a new number; extracted rules and tickets
    # carry the run they belong to, so earlier runs stay in the history.
    run_no: Mapped[int] = mapped_column(Integer, default=0)
    # Field spec state. The fingerprint identifies the protocol (+ templates, if any) it was
    # built from; the same fingerprint means the confirmed spec can be reused.
    spec_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    spec_confirmed_at: Mapped[datetime | None] = ts()
    spec_confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    spec_reused_from: Mapped[int | None] = mapped_column(Integer)  # workflow id it was copied from
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = ts(default=utcnow)
    updated_at: Mapped[datetime] = ts(default=utcnow, onupdate=utcnow)

    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    files: Mapped[list["SourceFile"]] = relationship(
        back_populates="workflow", cascade="all, delete-orphan", order_by="SourceFile.kind"
    )
    tickets: Mapped[list["Ticket"]] = relationship(
        back_populates="workflow", cascade="all, delete-orphan", order_by="Ticket.id"
    )
    fields: Mapped[list["FieldDefinition"]] = relationship(
        cascade="all, delete-orphan", order_by="FieldDefinition.position"
    )

    def file(self, kind: FileKind) -> "SourceFile | None":
        """The uploaded file of a kind, or None if it has not been uploaded."""
        return next((f for f in self.files if f.kind == kind), None)


class SourceFile(Base):
    """One uploaded input: protocol, lab feed, or an optional CRF/SAP template.

    Re-uploading a kind replaces the row.
    """

    __tablename__ = "source_files"
    __table_args__ = (UniqueConstraint("workflow_id", "kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[FileKind] = mapped_column(enum_col(FileKind))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(127))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(500))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = ts(default=utcnow)

    workflow: Mapped[Workflow] = relationship(back_populates="files")


class FieldDefinition(Base):
    """One field of the workflow's field spec (see contracts.FieldSpec)."""

    __tablename__ = "field_definitions"
    __table_args__ = (UniqueConstraint("workflow_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)  # order shown to reviewers
    key: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    found_in: Mapped[FieldOrigin] = mapped_column(
        enum_col(FieldOrigin), default=FieldOrigin.PROTOCOL, server_default="protocol"
    )
    protocol_location: Mapped[str] = mapped_column(Text, default="", server_default="")
    source_template: Mapped[TemplateSource | None] = mapped_column(enum_col(TemplateSource))
    template_location: Mapped[str] = mapped_column(Text, default="")
    parameter: Mapped[str] = mapped_column(String(128), default="")
    loinc_code: Mapped[str | None] = mapped_column(String(32))
    search_terms: Mapped[list[str]] = mapped_column(JSON, default=list)
    timepoint: Mapped[str] = mapped_column(String(64), default="", server_default="")
    origin: Mapped[str] = mapped_column(String(16), default="llm")  # llm | edited | reused


class ExtractedRule(Base):
    """A rule read from the protocol (by the LLM) or the lab feed (one CSV row)."""

    __tablename__ = "extracted_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    run_no: Mapped[int] = mapped_column(Integer, index=True)
    field_key: Mapped[str] = mapped_column(String(128))
    source: Mapped[ValueSource] = mapped_column(enum_col(ValueSource))
    rule: Mapped[dict[str, Any]] = mapped_column(JSON)  # contracts.Rule
    # Protocol: {"page", "pages", "section", "quote", "passage_id"}; lab feed: {"row"}
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # False when the LLM's quote could not be found in the protocol text. Unverified
    # rules are shown to reviewers but never used for matching.
    verified: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")  # why it is unverified
    created_at: Mapped[datetime] = ts(default=utcnow)


class Ticket(Base):
    """A field that needs a person: the sources disagree, or the field is missing."""

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    run_no: Mapped[int] = mapped_column(Integer, index=True)
    field_key: Mapped[str] = mapped_column(String(128))
    reason: Mapped[TicketReason] = mapped_column(enum_col(TicketReason))
    # Each item: {"rule": Rule, "evidence": {...}, "verified": bool, "note": str}
    protocol_rules: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    lab_rules: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Each item: {"pair": n | None, "part": "threshold", "protocol": "...", "lab": "..."}
    differences: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    previous_ticket_id: Mapped[int | None] = mapped_column(Integer)  # same field, earlier run
    status: Mapped[TicketStatus] = mapped_column(
        enum_col(TicketStatus), default=TicketStatus.OPEN, index=True
    )
    action: Mapped[ResolutionAction | None] = mapped_column(enum_col(ResolutionAction))
    resolved_rules: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    resolution_reason: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = ts()
    opened_at: Mapped[datetime] = ts(default=utcnow)

    workflow: Mapped[Workflow] = relationship(back_populates="tickets")


class ValidatedField(Base):
    """Phase 1's output: the rules each field carries into the CRF and SAP."""

    __tablename__ = "validated_fields"
    __table_args__ = (UniqueConstraint("workflow_id", "field_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    run_no: Mapped[int] = mapped_column(Integer)
    field_key: Mapped[str] = mapped_column(String(128))
    rules: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)  # None when bypassed
    status: Mapped[FieldStatus] = mapped_column(enum_col(FieldStatus))
    source: Mapped[ValueSource] = mapped_column(enum_col(ValueSource))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"))
    updated_at: Mapped[datetime] = ts(default=utcnow, onupdate=utcnow)


class Artifact(Base):
    """A file the pipeline produced: the protocol as JSON, the validated dataset, later CRF/SAP."""

    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    run_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[ArtifactKind] = mapped_column(enum_col(ArtifactKind))
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = ts(default=utcnow)


class Job(Base):
    """A unit of background work. The API inserts rows; the worker claims and runs them."""

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[JobStatus] = mapped_column(
        enum_col(JobStatus), default=JobStatus.QUEUED, index=True
    )
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    run_after: Mapped[datetime] = ts(default=utcnow, index=True)
    locked_at: Mapped[datetime | None] = ts()
    finished_at: Mapped[datetime | None] = ts()
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = ts(default=utcnow)


class Event(Base):
    """Append-only record of everything that happened. Doubles as the audit trail."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    workflow_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))  # None = system
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = ts(default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"))
    workflow_id: Mapped[int | None] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    read_at: Mapped[datetime | None] = ts()
    created_at: Mapped[datetime] = ts(default=utcnow)
