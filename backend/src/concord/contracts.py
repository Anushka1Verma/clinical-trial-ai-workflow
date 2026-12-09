"""Shared vocabulary between the API, the worker and the frontend.

Everything that crosses a process boundary is defined here: workflow stages and
statuses, the shape of a lab rule and a field spec, job types and their payloads,
and event types and their payloads. Change these deliberately; the frontend and
stored rows depend on the values.
"""

import re
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------- workflow state


class Stage(StrEnum):
    FILES = "files"  # collecting the source files (protocol + lab feed; templates optional)
    FIELD_SPEC = "field_spec"  # building / confirming the field list from the protocol
    EXTRACTION = "extraction"  # protocol PDF -> JSON -> rules; lab feed CSV -> rules
    CONSISTENCY_CHECK = "consistency_check"  # compare rules, tickets, review
    CRF_GENERATION = "crf_generation"  # Phase 2 (not built yet)
    SAP_COMPUTATION = "sap_computation"  # Phase 3 (not built yet)
    COMPLETE = "complete"


STAGE_LABELS: dict[Stage, str] = {
    Stage.FILES: "Files",
    Stage.FIELD_SPEC: "Field spec",
    Stage.EXTRACTION: "Extraction",
    Stage.CONSISTENCY_CHECK: "Consistency check",
    Stage.CRF_GENERATION: "CRF generation",
    Stage.SAP_COMPUTATION: "SAP computation",
    Stage.COMPLETE: "Complete",
}


class WorkflowStatus(StrEnum):
    DRAFT = "draft"  # collecting files
    RUNNING = "running"  # a job is working on the current stage
    NEEDS_REVIEW = "needs_review"  # waiting on a person (confirm field spec, open tickets)
    WAITING = "waiting"  # stage reached, its worker is not built yet / not started
    FAILED = "failed"  # a job gave up after its retries
    COMPLETE = "complete"


class FileKind(StrEnum):
    CRF_TEMPLATE = "crf_template"  # optional
    SAP_TEMPLATE = "sap_template"  # optional
    PROTOCOL = "protocol"
    LAB_FEED = "lab_feed"


# Phase 1 needs these two. The protocol defines the fields; the CRF and SAP templates are
# an optional add-on that checks and extends the field list (see pipeline/field_spec.py).
REQUIRED_FILES: tuple[FileKind, ...] = (FileKind.PROTOCOL, FileKind.LAB_FEED)


class ArtifactKind(StrEnum):
    """Files the pipeline produces (as opposed to files people upload)."""

    PROTOCOL_JSON = "protocol_json"  # the protocol PDF converted to structured JSON
    PROTOCOL_PASSAGES = "protocol_passages"  # its passages, reused by later stages and runs
    VALIDATED_DATASET = "validated_dataset"  # Phase 1's output


# ---------------------------------------------------------------- lab rules
# One rule = one row of the lab feed CSV = one rule the LLM pulls out of the protocol.
# Both sources are turned into this same shape so they can be compared part by part.


class Comparator(StrEnum):
    GT = ">"
    GE = ">="
    LT = "<"
    LE = "<="
    EQ = "="
    BETWEEN = "between"  # threshold <= value <= threshold_high


class ThresholdBasis(StrEnum):
    ABSOLUTE = "absolute"  # threshold is an amount in `unit`, e.g. 100 x10^9/L
    X_ULN = "xULN"  # multiple of the upper limit of normal, e.g. 3 x ULN
    X_LLN = "xLLN"  # multiple of the lower limit of normal
    X_BASELINE = "xBaseline"  # multiple of the participant's baseline value


class RuleAction(StrEnum):
    """What the protocol says to do when the condition is met (the adaptation policy)."""

    EXCLUDE = "exclude"  # not eligible / not enrolled
    INTERRUPT_DOSING = "interrupt_dosing"
    REDUCE_DOSE = "reduce_dose"
    DISCONTINUE = "discontinue"
    REPEAT_TEST = "repeat_test"
    MONITOR = "monitor"


