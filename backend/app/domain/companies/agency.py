"""ELI-79: "Ist keine Personalberatung" — a workspace corrects Markt's flag.

Markt decides once, at ingest, from the employer's NAME, that it is a
staffing firm (`hub_companies.staffing_name`, `resolution.looks_like_staffing_firm`).
A name rule is sometimes wrong, and the row it writes is the SHARED corpus —
so a workspace's correction is never written there (ARCHITECTURE.md RULE 3):
it lives on the workspace's own company (`companies.is_agency`, NULL =
follow Markt) and applies to every Markt site linked to that company
through this workspace's `hub_company_link`.

Readers that decide "is this employer an agency?" for a workspace go
through here: Markt's "Personalberatungen ausblenden"
(`hub.service._search_candidates`) and the "+ Lead" prefill
(`managers.prefill`). Business layer; no FastAPI.
"""

from __future__ import annotations

import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.common.enums import ConfidenceSource
from app.domain.companies.models import Company


def _linked_with(tenant_id: uuid.UUID, value: bool):
    """The Markt sites this workspace linked to a company it marked `value`."""
    from app.domain.hub.models import HubCompanyLink

    return (
        select(HubCompanyLink.hub_company_id)
        .join(Company, Company.id == HubCompanyLink.company_id)
        .where(
            HubCompanyLink.tenant_id == tenant_id,
            Company.tenant_id == tenant_id,
            Company.is_agency.is_(value),
        )
    )


def not_an_agency(tenant_id: uuid.UUID | None):
    """SQL: the `HubCompany` row is not an agency for this workspace — Markt's
    flag, unless the workspace said otherwise for a site it linked. Without a
    workspace (scripts, the snapshot), Markt's flag alone."""
    from app.domain.hub.models import HubCompany

    markt = HubCompany.staffing_name.is_(False)
    if tenant_id is None:
        return markt
    return or_(
        and_(markt, HubCompany.id.not_in(_linked_with(tenant_id, True))),
        HubCompany.id.in_(_linked_with(tenant_id, False)),
    )


async def override_for_site(
    session: AsyncSession, tenant_id: uuid.UUID, hub_company_id: uuid.UUID
) -> bool | None:
    """The workspace's correction for one Markt site, or None (follow Markt)."""
    from app.domain.hub.models import HubCompanyLink

    return await session.scalar(
        select(Company.is_agency)
        .join(HubCompanyLink, HubCompanyLink.company_id == Company.id)
        .where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id == hub_company_id,
            Company.tenant_id == tenant_id,
        )
    )


async def is_agency(session: AsyncSession, tenant_id: uuid.UUID, hub_company) -> bool:  # noqa: ANN001
    """Is this Markt employer a staffing firm, for this workspace?"""
    override = await override_for_site(session, tenant_id, hub_company.id)
    return bool(hub_company.staffing_name) if override is None else override


async def markt_flag(session: AsyncSession, tenant_id: uuid.UUID, company_id: uuid.UUID) -> bool:
    """What Markt says about the company: any linked site's name marks it."""
    from app.domain.hub.models import HubCompany, HubCompanyLink

    return bool(
        await session.scalar(
            select(HubCompany.id)
            .join(HubCompanyLink, HubCompanyLink.hub_company_id == HubCompany.id)
            .where(
                HubCompanyLink.tenant_id == tenant_id,
                HubCompanyLink.company_id == company_id,
                HubCompany.staffing_name.is_(True),
            )
            .limit(1)
        )
    )


async def set_agency(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    company_id: uuid.UUID,
    value: bool | None,
    actor: str | None,
) -> Company:
    """The switch on the company page, through the verification gate: an
    `is_agency` record and receipts naming the person. `None` follows Markt
    again. Raises LookupError for a company not in this workspace."""
    from app.domain.verification import service as verification
    from app.domain.verification.schemas import ProposedChange

    company = await session.scalar(
        select(Company).where(Company.tenant_id == tenant_id, Company.id == company_id)
    )
    if company is None:
        raise LookupError(str(company_id))

    async def _apply(_session: AsyncSession, _change: ProposedChange) -> None:
        company.is_agency = value

    result = await verification.verify_and_commit(
        session,
        change=ProposedChange(
            tenant_id=tenant_id,
            entity_type="company",
            entity_id=company.id,
            field="is_agency",
            proposed_value=None if value is None else ("true" if value else "false"),
            source=ConfidenceSource.HUMAN_VERIFIED,
            source_detail="Personalberatung von Hand korrigiert",
            confidence=1.0,
        ),
        agent="recruiter_manual_edit",
        apply_hook=_apply,
        actor=actor,
    )
    if not result.committed:  # never at confidence 1.0 — but never silently either
        await session.rollback()
        raise RuntimeError(f"agency flag not committed: {result.reason}")
    await session.commit()
    await session.refresh(company)
    return company
