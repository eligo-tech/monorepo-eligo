"""ELI-79: "Unternehmen zusammenführen" — one company held twice becomes one.

A person picks the company to keep (the TARGET); the duplicate (the SOURCE)
is merged into it in ONE transaction and is gone afterwards. Business layer:
no FastAPI here; the router maps the exceptions.

Every reference to a tenant company, and what happens to it here — the
inventory the PR lists for review (grep `ForeignKey("companies` and
`company_id` over `app/`):

  * `managers.company_id` (FK; managers AND leads — one table, `stage`)
    → re-pointed. Provenance (`source`, `source_detail`), the Art. 14 state
    (`art14_notified_at`), stage, notes, phones and follow-ups are on the
    person and are not touched: moving a person to the right company record
    is not a new collection of their data.
  * `jobs.client_company_id` (FK; mandates) → re-pointed.
  * `hub_company_link.company_id` (FK; Markt links) → re-pointed. The
    unique key is (tenant, hub site), so two companies can never hold the
    same site: there is no link collision to resolve.
  * `enrichment_records` / `receipts` naming the source id → left as they
    are: they are the source's history (receipts are append-only by
    trigger). The merge's own receipts name both ids, so the trail is
    followable from either.
  * The source's own fields → copied onto the target only where the target
    is empty; a person's Lead/Kunde decision only where the target has none.
  * The source's identity (id, name, town, import source and id) → appended
    to `companies.merged_identities` with the source's own list, so
    re-imports, "+ Unternehmen" and the erasure guard land on the target.

Nothing in the shared corpus (`hub_*`) is read for writing or written.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.common.enums import ConfidenceSource, ReceiptAction
from app.domain.companies.models import Company

AGENT = "recruiter_company_merge"

#: Every foreign key to `companies.id`, each re-pointed by `merge`.
#: `tests/test_company_merge.py` reads the models and fails when a table is
#: added that is not listed here.
REPOINTED = ("managers.company_id", "jobs.client_company_id", "hub_company_link.company_id")

#: Plain fields copied from the duplicate when the kept company has none.
_FILL_FIELDS = ("domain", "industry", "location", "impressum", "is_agency")
#: Copied together or not at all: a date without who said so is half a fact.
_FRAMEWORK = ("framework_contract_on", "framework_contract_by", "framework_contract_by_name")


class SameCompany(ValueError):
    """A company cannot be merged into itself."""


async def _pair(
    session: AsyncSession, tenant_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID, *, lock: bool
) -> tuple[Company, Company]:
    """Both companies of this workspace, locked for the merge (in id order,
    so two merges of the same pair cannot deadlock). LookupError when either
    is not here — another workspace's company is simply not found."""
    if source_id == target_id:
        raise SameCompany("a company cannot be merged into itself")
    stmt = (
        select(Company)
        .where(Company.tenant_id == tenant_id, Company.id.in_([source_id, target_id]))
        .order_by(Company.id)
    )
    if lock:
        stmt = stmt.with_for_update()
    rows = {c.id: c for c in (await session.scalars(stmt)).all()}
    if source_id not in rows or target_id not in rows:
        raise LookupError("company not found")
    return rows[source_id], rows[target_id]


def _empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _fills(source: Company, target: Company) -> dict[str, dict]:
    """What the target takes from the source: {label: {column: value}}."""
    out: dict[str, dict] = {}
    for field in _FILL_FIELDS:
        if _empty(getattr(target, field)) and not _empty(getattr(source, field)):
            out[field] = {field: getattr(source, field)}
    if target.framework_contract_on is None and source.framework_contract_on is not None:
        out["framework_contract"] = {f: getattr(source, f) for f in _FRAMEWORK}
    return out


async def _decided(session: AsyncSession, company: Company) -> bool:
    from app.domain.companies.service import _decided as decided_clause

    return bool(await session.scalar(select(decided_clause()).select_from(Company).where(Company.id == company.id)))


async def _counts(session: AsyncSession, tenant_id: uuid.UUID, company_id: uuid.UUID) -> dict[str, int]:
    from app.domain.followups.models import FollowUp
    from app.domain.hub.models import HubCompanyLink
    from app.domain.jobs.models import Job
    from app.domain.managers.models import Manager, ManagerInteraction

    people = select(Manager.id).where(Manager.tenant_id == tenant_id, Manager.company_id == company_id)

    async def count(stmt) -> int:  # noqa: ANN001
        return int(await session.scalar(stmt) or 0)

    return {
        "managers": await count(
            select(func.count(Manager.id)).where(
                Manager.tenant_id == tenant_id, Manager.company_id == company_id, Manager.stage != "bus_dev"
            )
        ),
        "leads": await count(
            select(func.count(Manager.id)).where(
                Manager.tenant_id == tenant_id, Manager.company_id == company_id, Manager.stage == "bus_dev"
            )
        ),
        "mandates": await count(
            select(func.count(Job.id)).where(Job.tenant_id == tenant_id, Job.client_company_id == company_id)
        ),
        "market_links": await count(
            select(func.count(HubCompanyLink.id)).where(
                HubCompanyLink.tenant_id == tenant_id, HubCompanyLink.company_id == company_id
            )
        ),
        "notes": await count(
            select(func.count(ManagerInteraction.id)).where(
                ManagerInteraction.tenant_id == tenant_id, ManagerInteraction.manager_id.in_(people)
            )
        ),
        "follow_ups": await count(
            select(func.count(FollowUp.id)).where(FollowUp.tenant_id == tenant_id, FollowUp.manager_id.in_(people))
        ),
    }


