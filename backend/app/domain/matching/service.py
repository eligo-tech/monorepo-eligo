"""Matching service.

STAGE 1 — deterministic hard filters (:func:`apply_hard_filters`): plain Python,
no LLM, fully reproducible. A candidate that fails ANY hard filter is excluded
(with an explicit reason).

STAGE 2 — soft ranking (:func:`rerank_and_explain`): the LLM boundary. In the
scaffold it is a transparent heuristic returning mock ``MatchReason`` objects.
An LLM would replace ONLY the body of ``rerank_and_explain`` — the hard-filter
gate above it is never delegated to a model.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.candidates.archive import live
from app.domain.candidates.models import Candidate
from app.domain.common.enums import MatchStrength, ReceiptAction, WorkPermitStatus
from app.domain.jobs.models import Job
from app.domain.matching.models import MatchReceipt
from app.domain.matching.salary import salary_fit
from app.domain.matching.schemas import MatchReason, MatchResult
from app.domain.verification import service as verification_service

# Work-permit statuses that satisfy a job requiring right-to-work.
_ELIGIBLE_PERMITS = {
    WorkPermitStatus.CITIZEN,
    WorkPermitStatus.PERMANENT,
    WorkPermitStatus.WORK_VISA,
}


def _norm(value: str) -> str:
    return value.strip().lower()


def active_criteria(job: Job) -> list[str]:
    """Which hard criteria this mandate actually carries.

    `apply_hard_filters` cannot filter on what is not recorded, and on the
    live workspace 63 of 76 mandates have no Muss-Kriterien and 72 no salary
    band — so for most of the book the deterministic half of the matching
    rule decides nothing and what reaches the recruiter is soft ranking over
    an unfiltered pool. That is not visible from a score, so every match
    result carries this list: empty means "nothing was filtered", and the
    screen says so rather than implying a verdict nobody reached.
    """
    criteria: list[str] = []
    if job.requires_work_permit:
        criteria.append("Arbeitserlaubnis")
    if job.location and job.location_radius_km is not None:
        criteria.append(f"Ort {job.location} ±{job.location_radius_km} km")
    if job.salary_max is not None:
        criteria.append(f"Gehaltsobergrenze {job.salary_max:,}".replace(",", ".") + " €")
    if job.required_certifications:
        criteria.append(f"{len(job.required_certifications)} Zertifikat(e)")
    if job.must_have_skills:
        criteria.append(f"{len(job.must_have_skills)} Muss-Skill(s)")
    return criteria


def apply_hard_filters(candidate: Candidate, job: Job) -> list[str]:
    """Return a list of hard-filter failure reasons (empty == candidate passes).

    Deterministic and side-effect free. These are non-negotiable constraints:
    a candidate failing any of them is legally/commercially unplaceable, so no
    amount of soft similarity can override them.
    """
    failures: list[str] = []

    # 1. Right to work.
    if job.requires_work_permit and candidate.work_permit not in _ELIGIBLE_PERMITS:
        # work_permit comes back from the DB as a plain string (String column),
        # so read `.value` defensively — it may already be one.
        permit = getattr(candidate.work_permit, "value", candidate.work_permit)
        failures.append(
            f"work permit '{permit}' does not satisfy right-to-work requirement"
        )

    # 2. Location radius (simplified: same-city match unless radius is open).
    #    A real implementation geocodes both and compares distance <= radius.
    if job.location and candidate.location:
        same_place = _norm(job.location) in _norm(candidate.location) or _norm(
            candidate.location
        ) in _norm(job.location)
        if job.location_radius_km is not None and not same_place:
            failures.append(
                f"location '{candidate.location}' outside "
                f"{job.location_radius_km}km of '{job.location}'"
            )

    # 3. Salary — only the FLOOR excludes.
    #    A wish above the ceiling used to drop the candidate. Now that a
    #    minimum is recorded, that would discard exactly the person the
    #    recruiter's own evaluation calls a rare full match: wish above the
    #    orientation, floor inside it, explicitly open to negotiating. The
    #    shared rule decides, so the cockpit and the matcher cannot disagree.
    fit = salary_fit(
        minimum=candidate.salary_minimum,
        wish=candidate.salary_expectation,
        job_min=job.salary_min,
        job_max=job.salary_max,
        currency=job.salary_currency,
    )
    if fit.excludes:
        failures.append(
            f"salary minimum {candidate.salary_minimum} exceeds cap {job.salary_max}"
        )

    # 4. Required certifications — every one must be present.
    candidate_skills = {_norm(s) for s in candidate.skills}
    for cert in job.required_certifications:
        if _norm(cert) not in candidate_skills:
            failures.append(f"missing required certification '{cert}'")

    # 5. Must-have skills — every one must be present.
    for skill in job.must_have_skills:
        if _norm(skill) not in candidate_skills:
            failures.append(f"missing must-have skill '{skill}'")

    return failures


def rerank_and_explain(candidate: Candidate, job: Job) -> tuple[
    float, MatchStrength, list[MatchReason]
]:
    """SOFT ranking + explanation — THE LLM BOUNDARY.

    Returns ``(score, strength, reasons)``. Today this is a deterministic
    heuristic that produces mock, evidence-backed ``MatchReason`` objects so the
    frontend has realistic data.

    An LLM integration replaces ONLY this function's body: it would receive the
    candidate profile + job and return the same typed tuple. It must NEVER be
    given authority to override :func:`apply_hard_filters`, and its output stays
    a *recommendation* surfaced to a human — never an automated decision
    (GDPR Art. 22).
    """
    reasons: list[MatchReason] = []
    candidate_skills = {_norm(s) for s in candidate.skills}

    # Skill overlap beyond the must-haves.
    job_skills = {_norm(s) for s in job.must_have_skills}
    overlap = candidate_skills & job_skills
    if overlap:
        reasons.append(
            MatchReason(
                title="Core skills align",
                strength=MatchStrength.STRONG,
                evidence=f"matches {len(overlap)} required skill(s): "
                + ", ".join(sorted(overlap)),
            )
        )

    extra = candidate_skills - job_skills
    if extra:
        reasons.append(
            MatchReason(
                title="Additional relevant skills",
                strength=MatchStrength.MODERATE,
                evidence="also brings: " + ", ".join(sorted(extra)[:5]),
            )
        )

    # Seniority / title signal.
    if candidate.current_title:
        reasons.append(
            MatchReason(
                title="Relevant current role",
                strength=MatchStrength.MODERATE,
                evidence=f"currently {candidate.current_title}"
                + (f" at {candidate.current_company}" if candidate.current_company else ""),
            )
        )

    # Availability signal.
    if candidate.availability_weeks is not None and candidate.availability_weeks <= 8:
        reasons.append(
            MatchReason(
                title="Available soon",
                strength=MatchStrength.MODERATE,
                evidence=f"available in {candidate.availability_weeks} week(s)",
            )
        )

    # Simple transparent score: skill coverage weighted, capped at 1.0.
    coverage = (len(overlap) / len(job_skills)) if job_skills else 0.5
    verification_bonus = 0.2 * candidate.verification_score
    score = min(1.0, round(0.7 * coverage + 0.1 + verification_bonus, 3))

    if score >= 0.75:
        strength = MatchStrength.STRONG
    elif score >= 0.45:
        strength = MatchStrength.MODERATE
    else:
        strength = MatchStrength.WEAK

    if not reasons:
        reasons.append(
            MatchReason(
                title="Baseline eligibility",
                strength=MatchStrength.WEAK,
                evidence="passes hard filters; limited soft signal available",
            )
        )

    return score, strength, reasons


async def match_candidate(
    candidate: Candidate, job: Job
) -> MatchResult:
    """Full pipeline for one candidate<->job pair: hard filters, then soft rank."""
    failures = apply_hard_filters(candidate, job)
    criteria = active_criteria(job)
    if failures:
        return MatchResult(
            candidate_id=candidate.id,
            job_id=job.id,
            passed_hard_filters=False,
            hard_filter_failures=failures,
            hard_criteria=criteria,
            score=0.0,
            strength=MatchStrength.WEAK,
            reasons=[],
            ranker="deterministic-stub",
        )

    score, strength, reasons = rerank_and_explain(candidate, job)
    return MatchResult(
        candidate_id=candidate.id,
        job_id=job.id,
        passed_hard_filters=True,
        hard_filter_failures=[],
        hard_criteria=criteria,
        score=score,
        strength=strength,
        reasons=reasons,
        ranker="deterministic-stub",
    )


async def match_job(
    session: AsyncSession,
    *,
    job_id: uuid.UUID,
    tenant_id: uuid.UUID,
    include_rejected: bool = False,
    persist: bool = False,
    record: bool = True,
) -> list[MatchResult]:
    """Match the tenant's candidate pool against one job, ranked best-first.

    Records an ``ASSERT`` receipt for the matching run (agents/services that
    surface candidates leave a trace in the append-only ledger) and commits.
    ``record=False`` skips both, for a caller that writes its own receipt in
    the same transaction — the action registry's READ receipt for an AI client.
    """
    if persist and not record:
        # Persisting needs the commit that `record=False` skips.
        raise ValueError("persist=True requires record=True")
    job = (
        await session.execute(
            select(Job).where(Job.tenant_id == tenant_id, Job.id == job_id)
        )
    ).scalar_one_or_none()
    if job is None:
        return []

    candidates = (
        (
            await session.execute(
                # ELI-72: a deleted (archived) candidate is never matched.
                select(Candidate).where(Candidate.tenant_id == tenant_id, live())
            )
        )
        .scalars()
        .all()
    )

    results: list[MatchResult] = []
    for candidate in candidates:
        result = await match_candidate(candidate, job)
        if result.passed_hard_filters or include_rejected:
            results.append(result)

    results.sort(key=lambda r: (r.passed_hard_filters, r.score), reverse=True)

    if persist:
        for result in results:
            session.add(
                MatchReceipt(
                    tenant_id=tenant_id,
                    candidate_id=result.candidate_id,
                    job_id=result.job_id,
                    passed_hard_filters=result.passed_hard_filters,
                    hard_filter_failures=result.hard_filter_failures,
                    score=result.score,
                    strength=result.strength,
                    reasons=[r.model_dump() for r in result.reasons],
                    ranker=result.ranker,
                )
            )

    if not record:
        return results

    await verification_service.append_receipt(
        session,
        tenant_id=tenant_id,
        agent="matching_service",
        action=ReceiptAction.ASSERT,
        subject_type="job",
        subject_id=str(job_id),
        verified=True,
        summary=f"matched {len(results)} candidate(s) against job {job.title}",
        payload={
            "candidates_evaluated": len(candidates),
            "surfaced": len(results),
            "persisted": persist,
        },
    )
    await session.commit()
    return results


async def match_pair(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    candidate_id: uuid.UUID,
    job_id: uuid.UUID,
) -> MatchResult | None:
    """Match a single specified candidate against a single job."""
    candidate = (
        await session.execute(
            select(Candidate).where(
                Candidate.tenant_id == tenant_id, Candidate.id == candidate_id, live()
            )
        )
    ).scalar_one_or_none()
    job = (
        await session.execute(
            select(Job).where(Job.tenant_id == tenant_id, Job.id == job_id)
        )
    ).scalar_one_or_none()
    if candidate is None or job is None:
        return None
    return await match_candidate(candidate, job)


# Re-exported for convenience / discoverability.
DEFAULT_TENANT = settings.default_tenant_id