"""Uploading and downloading source files: protocol and lab feed; CRF/SAP templates optional."""

from pathlib import Path

from fastapi import APIRouter, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select

from concord.api.deps import DB, CurrentUser, load_workflow
from concord.contracts import EventType, FileKind, FileUploaded, TemplateSource
from concord.errors import Conflict, Invalid, NotFound
from concord.events import emit
from concord.models import SourceFile, utcnow
from concord.pipeline.lab_feed import read_lab_feed
from concord.pipeline.stages import can_change_files
from concord.pipeline.templates import TemplateError, read_docx_template
from concord.schemas import FileOut
from concord.storage import get_storage

router = APIRouter(tags=["files"])

ALLOWED_EXTENSIONS: dict[FileKind, set[str]] = {
    FileKind.CRF_TEMPLATE: {".docx"},
    FileKind.SAP_TEMPLATE: {".docx"},
    FileKind.PROTOCOL: {".pdf"},
    FileKind.LAB_FEED: {".csv"},
}


def validate_upload(kind: FileKind, path: Path) -> None:
    """Check a stored upload can be read, so problems show up now and not in the worker.

    Args:
        kind: Which source file it is.
        path: Where it was saved.

    Raises:
        Invalid: With a message (and, for the lab feed, every bad line).
    """
    if kind in (FileKind.CRF_TEMPLATE, FileKind.SAP_TEMPLATE):
        try:
            read_docx_template(path, TemplateSource.CRF)
        except TemplateError as exc:
            raise Invalid(str(exc)) from exc
    elif kind == FileKind.LAB_FEED:
        feed = read_lab_feed(path)
        if feed.errors:
            raise Invalid(
                f"The lab feed has {len(feed.errors)} problem(s). "
                "See errors, or download /api/v1/lab-feed/template.csv.",
                feed.errors[:50],
            )
    elif kind == FileKind.PROTOCOL:
        with path.open("rb") as f:
            if not f.read(5).startswith(b"%PDF"):
                raise Invalid("The protocol is not a PDF file.")


@router.put("/workflows/{workflow_id}/files/{kind}", response_model=FileOut)
def upload_file(
    workflow_id: int, kind: FileKind, file: UploadFile, db: DB, user: CurrentUser
) -> SourceFile:
    """Upload (or replace) a source file (the CRF and SAP templates are optional).

    Allowed before Phase 1 starts, and afterwards whenever Phase 1 can be re-run
    (nothing running, Phase 2 not started). After replacing a file, call
    POST /workflows/{id}/rerun to check it.
    """
    wf = load_workflow(db, workflow_id)
    if not can_change_files(wf):
        raise Conflict("Files can't change while Phase 1 is running or after Phase 2 has started.")
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS[kind]:
        allowed = " or ".join(sorted(ALLOWED_EXTENSIONS[kind]))
        raise Invalid(f"The {kind.value} must be a {allowed} file.")

    storage = get_storage()
    key = storage.make_key(wf.id, kind, filename)
    size, sha256 = storage.save(key, file.file)
    if size == 0:
        storage.delete(key)
        raise Invalid("The file is empty.")
    try:
        validate_upload(kind, storage.path(key))
    except Invalid:
        storage.delete(key)
        raise

    row = db.scalar(
        select(SourceFile).where(SourceFile.workflow_id == wf.id, SourceFile.kind == kind)
    )
    old_key = row.storage_key if row else None
    if row is None:
        row = SourceFile(workflow_id=wf.id, kind=kind)
        db.add(row)
    row.filename = Path(filename).name
    row.content_type = file.content_type
    row.size_bytes = size
    row.sha256 = sha256
    row.storage_key = key
    row.uploaded_by = user.id
    row.uploaded_at = utcnow()
    db.flush()
    emit(
        db,
        EventType.FILE_UPLOADED,
        workflow=wf,
        actor_id=user.id,
        payload=FileUploaded(
            kind=kind,
            filename=row.filename,
            size_bytes=size,
            sha256=sha256,
            replaced=old_key is not None,
        ),
    )
    db.commit()
    if old_key:
        storage.delete(old_key)
    return row


@router.get("/workflows/{workflow_id}/files", response_model=list[FileOut])
def list_files(workflow_id: int, db: DB) -> list[SourceFile]:
    """The workflow's uploaded source files."""
    return list(load_workflow(db, workflow_id).files)


@router.get("/files/{file_id}/download")
def download_file(file_id: int, db: DB) -> FileResponse:
    """Download an uploaded source file. 404 if the id is unknown."""
    row = db.get(SourceFile, file_id)
    if row is None:
        raise NotFound(f"File {file_id} not found.")
    return FileResponse(
        get_storage().path(row.storage_key),
        filename=row.filename,
        media_type=row.content_type or "application/octet-stream",
    )