async def _same_names(session: AsyncSession, tenant_id: uuid.UUID, source: Company, target: Company) -> list[str]:
    """People held at BOTH companies under the same name. Shown so a person
    can tidy them up; never merged here — whether two records are one
    person is a human's call (§2.2)."""
    from app.domain.managers.models import Manager

    rows = (
        await session.execute(
            select(Manager.company_id, Manager.full_name).where(
                Manager.tenant_id == tenant_id, Manager.company_id.in_([source.id, target.id])
            )
        )
    ).all()
    at_target = {name.strip().casefold() for cid, name in rows if cid == target.id}
    return sorted({name for cid, name in rows if cid == source.id and name.strip().casefold() in at_target})


def _brief(company: Company) -> dict:
    return {"id": company.id, "name": company.name, "location": company.location}


async def preview(
    session: AsyncSession, *, tenant_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID
) -> dict:
    """What a merge would move, fill and flag. Writes nothing."""
    source, target = await _pair(session, tenant_id, source_id, target_id, lock=False)
    return {
        "source": _brief(source),
        "target": _brief(target),
        **await _counts(session, tenant_id, source.id),
        "fills": sorted(_fills(source, target)),
        "status_carried": await _decided(session, source) and not await _decided(session, target),
        "same_names": await _same_names(session, tenant_id, source, target),
    }


def _identity(source: Company) -> dict:
    return {
        "id": str(source.id),
        "name": source.name,
        "location": source.location,
        "source": source.source,
        "external_id": source.external_id,
        "merged_at": dt.datetime.now(dt.UTC).isoformat(),
    }


async def merge(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    actor: str | None,
) -> Company:
    """Merge `source_id` into `target_id` and delete the source. One
    transaction: either everything moved and the source is gone, or nothing
    changed. Raises SameCompany or LookupError (not this workspace's)."""
    from app.domain.companies.service import _record_status
    from app.domain.hub.models import HubCompanyLink
    from app.domain.jobs.models import Job
    from app.domain.managers.models import Manager
    from app.domain.verification import service as verification
    from app.domain.verification.schemas import ProposedChange

    try:
        source, target = await _pair(session, tenant_id, source_id, target_id, lock=True)
        counts = await _counts(session, tenant_id, source.id)
        fills = _fills(source, target)
        carry_status = await _decided(session, source) and not await _decided(session, target)
        source_status = "client" if source.is_client else "lead"

        async def _apply(_session: AsyncSession, _change: ProposedChange) -> None:
            for model, column in (
                (Manager, Manager.company_id),
                (Job, Job.client_company_id),
                (HubCompanyLink, HubCompanyLink.company_id),
            ):
                await _session.execute(
                    update(model)
                    .where(model.tenant_id == tenant_id, column == source.id)
                    .values({column.key: target.id})
                    .execution_options(synchronize_session=False)
                )
            for values in fills.values():
                for column, value in values.items():
                    setattr(target, column, value)
            target.bd_signals = {**(source.bd_signals or {}), **(target.bd_signals or {})}
            target.merged_identities = [
                *(target.merged_identities or []),
                _identity(source),
                *(source.merged_identities or []),
            ]
            await _session.delete(source)
            await _session.flush()

        result = await verification.verify_and_commit(
            session,
            change=ProposedChange(
                tenant_id=tenant_id,
                entity_type="company",
                entity_id=target.id,
                field="merged_from",
                proposed_value=str(source.id),
                source=ConfidenceSource.HUMAN_VERIFIED,
                # Counts and field names only — no person, no company name.
                source_detail=(
                    "Unternehmen zusammengeführt: "
                    + ", ".join(f"{k}={v}" for k, v in counts.items())
                    + (f"; ergänzt: {', '.join(sorted(fills))}" if fills else "")
                ),
                confidence=1.0,
            ),
            agent=AGENT,
            apply_hook=_apply,
            actor=actor,
        )
        if not result.committed:  # never at confidence 1.0 — but never silently either
            raise RuntimeError(f"merge not committed: {result.reason}")
        # The duplicate's own history ends with where it went.
        payload: dict = {"merged_into": str(target.id), "record_id": str(result.record.id)}
        if actor:
            payload["actor"] = actor
        await verification.append_receipt(
            session,
            tenant_id=tenant_id,
            agent=AGENT,
            action=ReceiptAction.WRITE,
            subject_type="company",
            subject_id=str(source_id),
            verified=True,
            summary="merged into company",
            payload=payload,
        )
        if carry_status:
            # A person's Lead/Kunde call on the duplicate, where none was made
            # on the kept company — recorded as its own decision, with a receipt.
            await _record_status(session, company=target, status=source_status, actor=actor)
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    await session.refresh(target)
    return target
