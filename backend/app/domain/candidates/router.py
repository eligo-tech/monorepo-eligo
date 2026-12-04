"""Candidates API."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    Actor,
    get_current_actor,
    get_current_tenant,
    get_ingest_tenant,
    require_admin_to_delete,
)
from app.core.database import get_db
from app.core.logging import get_logger
from app.domain.candidates import archive, service
from app.domain.candidates.schemas import (
    CandidateCreate,
    CandidateRead,
    CandidateUpdate,
    CompetingEmployerRead,
)
from app.domain.documents import service as documents_service
from app.domain.managers import service as managers_service
from app.domain.managers.schemas import (
    ManagerInteractionCreate,
    ManagerInteractionRead,
)

router = APIRouter(prefix="/candidates", tags=["candidates"])
logger = get_logger(__name__)


@router.get("", response_model=list[CandidateRead])
async def list_candidates(
    response: Response,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    limit: int = Query(default=100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
) -> list[CandidateRead]:
    """The pool, alphabetically, with `X-Total-Count` saying how big it is.

    The count is not decoration. This list is searched and filtered in the
    BROWSER, so a page of 100 out of 447 makes every search a search of the
    first hundred names and says nothing about the other 347 — the failure
    looks exactly like "we have nobody for that". The caller asks for what it
    can hold and compares the two numbers.
    """
    rows = await service.list_candidates(db, tenant_id=tenant_id, limit=limit)
    response.headers["X-Total-Count"] = str(
        await service.count_candidates(db, tenant_id=tenant_id)
    )
    # ELI-104: the "CV" / "kein CV" mark — ids only, never a file's bytes.
    with_cv = await documents_service.candidates_with_cv(db, tenant_id=tenant_id)
    # ELI-107: each row on its own. One record the schema cannot read (a
    # stored value of the wrong shape) answered 500 for the WHOLE pool on
    # 2026-12-04, and the recruiter saw nobody. A bad row is left out, logged
    # by id at ERROR (GlitchTip) and counted in `X-Skipped-Count`; the rest
    # of the pool is shown.
    out: list[CandidateRead] = []
    skipped = 0
    for r in rows:
        try:
            out.append(CandidateRead.model_validate(r).model_copy(update={"has_cv": r.id in with_cv}))
        except ValidationError as exc:
            skipped += 1
            logger.error(
                "candidate %s skipped in list: unreadable fields %s",
                r.id,
                sorted({".".join(map(str, e["loc"])) for e in exc.errors()}),
            )
    response.headers["X-Skipped-Count"] = str(skipped)
    return out


@router.get("/competing-employers", response_model=list[CompetingEmployerRead])
async def competing_employers(
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> list[CompetingEmployerRead]:
    """Companies this tenant's candidates named as other active processes.

    Declared BEFORE `/{candidate_id}`: FastAPI matches in order, and a later
    literal path would be swallowed by the uuid route.
    """
    return [
        CompetingEmployerRead.model_validate(row)
        for row in await service.competing_employers(db, tenant_id=tenant_id)
    ]


@router.post("/maintenance/purge-archived")
async def purge_archived(_: uuid.UUID = Depends(get_ingest_tenant)) -> dict[str, int]:
    """ELI-72: erase every candidate archived ("Kandidat löschen") more than
    180 days ago, in every workspace, through the Art. 17 erasure.

    MACHINE ONLY: run daily by `.github/workflows/candidate-retention.yml`;
    declared in `tests/test_operator_endpoints.py`, which refuses a user
    session. Without `ELIGO_SUPPRESSION_KEY` it erases nobody: 503 (the
    `erasure.NotConfigured` handler, the run goes red) once a candidate is
    due within 30 days, else 200 with `key_missing` (the run warns).
    Declared before `/{candidate_id}` routes, like every literal path here.
    """
    return await archive.purge_all_workspaces()


@router.post("/maintenance/parse-imported-cvs")
async def parse_imported_cvs(
    limit: int = Query(default=25, ge=1, le=200),
    _: uuid.UUID = Depends(get_ingest_tenant),
) -> dict:
    """ELI-104: read up to `limit` CVs an ATS import stored and nobody has
    read yet, in every workspace — grounded values fill EMPTY fields through
    `verify_and_commit`, everything else becomes a review item.

    MACHINE ONLY and MANUAL: `.github/workflows/cv-parse.yml` has no
    schedule, an operator starts it after the import (declared in
    `tests/test_operator_endpoints.py`). Without an LLM provider it reads
    nothing and says `no_llm`.
    """
    from app.domain.documents import cv_batch

    return await cv_batch.run_all_workspaces(limit=limit)


@router.post("/{candidate_id}/archive", response_model=CandidateRead)
async def archive_candidate(
    candidate_id: uuid.UUID,
    actor: Actor = Depends(require_admin_to_delete),
    db: AsyncSession = Depends(get_db),
) -> CandidateRead:
    """ELI-72 "Löschen": the candidate is gone from Eligo now and erased by
    the daily job after 180 days. Admins only (ELI-27). Archiving again
    keeps the first date. The Art. 17 "sofort endgültig" path is
    `POST /erasure/candidates/{id}`."""
    row = await archive.archive_candidate(
        db, tenant_id=actor.tenant_id, candidate_id=candidate_id,
        actor_user_id=actor.user_id, actor_name=actor.name,
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return CandidateRead.model_validate(row)


@router.post("/{candidate_id}/restore", response_model=CandidateRead)
async def restore_candidate(
    candidate_id: uuid.UUID,
    actor: Actor = Depends(require_admin_to_delete),
    db: AsyncSession = Depends(get_db),
) -> CandidateRead:
    """ELI-72: undo a deletion made by mistake, before the 180-day erasure.
    Admins only; API only — there is deliberately no button."""
    row = await archive.restore_candidate(db, tenant_id=actor.tenant_id, candidate_id=candidate_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return CandidateRead.model_validate(row)


@router.get("/{candidate_id}", response_model=CandidateRead)
async def get_candidate(
    candidate_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> CandidateRead:
    row = await service.get_candidate(
        db, tenant_id=tenant_id, candidate_id=candidate_id
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return CandidateRead.model_validate(row)


@router.patch("/{candidate_id}", response_model=CandidateRead)
async def update_candidate(
    candidate_id: uuid.UUID,
    payload: CandidateUpdate,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> CandidateRead:
    """Manually edit a candidate's fields.

    Each changed field is committed through the verification gate as a
    HUMAN_VERIFIED change, leaving an append-only receipt (attributed to the
    acting user) + provenance record.

    **409 means a colleague got there first.** If the payload carries
    `base_updated_at` and somebody else has committed one of the same fields
    since, nothing is written and the response names the disputed fields. The
    client reloads, or re-sends without the baseline to overwrite
    deliberately. Two people editing *different* fields of one candidate is
    not a conflict and never was — the patch is a per-field diff.
    """
    try:
        row = await service.update_candidate(
            db,
            tenant_id=actor.tenant_id,
            candidate_id=candidate_id,
            patch=payload,
            editor=actor.name,
        )
    except service.ConcurrentEdit as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {
                "code": "concurrent_edit",
                "fields": exc.fields,
                "message": (
                    "Diese Felder wurden von jemand anderem geändert, seit Sie "
                    "den Datensatz geöffnet haben: " + ", ".join(exc.fields)
                ),
            },
        ) from exc
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return CandidateRead.model_validate(row)


@router.get("/{candidate_id}/cv")
async def get_candidate_cv(
    candidate_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Stream the original uploaded CV (the evidence behind the parsed record)."""
    if await service.get_candidate(db, tenant_id=tenant_id, candidate_id=candidate_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    doc = await documents_service.get_latest_document(
        db, tenant_id=tenant_id, candidate_id=candidate_id
    )
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no original CV on file")
    return Response(
        content=doc.content,
        media_type=doc.content_type,
        headers={"Content-Disposition": f'inline; filename="{doc.filename}"'},
    )


@router.post("", response_model=CandidateRead, status_code=status.HTTP_201_CREATED)
async def create_candidate(
    payload: CandidateCreate,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> CandidateRead:
    payload.tenant_id = tenant_id  # force the authenticated tenant
    row = await service.create_candidate(db, data=payload)
    return CandidateRead.model_validate(row)

# --- Gesprächsnotizen on a candidate (ELI-9) -----------------------------
#
# The rows live in `manager_interactions`, which has carried a nullable
# `candidate_id` since it was created and never had one filled. These two
# routes are what fill it. They sit in this router because the URL a client
# asks is about a candidate; the service stays in `managers`, next to the
# model, the way `jobs/router.py` already reaches across.


@router.get("/{candidate_id}/interactions", response_model=list[ManagerInteractionRead])
async def list_candidate_interactions(
    candidate_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> list[ManagerInteractionRead]:
    if await service.get_candidate(db, tenant_id=tenant_id, candidate_id=candidate_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    rows = await managers_service.list_candidate_interactions(
        db, tenant_id=tenant_id, candidate_id=candidate_id
    )
    return [ManagerInteractionRead.model_validate(row) for row in rows]


@router.post(
    "/{candidate_id}/interactions",
    response_model=ManagerInteractionRead,
    status_code=status.HTTP_201_CREATED,
)
async def log_candidate_interaction(
    candidate_id: uuid.UUID,
    payload: ManagerInteractionCreate,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> ManagerInteractionRead:
    # Who wrote it, as on a manager's note (ELI-15) — and ELI-32's
    # "Nicht mehr kontaktieren" is a person's act that must name them.
    row = await managers_service.log_candidate_interaction(
        db, tenant_id=actor.tenant_id, candidate_id=candidate_id, payload=payload,
        actor_user_id=actor.user_id, actor_name=actor.name,
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found")
    return ManagerInteractionRead.model_validate(row)
