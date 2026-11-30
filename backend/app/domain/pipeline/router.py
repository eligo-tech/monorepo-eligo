"""Pipeline API — applications, state-machine transitions, and the board."""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Actor, get_current_actor, get_current_tenant, require_admin_to_delete
from app.core.database import get_db
from app.core.ratelimit import paid_ai_quota
from app.domain.pipeline import auswertung
from app.domain.pipeline import bewertung
from app.domain.pipeline import service
from app.domain.pipeline import steps as steps_mod
from app.domain.pipeline.evaluation import factory as evaluation_factory
from app.domain.pipeline.evaluation import propose as evaluation_propose
from app.domain.pipeline.schemas import (
    AssessmentRead,
    AssessmentWrite,
    AuswertungParse,
    AuswertungParsed,
    EvaluationPromptRead,
    EvaluationProviderRead,
    EvaluationRead,
    ProfileRead,
    ProcessJobRead,
    ProcessStepCreate,
    ProcessStepRead,
    ProcessStepUpdate,
    ApplicationCreate,
    ApplicationRead,
    BoardColumn,
    PipelineBoard,
    StageMove,
    StatusTransition,
)
from app.domain.pipeline.service import STAGE_LABELS, InvalidTransition

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


@router.get("/applications", response_model=list[ApplicationRead])
async def list_applications(
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> list[ApplicationRead]:
    rows = await service.list_applications(db, tenant_id=tenant_id)
    return [ApplicationRead.model_validate(r) for r in rows]


@router.post(
    "/applications",
    response_model=ApplicationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_application(
    payload: ApplicationCreate,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> ApplicationRead:
    payload.tenant_id = tenant_id  # force the authenticated tenant
    try:
        row = await service.create_application(db, data=payload)
    except service.CandidateArchived as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "candidate not found") from exc
    return ApplicationRead.model_validate(row)


@router.post("/applications/{application_id}/status", response_model=ApplicationRead)
async def transition_status(
    application_id: uuid.UUID,
    payload: StatusTransition,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> ApplicationRead:
    app = await service.get_application(
        db, tenant_id=actor.tenant_id, application_id=application_id
    )
    if app is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application not found")
    try:
        app = await service.transition_status(
            db,
            app=app,
            to_status=payload.to_status,
            actor=actor.name,
            actor_user_id=actor.user_id,
        )
    except InvalidTransition as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return ApplicationRead.model_validate(app)


@router.post("/applications/{application_id}/stage", response_model=ApplicationRead)
async def move_stage(
    application_id: uuid.UUID,
    payload: StageMove,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> ApplicationRead:
    app = await service.get_application(
        db, tenant_id=actor.tenant_id, application_id=application_id
    )
    if app is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application not found")
    app = await service.move_stage(
        db,
        app=app,
        to_stage=payload.to_stage,
        actor=actor.name,
        actor_user_id=actor.user_id,
    )
    return ApplicationRead.model_validate(app)


@router.get("/board", response_model=PipelineBoard)
async def board(
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> PipelineBoard:
    grouped = await service.board(db, tenant_id=tenant_id)
    columns = [
        BoardColumn(
            stage=stage,
            label=STAGE_LABELS[stage],
            applications=[ApplicationRead.model_validate(a) for a in apps],
        )
        for stage, apps in grouped.items()
    ]
    return PipelineBoard(columns=columns)

@router.get("/processes", response_model=list[ProcessJobRead])
async def processes(
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> list[ProcessJobRead]:
    """"Laufende Prozesse": every mandate with a candidate in play, grouped
    the way the recruiter's tracker groups them."""
    return [
        ProcessJobRead.model_validate(entry)
        for entry in await service.processes(db, tenant_id=tenant_id)
    ]


@router.post(
    "/applications/{application_id}/steps",
    response_model=ProcessStepRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_step(
    application_id: uuid.UUID,
    payload: ProcessStepCreate,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> ProcessStepRead:
    """Add a step to this one process, after the step named in `after`."""
    try:
        row = await service.add_step(
            db,
            tenant_id=actor.tenant_id,
            application_id=application_id,
            label=payload.label,
            after=payload.after,
            actor=actor.name,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    return _step_read(row)


@router.delete(
    "/applications/{application_id}/steps/{step_key}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_step(
    application_id: uuid.UUID,
    step_key: str,
    actor: Actor = Depends(require_admin_to_delete),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Take a step out of this one process.

    409 when the step already happened: a date and a verdict are a record of
    something that took place, and the tracker must not be able to deny it.
    Clear the entry first, then remove the step.
    """
    try:
        await service.remove_step(
            db,
            tenant_id=actor.tenant_id,
            application_id=application_id,
            step_key=step_key,
            actor=actor.name,
        )
    except service.StepHasHappened as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/applications/{application_id}/steps/{step_key}", response_model=ProcessStepRead
)
async def set_step(
    application_id: uuid.UUID,
    step_key: str,
    payload: ProcessStepUpdate,
    actor: Actor = Depends(get_current_actor),
    db: AsyncSession = Depends(get_db),
) -> ProcessStepRead:
    """Set a date, a verdict or a note on one step. Idempotent per step."""
    try:
        row = await service.set_step(
            db,
            tenant_id=actor.tenant_id,
            application_id=application_id,
            step_key=step_key,
            scheduled_at=payload.scheduled_at,
            done_at=payload.done_at,
            outcome=payload.outcome,
            note=payload.note,
            clear=payload.clear,
            actor=actor.name,
            # ELI-15: who ticked it. The step row IS the event the KPI
            # counts, so it carries its own author.
            actor_user_id=actor.user_id,
            fee_eur=payload.fee_eur,
        )
    except service.FeeNotOnDeal as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return _step_read(row)


def _step_read(row) -> ProcessStepRead:
    """One wire shape for a step, so the two write paths cannot disagree."""
    return ProcessStepRead.model_validate(
        {
            "step_key": row.step_key,
            "label": steps_mod.label_for(row.step_key, row.label),
            "kind": steps_mod.kind_for(row.step_key),
            "position": row.position,
            "custom": steps_mod.is_custom(row.step_key),
            "scheduled_at": service.as_utc(row.scheduled_at),
            "done_at": service.as_utc(row.done_at),
            "outcome": row.outcome,
            "note": row.note,
        }
    )


@router.post("/auswertung/parse", response_model=AuswertungParsed)
async def parse_auswertung_document(
    payload: AuswertungParse,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
) -> AuswertungParsed:
    """Read a pasted Kandidatenauswertung into the fields of the form.

    Stores nothing and touches no database. The recruiter pastes the document
    they just wrote, sees what was understood, corrects it and saves — the
    same split the rest of the system runs on: this proposes, the human
    commits. It is deterministic text parsing, not a model, so what it fills
    in can be checked against the words above it.
    """
    parsed = auswertung.parse_auswertung(payload.text)
    assessment = parsed["assessment"]
    score = assessment["fit_score"]
    if score is not None and not 0 <= score <= 10:
        # A document that scores "12 / 10" is read, not refused: everything
        # else in it is still worth filling in. The score is left empty
        # rather than clamped, because 10 is not what the document said.
        assessment["fit_score"] = None
    return AuswertungParsed(
        assessment=AssessmentWrite(**assessment),
        profile=ProfileRead(**parsed["candidate"]),
    )


@router.get(
    "/applications/{application_id}/bewertung-prompt",
    response_model=EvaluationPromptRead,
)
async def evaluation_prompt(
    application_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> EvaluationPromptRead:
    """The Bewertungs-Prompt for this candidate on this mandate (ELI-41).

    Reads only; stores nothing and calls no model. The recruiter copies it
    into Claude, and pastes the answer back through "Nach dem Gespräch
    erfassen" — where it is parsed into the form and saved by a person.
    """
    material = await service.evaluation_material(
        db, tenant_id=tenant_id, application_id=application_id
    )
    if material is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application not found")
    prompt = bewertung.build_prompt(material)
    return EvaluationPromptRead(
        prompt=prompt, sources=bewertung.sources(material), chars=len(prompt)
    )


def _evaluation(row) -> EvaluationRead:  # noqa: ANN001 — AgentProposal
    from app.domain.proposals import service as proposals

    args = row.args or {}
    generated = args.get("generated_at")
    return EvaluationRead(
        id=row.id,
        status=proposals.effective_status(row),
        model=args.get("model"),
        provider=args.get("provider"),
        generated_at=dt.datetime.fromisoformat(generated) if generated else None,
        text=args.get("text"),
        assessment=AssessmentWrite(**args["assessment"]) if args.get("assessment") else None,
        flags=list(args.get("flags") or []),
        client_text_withheld=bool(args.get("client_text_withheld")),
        created_at=service.as_utc(row.created_at),
        expires_at=proposals.expires_at(row),
    )


@router.get("/evaluation/provider", response_model=EvaluationProviderRead)
async def evaluation_provider(
    tenant_id: uuid.UUID = Depends(get_current_tenant),
) -> EvaluationProviderRead:
    """Whether a model is configured for "Bewertung erstellen" (ELI-42).
    Without one the cockpit offers only the copy-prompt (ELI-41)."""
    evaluator = evaluation_factory.get_evaluator()
    return EvaluationProviderRead(
        available=evaluator is not None,
        model=evaluator.model if evaluator is not None else None,
    )


@router.post(
    "/applications/{application_id}/evaluation",
    response_model=EvaluationRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_evaluation(
    application_id: uuid.UUID,
    actor: Actor = Depends(paid_ai_quota),
    db: AsyncSession = Depends(get_db),
) -> EvaluationRead:
    """Ask the configured model for a Kandidatenauswertung (ELI-42).

    The answer is checked by code and stored as a PROPOSAL — nothing is
    written to the assessment until a recruiter confirms it via
    `POST /proposals/{id}/confirm`. Errors never echo the model's or the
    SDK's text: either may quote the candidate's documents.
    """
    from app.domain.proposals import service as proposals

    try:
        row = await evaluation_propose.propose_evaluation(
            db,
            tenant_id=actor.tenant_id,
            application_id=application_id,
            evaluator=evaluation_factory.get_evaluator(),
            user_id=actor.user_id,
            name=actor.name,
        )
    except evaluation_propose.NoEvaluator as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "no_llm", "message": "no model configured — copy the prompt instead"},
        ) from exc
    except evaluation_propose.EvaluatorFailed as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            {"code": "llm_failed", "message": "the model did not answer — nothing was stored"},
        ) from exc
    except proposals.TooManyPending as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"code": "too_many_pending", "message": str(exc)},
        ) from exc
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "application not found")
    return _evaluation(row)


@router.get(
    "/applications/{application_id}/evaluation", response_model=EvaluationRead
)
async def read_evaluation(
    application_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> EvaluationRead:
    """The open AI evaluation of this process, if any (404 otherwise)."""
    row = await evaluation_propose.pending_for(
        db, tenant_id=tenant_id, application_id=application_id
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no open evaluation")
    return _evaluation(row)


@router.get(
    "/applications/{application_id}/assessment", response_model=AssessmentRead
)
async def read_assessment(
    application_id: uuid.UUID,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> AssessmentRead:
    """The Kandidatenauswertung for this candidate on this mandate."""
    row = await service.get_assessment(
        db, tenant_id=tenant_id, application_id=application_id
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no assessment yet")
    return AssessmentRead.model_validate(row)


@router.put(
    "/applications/{application_id}/assessment", response_model=AssessmentRead
)
async def write_assessment(
    application_id: uuid.UUID,
    payload: AssessmentWrite,
    tenant_id: uuid.UUID = Depends(get_current_tenant),
    db: AsyncSession = Depends(get_db),
) -> AssessmentRead:
    """Write (or rewrite) the assessment. A full replacement, by design."""
    try:
        row = await service.set_assessment(
            db,
            tenant_id=tenant_id,
            application_id=application_id,
            fit_score=payload.fit_score,
            verdict=payload.verdict,
            strengths=payload.strengths,
            risks=payload.risks,
            client_summary=payload.client_summary,
            technologies=payload.technologies,
            basis=payload.basis,
            assessed_at=payload.assessed_at,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return AssessmentRead.model_validate(row)
