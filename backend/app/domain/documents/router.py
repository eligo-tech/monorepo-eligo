"""Documents API — uploads (CV, Transkript, Zeugnisse) & extraction."""

from __future__ import annotations

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import paid_ai_quota
from app.core.auth import get_current_tenant
from app.core.database import get_db
from app.domain.common.enums import DocumentKind, WorkPermitStatus
from app.domain.documents import service
from app.domain.documents.gate import PreconditionFailed
from app.domain.documents.schemas import CVExtractionResult, DocumentRead

router = APIRouter(prefix="/documents", tags=["documents"])

_MAX_BYTES = 10 * 1024 * 1024  # 10 MB


@router.post("/extract-cv", response_model=CVExtractionResult, dependencies=[Depends(paid_ai_quota)])
async def extract_cv(
    file: UploadFile = File(...),
    persist: bool = Query(
        default=False,
        description="If true, create a candidate from the accepted fields and record receipts.",
    ),
    override_suppression: bool = Query(
        default=False,
        description="The person was erased here on request and has come back of their own accord.",
    ),
    work_permit: WorkPermitStatus | None = Query(
        default=None,
        description="Arbeitserlaubnis as chosen in the upload dialog (persist only). "
        "Never read from the CV; omitted, the candidate keeps 'unknown'.",
    ),
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> CVExtractionResult:
    """Parse an uploaded PDF CV into structured fields with per-field confidence.

    Low-confidence fields are flagged for human review (never silently trusted).
    Set ``persist=true`` to create a candidate from the accepted fields.
    """
    if file.content_type not in ("application/pdf", "application/octet-stream", None):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "only PDF uploads are supported"
        )
    content = await file.read()
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "empty file")
    if len(content) > _MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "file too large (max 10 MB)")

    try:
        return await service.extract_cv(
            db,
            filename=file.filename or "cv.pdf",
            content=content,
            tenant_id=tenant_id,
            persist=persist,
            override_suppression=override_suppression,
            work_permit=work_permit,
        )
    except PreconditionFailed as exc:
        # A blocking pre/postcondition did not hold — reject rather than write.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


#: What may be attached. A Zeugnis is usually a scan, a transcript is often a
#: text export — both belong on the record even when nothing can parse them.
_ALLOWED_TYPES = {
    "application/pdf",
    "application/octet-stream",
    "text/plain",
    "image/png",
    "image/jpeg",
}
#: What the transcript reader can actually turn into text.
_READABLE_TYPES = {"application/pdf", "application/octet-stream", "text/plain"}


async def _read_upload(file: UploadFile, allowed: set[str]) -> bytes:
    if file.content_type not in allowed:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"unsupported type {file.content_type!r}",
        )
    content = await file.read()
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "empty file")
    if len(content) > _MAX_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "file too large (max 10 MB)"
        )
    return content


@router.post(
    "/upload", response_model=DocumentRead, status_code=status.HTTP_201_CREATED
)
async def upload_document(
    file: UploadFile = File(...),
    candidate_id: uuid.UUID = Form(...),
    kind: DocumentKind = Form(DocumentKind.SONSTIGES),
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> DocumentRead:
    """Attach a file to a candidate — Zeugnis, Zertifikat, CV, anything.

    Storing is not parsing: a scanned Zeugnis has no machine-readable content
    and still belongs on the record, because the client asks for it before the
    interview.
    """
    content = await _read_upload(file, _ALLOWED_TYPES)
    doc = await service.store_document(
        db,
        tenant_id=tenant_id,
        candidate_id=candidate_id,
        filename=file.filename or "dokument",
        content=content,
        content_type=file.content_type or "application/octet-stream",
        kind=kind.value,
    )
    return DocumentRead.model_validate(doc)


@router.get("/candidate/{candidate_id}", response_model=list[DocumentRead])
async def list_candidate_documents(
    candidate_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentRead]:
    """Every file on a candidate, newest first (metadata only)."""
    return [
        DocumentRead.model_validate(d)
        for d in await service.list_documents(
            db, tenant_id=tenant_id, candidate_id=candidate_id
        )
    ]


@router.get("/{document_id}/content")
async def download_document(
    document_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Stream one stored file."""
    doc = await service.get_document(db, tenant_id=tenant_id, document_id=document_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    return Response(
        content=doc.content,
        media_type=doc.content_type,
        headers={"Content-Disposition": f'inline; filename="{doc.filename}"'},
    )


@router.post(
    "/{document_id}/read",
    response_model=CVExtractionResult,
    dependencies=[Depends(paid_ai_quota)],
)
async def read_document(
    document_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> CVExtractionResult:
    """Read an attached Zeugnis or Zertifikat for what it attests.

    Returns PROPOSALS, each with the sentence it was read from. Nothing is
    written to the candidate — the recruiter confirms, and that PATCH is the
    human edit the record then holds.
    """
    try:
        return await service.read_reference(
            db, tenant_id=tenant_id, document_id=document_id
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found") from exc
    except PreconditionFailed as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


#: A pasted transcript: two hours of conversation with speaker labels and
#: timestamps stay well below this; past it is a paste gone wrong. ≤ 800 KB
#: as UTF-8 — under Starlette's 1 MB cap on a non-file form field and the
#: 10 MB body limit, so this check is the one that answers.
MAX_TRANSCRIPT_CHARS = 200_000


def _pasted_transcript_name() -> str:
    """"Transkript 03.12.2026.txt" — the Berlin day, ASCII-safe for the
    download's Content-Disposition header."""
    today = dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    return f"Transkript {today:%d.%m.%Y}.txt"


@router.post("/extract-transcript", response_model=CVExtractionResult, dependencies=[Depends(paid_ai_quota)])
async def extract_transcript(
    candidate_id: uuid.UUID = Form(...),
    file: UploadFile | None = File(None),
    text: str | None = Form(None),
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> CVExtractionResult:
    """Read a Gesprächstranskript for the qualification fields.

    The transcript arrives as a file (PDF/TXT) or, usually, as pasted `text`
    (ELI-86) — exactly one of the two. Pasted text becomes a UTF-8 .txt here,
    so both go down the one path: stored as a `transkript` document, read,
    gated.

    Returns PROPOSALS with their confidence and stores the transcript as
    evidence. Nothing is written to the candidate: the recruiter confirms the
    values, and that PATCH is what the record then records as a human edit.
    """
    if (file is None) == (text is None):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "send either a file or the transcript text"
        )
    if file is None:
        pasted = (text or "").strip()
        if not pasted:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "empty transcript")
        if len(pasted) > MAX_TRANSCRIPT_CHARS:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"transcript too long (max {MAX_TRANSCRIPT_CHARS} characters)",
            )
        filename = _pasted_transcript_name()
        content = pasted.encode("utf-8")
        content_type = "text/plain"
    else:
        content = await _read_upload(file, _READABLE_TYPES)
        filename = file.filename or "transkript.txt"
        content_type = file.content_type or "application/pdf"
    try:
        return await service.extract_transcript(
            db,
            tenant_id=tenant_id,
            candidate_id=candidate_id,
            filename=filename,
            content=content,
            content_type=content_type,
        )
    except PreconditionFailed as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