class Rule(BaseModel):
    """A lab rule: "if <parameter> <comparator> <threshold> at <timepoint>, then <action>"."""

    parameter: str = Field(min_length=1, description="Lab test name, e.g. ALT.")
    loinc_code: str | None = Field(default=None, description="LOINC code, e.g. 1742-6.")
    comparator: Comparator
    threshold: float
    threshold_high: float | None = Field(default=None, description="Upper end for 'between'.")
    threshold_basis: ThresholdBasis
    unit: str | None = Field(default=None, description="Unit of an absolute threshold.")
    timepoint: str = Field(default="any", description="e.g. screening, cycle1_day1, any.")
    action: RuleAction
    action_detail: str = Field(default="", description="Free-text detail of the action.")

    @field_validator("parameter", "action_detail", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        """Trim surrounding whitespace from text parts."""
        return v.strip() if isinstance(v, str) else v

    @field_validator("timepoint", mode="before")
    @classmethod
    def _timepoint_default(cls, v: object) -> object:
        """An empty timepoint (common in CSV cells) means 'any'."""
        if v is None or (isinstance(v, str) and not v.strip()):
            return "any"
        return v.strip() if isinstance(v, str) else v

    @field_validator("unit", "loinc_code", mode="before")
    @classmethod
    def _blank_to_none(cls, v: object) -> object:
        """Treat empty strings (common in CSV cells) as 'not given'."""
        if isinstance(v, str) and not v.strip():
            return None
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _check_range(self) -> "Rule":
        """'between' needs threshold_high (above threshold); other comparators must not have it."""
        if self.comparator == Comparator.BETWEEN:
            if self.threshold_high is None:
                raise ValueError("threshold_high is required when comparator is 'between'")
            if self.threshold_high < self.threshold:
                raise ValueError("threshold_high must not be below threshold")
        elif self.threshold_high is not None:
            raise ValueError("threshold_high is only used when comparator is 'between'")
        return self


# ---------------------------------------------------------------- field spec

_KEY = re.compile(r"^[a-z][a-z0-9_]{1,127}$")


class TemplateSource(StrEnum):
    """Which template asks for a field."""

    CRF = "crf"
    SAP = "sap"
    BOTH = "both"


class FieldOrigin(StrEnum):
    """Where a field of the spec was found."""

    PROTOCOL = "protocol"  # the protocol states the rule (the normal case)
    TEMPLATE = "template"  # only a CRF/SAP template asks for it (protective add-on)
    BOTH = "both"  # found in the protocol and asked for by a template


class FieldSpec(BaseModel):
    """One field the CRF and SAP will carry: a lab rule, defined by the protocol.

    The protocol defines the fields. The optional CRF/SAP templates add fields the
    protocol does not state and mark which protocol fields they ask for.
    The `key` is the join key everywhere: the lab feed CSV's `field_key` column,
    extracted rules, tickets and the validated dataset.
    """

    key: str = Field(description="snake_case id, e.g. alt_hepatotoxicity_stop.")
    label: str = Field(min_length=1, max_length=255)
    description: str = ""
    found_in: FieldOrigin = Field(
        default=FieldOrigin.PROTOCOL, description="protocol, template or both."
    )
    protocol_location: str = Field(
        default="", description='Where the protocol states it, e.g. "p. 31, 4.1 Inclusion".'
    )
    source_template: TemplateSource | None = Field(
        default=None, description="Which template asks for it; None when none does."
    )
    template_location: str = Field(default="", description="Where in the template(s) it is.")
    parameter: str = Field(default="", description="Lab test name, e.g. ALT.")
    loinc_code: str | None = None
    search_terms: list[str] = Field(default_factory=list, description="Words to find it with.")
    timepoint: str = Field(
        default="",
        description='When the rule applies: "screening" for eligibility limits, "any" for '
        'rules during treatment, "" when not stated (rules of any timepoint fit).',
    )

    @field_validator("key")
    @classmethod
    def _key_format(cls, v: str) -> str:
        """Keys must be lowercase snake_case so they match CSV cells exactly."""
        if not _KEY.match(v):
            raise ValueError(
                "key must be lowercase snake_case, 2-128 chars, starting with a letter"
            )
        return v


# ---------------------------------------------------------------- comparison and tickets


class TicketStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    BYPASSED = "bypassed"
    SUPERSEDED = "superseded"  # replaced by a newer run (e.g. after a protocol re-upload)


class TicketReason(StrEnum):
    RULE_MISMATCH = "rule_mismatch"  # both sources have the field, some part differs
    MISSING_IN_PROTOCOL = "missing_in_protocol"
    MISSING_IN_LAB_FEED = "missing_in_lab_feed"
    MISSING_IN_BOTH = "missing_in_both"


class ResolutionAction(StrEnum):
    USE_PROTOCOL = "use_protocol"
    USE_LAB_FEED = "use_lab_feed"
    CORRECT = "correct"  # reviewer enters the rules
    BYPASS = "bypass"  # the CRF leaves this field blank


class FieldStatus(StrEnum):
    MATCHED = "matched"  # protocol and lab feed agree
    CORRECTED = "corrected"  # a reviewer chose or entered the rules
    BYPASSED = "bypassed"  # a reviewer bypassed it; the CRF leaves it blank


class ValueSource(StrEnum):
    PROTOCOL = "protocol"
    LAB_FEED = "lab_feed"
    BOTH = "both"  # matched: both sources say the same
    REVIEWER = "reviewer"  # entered by a person


# ---------------------------------------------------------------- jobs (API -> worker)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobType(StrEnum):
    BUILD_FIELD_SPEC = "phase1.build_field_spec"
    EXTRACT = "phase1.extract"
    CHECK_CONSISTENCY = "phase1.check_consistency"
    # Phase 2 and 3 add theirs here, e.g. "phase2.generate_crf".


class WorkflowJob(BaseModel):
    """Payload for jobs that act on one workflow."""

    workflow_id: int


# ---------------------------------------------------------------- events (audit, notifications)


class EventType(StrEnum):
    WORKFLOW_CREATED = "workflow.created"
    FILE_UPLOADED = "file.uploaded"
    STAGE_CHANGED = "workflow.stage_changed"
    RUN_STARTED = "run.started"
    FIELD_SPEC_DRAFTED = "field_spec.drafted"
    FIELD_SPEC_EDITED = "field_spec.edited"
    FIELD_SPEC_CONFIRMED = "field_spec.confirmed"
    EXTRACTION_COMPLETED = "extraction.completed"
    CONSISTENCY_COMPLETED = "consistency.completed"
    TICKET_OPENED = "ticket.opened"
    TICKET_RESOLVED = "ticket.resolved"
    TICKETS_SUPERSEDED = "tickets.superseded"
    PHASE1_COMPLETED = "phase1.completed"
    JOB_FAILED = "job.failed"


class WorkflowCreated(BaseModel):
    protocol_number: str
    title: str


class FileUploaded(BaseModel):
    kind: FileKind
    filename: str
    size_bytes: int
    sha256: str
    replaced: bool


class StageChanged(BaseModel):
    from_stage: Stage
    to_stage: Stage
    from_status: WorkflowStatus
    to_status: WorkflowStatus
    detail: str | None = None


class RunStarted(BaseModel):
    run_no: int
    rerun: bool


class FieldSpecDrafted(BaseModel):
    fields: int
    from_protocol: int  # fields the protocol defines
    from_templates: int  # fields only a template asks for
    carried_over: int = 0  # fields kept from the previous run's confirmed spec
    fingerprint: str


class FieldSpecEdited(BaseModel):
    fields: int


class FieldSpecConfirmed(BaseModel):
    fields: int
    fingerprint: str
    reused_from_workflow_id: int | None = None  # set when copied from another workflow


class ExtractionCompleted(BaseModel):
    run_no: int
    fields_requested: int
    protocol_passages: int
    protocol_rules: int
    protocol_rules_unverified: int
    lab_rules: int


class ConsistencyCompleted(BaseModel):
    run_no: int
    matched: int
    tickets_opened: int
    unknown_lab_field_keys: list[str] = Field(default_factory=list)


class TicketOpened(BaseModel):
    ticket_id: int
    field_key: str
    reason: TicketReason


class TicketResolved(BaseModel):
    ticket_id: int
    field_key: str
    action: ResolutionAction
    rules: list[Rule] | None
    reason: str


class TicketsSuperseded(BaseModel):
    run_no: int
    ticket_ids: list[int]


class Phase1Completed(BaseModel):
    run_no: int
    matched: int
    corrected: int
    bypassed: int
    dataset_sha256: str


class JobFailed(BaseModel):
    job_id: int
    job_type: str
    attempts: int
    error: str
