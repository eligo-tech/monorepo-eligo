"""Importing a recruiter's own ATS into the system-of-record.

Destination first, because it is the decision that matters: this writes
tenant-scoped `companies`, `managers`, `jobs` and `candidates`, and never a
`hub_` table. The corpus is shared across workspaces by design; a customer's
clients, contacts and mandates are the opposite of shared. Putting them there
would publish one customer's book of business to all of them.

Idempotent by construction. Every row carries the id it has in the SOURCE
system, so a second run updates what it created rather than duplicating it. That is not a
nicety: this is meant to run on a schedule, and an importer that cannot
recognise its own output doubles the book every night.

Order is load-bearing: companies, then managers (which need a company), then
jobs (which need both). A mandate whose company failed to import is attached to
nothing rather than to the wrong account.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import unattributed

from app.domain.atsimport.connectors.base import AtsExport
from app.domain.candidates.employment import normalize_employment_form
from app.domain.candidates import service as candidates_service
from app.domain.candidates.models import Candidate
from app.domain.common.enums import (
    ConfidenceSource,
    JobStatus,
    normalise_job_status,
)
from app.domain.companies.models import Company
from app.domain.erasure import service as erasure
from app.domain.jobs.models import Job
from app.domain.managers.models import Manager, ManagerInteraction

def _as_datetime(value: str | None) -> dt.datetime | None:
    """ISO-8601 with a Z suffix -> aware datetime.

    `fromisoformat` rejects the trailing Z on older Pythons and the source uses
    it everywhere, so it is normalised rather than trusted.
    """
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclasses.dataclass
class ImportSummary:
    companies_created: int = 0
    companies_updated: int = 0
    managers_created: int = 0
    managers_updated: int = 0
    jobs_created: int = 0
    jobs_updated: int = 0
    candidates_created: int = 0
    candidates_updated: int = 0
    #: Mandates whose company or manager was absent from the source. Counted and
    #: named rather than dropped silently — a mandate that lost its client is a
    #: fact about the import, not an implementation detail.
    jobs_without_company: int = 0
    jobs_without_manager: int = 0
    notes_created: int = 0
    #: New people the source still has but this workspace erased (GDPR Art.
    #: 17/21). Counted, never named — naming them would undo the erasure.
    managers_suppressed: int = 0
    candidates_suppressed: int = 0
    #: ELI-72: people the source still has whom this workspace deleted
    #: (archived, erased after 180 days). Skipped and counted, never named.
    candidates_archived: int = 0
    #: ELI-104: notes filed against candidates (their call summaries).
    candidate_notes_created: int = 0

    def as_dict(self) -> dict[str, int]:
        return dataclasses.asdict(self)


async def _by_external_id(
    session: AsyncSession, model, *, tenant_id: uuid.UUID, source_column: str,
    source: str,
) -> dict[str, object]:
    """Everything this tenant has already imported from this source, by its id."""
    rows = await session.scalars(
        select(model).where(
            model.tenant_id == tenant_id,
            getattr(model, source_column) == source,
            model.external_id.is_not(None),
        )
    )
    return {row.external_id: row for row in rows}


async def _merged_by_external_id(
    session: AsyncSession, *, tenant_id: uuid.UUID, source: str
) -> dict[str, Company]:
    """ELI-79: this source's ids of companies merged into another, mapped to
    the company they went into (`companies.merged_identities`)."""
    out: dict[str, Company] = {}
    rows = await session.scalars(select(Company).where(Company.tenant_id == tenant_id))
    for row in rows:
        for old in row.merged_identities or []:
            if old.get("source") == source and old.get("external_id"):
                out.setdefault(old["external_id"], row)
    return out


async def import_export(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    export: AtsExport,
    source: str,
) -> ImportSummary:
    """Upsert one connector's export into this workspace (see `_import_export`).

    ELI-69: the rows are the source system's, not the account that started
    the import — written `unattributed()`, so `created_by_*` stays NULL.
    """
    with unattributed():
        return await _import_export(session, tenant_id=tenant_id, export=export, source=source)


async def _import_export(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    export: AtsExport,
    source: str,
) -> ImportSummary:
    """Upsert one connector's export into this workspace. No network here.

    Takes already-parsed records rather than a client, so the whole mapping is
    testable against a captured payload with no credentials and no network —
    the same split `hub/adapters` uses.

    `source` is the connector key and is written to every row it creates:
    that is what makes a second run recognise its own output, and what lets
    two systems feed one workspace without fighting over the same records.
    """
    companies = export.companies
    managers = export.managers
    jobs = export.jobs
    candidates = export.candidates
    summary = ImportSummary()
    # Before anything is written: who was erased here. Refuses the whole run
    # when the workspace has erasures and the key to check them is missing.
    guard = await erasure.import_guard(session, tenant_id)

    # --- companies ---------------------------------------------------------
    existing_companies = await _by_external_id(
        session, Company, tenant_id=tenant_id, source_column="source", source=source
    )
    # ELI-79: a company merged into another answers as the one it went into —
    # by this source's id for it — and keeps the name a person chose for it.
    merged_into = await _merged_by_external_id(session, tenant_id=tenant_id, source=source)
    for external_id, row in merged_into.items():
        existing_companies.setdefault(external_id, row)
    company_by_external: dict[str, Company] = dict(existing_companies)  # type: ignore[arg-type]
    for record in companies:
        row = existing_companies.get(record.external_id)
        if row is not None and record.external_id in merged_into and row is merged_into[record.external_id]:
            company_by_external[record.external_id] = row
            continue
        if row is None:
            row = Company(
                tenant_id=tenant_id,
                name=record.name,
                source=source,
                external_id=record.external_id,
                # These are the workspace's own accounts, not market
                # observations — that is what importing an ATS means.
                is_client=True,
            )
            session.add(row)
            summary.companies_created += 1
        elif row.name != record.name:
            row.name = record.name
            summary.companies_updated += 1
        company_by_external[record.external_id] = row
    await session.flush()

    # --- managers ----------------------------------------------------------
    existing_managers = await _by_external_id(
        session, Manager, tenant_id=tenant_id, source_column="external_source", source=source
    )
    manager_by_external: dict[str, Manager] = dict(existing_managers)  # type: ignore[arg-type]
    for record in managers:
        company = (
            company_by_external.get(record.company_external_id)
            if record.company_external_id
            else None
        )
        if company is None:
            # `managers.company_id` is NOT NULL: a contact belongs to an
            # account. A person whose company did not import has nowhere to
            # hang, and inventing a placeholder company to hold them would put
            # a fictional account in the record.
            continue
        # Written on create AND update, for the same reason candidates are: the
        # first import predated the detail pass, so its rows hold a name, a role
        # and nothing to call the person with.
        detail = {
            "full_name": record.full_name,
            "role_title": record.job_title,
            "first_name": record.first_name,
            "last_name": record.last_name,
            "department": record.department,
            "email": record.email,
            "phone": record.phone,
            "external_code": record.code,
            "looks_for": record.looks_for,
            "street": record.street,
            "postal_code": record.postal_code,
            "city": record.city,
            "country": record.country,
            "last_contact_at": _as_datetime(record.last_contact_at),
            "linkedin_url": record.linkedin_url,
            "xing_url": record.xing_url,
            "facebook_url": record.facebook_url,
        }
        row = existing_managers.get(record.external_id)
        if row is None and guard.blocks(
            source=source, external_id=record.external_id, email=record.email
        ):
            summary.managers_suppressed += 1
            continue
        if row is None:
            row = Manager(
                tenant_id=tenant_id,
                company_id=company.id,
                full_name=record.full_name,
                role_title=record.job_title,
                external_id=record.external_id,
                external_source=source,
                skills=list(record.skills),
                tags=list(record.tags),
                # The recruiter's own CRM record, entered by them. Not collected
                # from a third party by US, so no Art. 14 notice falls due here
                # — the obligation, if any, arose when they first recorded the
                # person, and moving their own data between their own systems
                # is not a new collection. Recorded explicitly so the judgement
                # is visible and reversible rather than implied by a default.
                source=ConfidenceSource.HUMAN_VERIFIED.value,
                source_detail=f"{source}:{record.external_id}",
            )
            session.add(row)
            summary.managers_created += 1
        else:
            changed = False
            for attr, value in detail.items():
                # Absent in the source is not "delete what we have": a detail
                # call that failed would otherwise blank a good record.
                if value is not None and getattr(row, attr) != value:
                    setattr(row, attr, value)
                    changed = True
            if record.skills and list(row.skills or []) != list(record.skills):
                row.skills = list(record.skills)
                changed = True
            if record.tags and list(row.tags or []) != list(record.tags):
                row.tags = list(record.tags)
                changed = True
            if row.company_id != company.id:
                # People move. That is the single most valuable signal in
                # recruiting BD, so following it matters more than stability.
                row.company_id = company.id
                changed = True
            summary.managers_updated += int(changed)
        manager_by_external[record.external_id] = row
    await session.flush()

    # --- the conversation history ------------------------------------------
    # This is the part of a CRM that cannot be re-derived. A company can be
    # re-crawled and a mandate re-entered; "Budgets gerade low, nochmal im
    # November" exists only because someone wrote it down after a call.
    existing_notes = {
        row.external_id: row
        for row in await session.scalars(
            select(ManagerInteraction).where(
                ManagerInteraction.tenant_id == tenant_id,
                ManagerInteraction.external_source == source,
                ManagerInteraction.external_id.is_not(None),
            )
        )
    }
    for record in managers:
        manager_row = manager_by_external.get(record.external_id)
        if manager_row is None:
            continue
        for note in record.notes:
            if note.external_id in existing_notes:
                continue
            session.add(
                ManagerInteraction(
                    tenant_id=tenant_id,
                    manager_id=manager_row.id,
                    # The source's own category ("BD Call", "Meeting Notes") is
                    # kept verbatim rather than mapped onto InteractionType: a
                    # forced mapping would turn a category someone chose into a
                    # near-miss, and the recruiter's word is the useful one.
                    interaction_type=note.category or "note",
                    occurred_at=_as_datetime(note.created_at)
                    or dt.datetime.now(dt.UTC),
                    summary=note.text,
                    external_id=note.external_id,
                    external_source=source,
                )
            )
            summary.notes_created += 1

    # --- jobs --------------------------------------------------------------
    existing_jobs = await _by_external_id(
        session, Job, tenant_id=tenant_id, source_column="external_source", source=source
    )
    for record in jobs:
        company = (
            company_by_external.get(record.company.external_id)
            if record.company
            else None
        )
        manager = (
            manager_by_external.get(record.manager.external_id)
            if record.manager
            else None
        )
        summary.jobs_without_company += int(company is None)
        summary.jobs_without_manager += int(manager is None)

        row = existing_jobs.get(record.external_id)
        # aiFind has one boolean, so an import can only ever say active or
        # inactive.
        status = (
            JobStatus.ACTIVE.value if record.is_open else JobStatus.INACTIVE.value
        )
        if row is None:
            session.add(
                Job(
                    tenant_id=tenant_id,
                    title=record.title,
                    client_company_id=company.id if company else None,
                    manager_id=manager.id if manager else None,
                    status=status,
                    external_id=record.external_id,
                    external_source=source,
                )
            )
            summary.jobs_created += 1
        else:
            # An import may CLOSE a mandate and must never reopen one. ELI-7
            # makes inactive final, and aiFind keeps reporting `is_open=true`
            # for a role the recruiter has finished with — so writing the
            # boolean straight back would undo that decision every night,
            # from a system that was never told about it.
            fields = [
                ("title", record.title),
                ("client_company_id", company.id if company else None),
                ("manager_id", manager.id if manager else None),
            ]
            if normalise_job_status(row.status) != JobStatus.INACTIVE.value:
                fields.append(("status", status))
            changed = False
            for attr, value in fields:
                if value is not None and getattr(row, attr) != value:
                    setattr(row, attr, value)
                    changed = True
            summary.jobs_updated += int(changed)

    # --- candidates --------------------------------------------------------
    existing_candidates = await _by_external_id(
        session, Candidate, tenant_id=tenant_id, source_column="external_source", source=source
    )
    # ELI-72: the addresses of deleted (archived) candidates, so a new source
    # id for the same person does not create them a second time either.
    archived_emails = {
        e.strip().lower()
        for e in (await session.scalars(
            select(Candidate.email).where(
                Candidate.tenant_id == tenant_id, Candidate.archived_at.is_not(None),
                Candidate.email.is_not(None),
            )
        )).all()
        if e and e.strip()
    }
    candidate_by_external: dict[str, Candidate] = {}
    for record in candidates or []:
        row = existing_candidates.get(record.external_id)
        if (row is not None and row.archived_at is not None) or (
            row is None and record.email and record.email.strip().lower() in archived_emails
        ):
            # ELI-72: deleted ("Kandidat löschen") and waiting for the
            # 180-day erasure. The source still has them; an import must
            # neither revive nor update them — and the clock keeps running.
            summary.candidates_archived += 1
            continue
        if row is None and guard.blocks(
            source=source, external_id=record.external_id, email=record.email
        ):
            summary.candidates_suppressed += 1
            continue
        # Written on create AND on update: the first import ran before the
        # detail pass existed, so the rows it made carry a name and a title and
        # nothing else. Re-running must fill them in rather than decide they
        # already exist and move on.
        fields = {
            "full_name": record.full_name,
            "current_title": record.job_title,
            "employment_type": record.employment,
            # The source says "Permanent" / "Contract, Permanent"; the
            # filterable form is derived, and stays NULL when it is unclear.
            "employment_form": normalize_employment_form(record.employment),
            "first_name": record.first_name,
            "last_name": record.last_name,
            "sex": record.sex,
            "name_prefix": record.name_prefix,
            "date_of_birth": record.date_of_birth,
            "email": record.email,
            "xing_url": record.xing_url,
            "current_company": record.current_company,
            "industries": [record.industry] if record.industry else [],
            "street": record.street,
            "postal_code": record.postal_code,
            "city": record.city,
            "country": record.country,
            # `location` is what the matcher's radius filter reads, and the
            # source has no single field for it — composed from the parts that
            # exist rather than left empty.
            "location": ", ".join(
                p for p in (record.city, record.country) if p
            )
            or None,
            # ELI-104: the richer detail (telephones, career, roles, education).
            "phone": _fit(record.phone, 50),
            "linkedin_url": _fit(record.linkedin_url, 300),
            "languages": list(record.languages) or None,
            "notice_period": _fit(record.notice_period, 80),
            "availability": _fit(record.availability, 80),
            "willing_to_relocate": _fit(record.willing_to_relocate, 10),
            "current_salary": record.current_salary,
            "salary_expectation": record.salary_expectation,
            "total_years_experience": _fit(record.total_years_experience, 40),
            "motivation": record.motivation,
            "work_history": [dict(r) for r in record.work_history] or None,
            "education": [dict(e) for e in record.education] or None,
        }
        if row is None:
            row = Candidate(
                tenant_id=tenant_id,
                external_id=record.external_id,
                external_source=source,
                skills=list(record.skills),
                **{k: v for k, v in fields.items() if not _empty(v)},
            )
            session.add(row)
            summary.candidates_created += 1
        else:
            changed = False
            for attr, value in fields.items():
                # ELI-104: an import FILLS what is empty and never overwrites.
                # The workspace has worked on these people since they first
                # came over — a corrected address or title is the recruiter's,
                # and the source's older value must not undo it. Absent in the
                # source is likewise not "delete what we have".
                if not _empty(value) and _empty(getattr(row, attr)):
                    setattr(row, attr, value)
                    changed = True
            if record.skills and not row.skills:
                row.skills = list(record.skills)
                changed = True
            summary.candidates_updated += int(changed)
        candidate_by_external[record.external_id] = row

        # Completeness moves with every import; the verified share does not
        # (an import is a claim, not a check) — but both are recomputed from
        # the record so neither can drift away from it.
        await session.flush()
        await candidates_service.recompute_scores(
            session, tenant_id=tenant_id, candidate=row
        )

    # --- the candidates' own history (ELI-104) ------------------------------
    # The same table and the same idempotency as the managers' notes above:
    # `manager_id` empty, `candidate_id` set — what the candidate note
    # composer writes. Only people this run kept: an archived or suppressed
    # person has no row here, so nothing is filed against them.
    for record in candidates or []:
        row = candidate_by_external.get(record.external_id)
        if row is None:
            continue
        for note in record.notes:
            if note.external_id in existing_notes:
                continue
            interaction = ManagerInteraction(
                tenant_id=tenant_id,
                manager_id=None,
                candidate_id=row.id,
                # The source's own word ("Candidate Qualification"), kept
                # verbatim like the managers' notes: filters derive their
                # spellings from `normalise_interaction_type`.
                interaction_type=(note.category or "note")[:30],
                occurred_at=_as_datetime(note.created_at) or dt.datetime.now(dt.UTC),
                summary=note.text,
                external_id=note.external_id,
                external_source=source,
                # Who wrote it in the source — a name, not an account here, so
                # no `actor_user_id`: Tracking reads it as "Nicht zugeordnet".
                actor_name=_fit(note.author, 160),
            )
            session.add(interaction)
            existing_notes[note.external_id] = interaction
            summary.candidate_notes_created += 1

    await session.commit()
    return summary


def _empty(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _fit(value: str | None, length: int) -> str | None:
    """A source value cut to its column. A longer one is cut, not refused —
    the column is a display field, and the whole import must not fail on one
    person's unusually long notice period."""
    if value is None:
        return None
    text = value.strip()
    return text[:length] or None
