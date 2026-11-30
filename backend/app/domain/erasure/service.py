"""Erase a person from one workspace, and keep them erased (GDPR Art. 17/21).

One transaction, in this order:

1. Check the name the admin typed matches — the action cannot be undone.
2. Collect every row that refers to the person, and every receipt that
   names the person or one of those rows.
3. Log the request (`erasure_requests`, naming nobody) and write the
   suppression fingerprints the import checks before it creates anyone.
4. Black out those receipts — `verification.erase_receipts` appends one
   ERASE receipt listing them, which is the only licence the trigger accepts.
5. Delete the rows, children first.

The caller commits. Nothing here sends anything anywhere: what reaches a
backup, a corpus copy or an export already made is outside this transaction
and is documented in ARCHITECTURE.md §3, not pretended away.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import uuid
from collections.abc import Iterable

from sqlalchemy import Text, cast, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domain.candidates.models import Candidate
from app.domain.documents.models import CandidateDocument
from app.domain.erasure.models import ErasureRequest, TenantSuppression
from app.domain.followups.models import FollowUp
from app.domain.interviews.models import Interview
from app.domain.jobs.models import Job
from app.domain.managers.models import Manager, ManagerInteraction, ManagerPhone
from app.domain.matching.models import MatchReceipt
from app.domain.notices.models import CandidateNotice
from app.domain.pipeline.models import Application, ApplicationAssessment, ProcessStep
from app.domain.proposals.models import AgentProposal
from app.domain.verification import service as verification
from app.domain.verification.models import BLACKOUT_SUMMARY, EnrichmentRecord, Receipt

#: "retention" (ELI-72): the daily job erasing a candidate archived ("Kandidat
#: löschen") more than 180 days ago — not a request by the person, so the API
#: schema (`EraseRequest.reason`) never accepts it.
REASONS = ("erasure", "objection", "retention")


class NotConfigured(RuntimeError):
    """ELIGO_SUPPRESSION_KEY is unset: an erasure could not stop the next import."""


class NotFound(LookupError):
    pass


class NameMismatch(ValueError):
    pass


# --- fingerprints --------------------------------------------------------------


def _key() -> bytes:
    if not settings.suppression_key:
        raise NotConfigured("ELIGO_SUPPRESSION_KEY is not set")
    return settings.suppression_key.encode()


def _normalise(kind: str, value: str) -> str:
    value = value.strip()
    return value.lower() if kind == "email" else value


def digest(tenant_id: uuid.UUID, kind: str, value: str) -> str:
    """HMAC-SHA256 of tenant:kind:value. Per workspace, so the same address in
    two workspaces gives two unrelated fingerprints."""
    material = f"{tenant_id}:{kind}:{_normalise(kind, value)}".encode()
    return hmac.new(_key(), material, hashlib.sha256).hexdigest()


def _import_ids(source: str | None, external_id: str | None, merged: Iterable[str] = ()) -> list[str]:
    ids = [f"{source}:{external_id}"] if source and external_id else []
    return ids + [m for m in merged if m]


def phone_value(phone: str | None) -> str | None:
    """A phone number as one string however an ad wrote it: "+49 (0) 7424
    943 126", "0049 7424 943126" and "07424 943126" are one number. DACH
    country codes become the trunk 0; fewer than 7 digits is not a number."""
    if not phone:
        return None
    # "Tel. +49 30 …": the label before the number must not hide its "+".
    raw = re.sub(r"^[^\d+]+", "", phone.strip())
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+") or digits.startswith("00"):
        digits = digits.lstrip("0")
        for cc in ("49", "43", "41"):
            if digits.startswith(cc):
                digits = "0" + digits[len(cc):].lstrip("0")
                break
    return digits if len(digits) >= 7 else None


def surname_at_company(company_name: str | None, surname: str | None) -> str | None:
    """"eugen forschner|denkinger" — the person as a public job ad names them
    (ELI-22 call list). Deliberately surname-only: "Frau Denkinger" in the
    next ad is the same person, and blocking a namesake at the same employer
    is the safe side of an erasure."""
    from app.domain.hub.contacts import _fold
    from app.domain.hub.resolution import normalize_company_name

    if not company_name or not surname or not surname.split():
        return None
    company = normalize_company_name(company_name)
    last = re.sub(r"[^a-z-]", "", _fold(surname.split()[-1]))
    return f"{company}|{last}" if company and last else None


def _direct(phone: str | None) -> str | None:
    """A number only if it reaches the person: a reception ("-0") or a
    hotline is shared by everyone at the employer, and fingerprinting it
    would take every colleague off the call list with the erased person."""
    from app.domain.hub.contacts import phone_kind

    return phone if phone and phone_kind(phone) == "direct" else None


def _keys(
    tenant_id: uuid.UUID,
    *,
    email: str | None,
    import_ids: list[str],
    phone: str | None = None,
    person_at: str | list[str] | None = None,
    other_phones: list[str] | tuple[str, ...] = (),
) -> list[tuple[str, str]]:
    keys = [("import_id", digest(tenant_id, "import_id", i)) for i in import_ids]
    if email and email.strip():
        keys.append(("email", digest(tenant_id, "email", email)))
    # ELI-22: ad contacts rarely carry an e-mail; the call list must still
    # not bring an erased contact back by phone or by name at the employer.
    # ELI-46: every direct number the contact has, not only the primary.
    for value in dict.fromkeys(phone_value(_direct(p)) for p in (phone, *other_phones)):
        if value:
            keys.append(("phone", digest(tenant_id, "phone", value)))
    for value in dict.fromkeys([person_at] if isinstance(person_at, str) else (person_at or [])):
        if value:
            keys.append(("surname_at_company", digest(tenant_id, "surname_at_company", value)))
    return keys


def _same_name(typed: str, actual: str | None) -> bool:
    fold = lambda v: " ".join((v or "").split()).casefold()  # noqa: E731
    return bool(actual) and fold(typed) == fold(actual)


# --- the erasure ---------------------------------------------------------------


async def _receipts_naming(session: AsyncSession, tenant_id: uuid.UUID, ids: set[str]) -> list[uuid.UUID]:
    """Receipts about the person or one of their rows: by subject, or because
    the payload mentions one of the ids (old notice receipts, proposals …)."""
    if not ids:
        return []
    rows = await session.execute(
        select(Receipt.id).where(
            Receipt.tenant_id == tenant_id,
            Receipt.summary != BLACKOUT_SUMMARY,
            Receipt.action != "erase",
            or_(
                Receipt.subject_id.in_(ids),
                *[cast(Receipt.payload, Text).contains(i) for i in ids],
            ),
        )
    )
    return [r for (r,) in rows.all()]


async def _proposals_naming(session: AsyncSession, tenant_id: uuid.UUID, ids: set[str]) -> list[uuid.UUID]:
    if not ids:
        return []
    rows = await session.execute(
        select(AgentProposal.id).where(
            AgentProposal.tenant_id == tenant_id,
            or_(
                *[cast(AgentProposal.args, Text).contains(i) for i in ids],
                *[cast(AgentProposal.snapshot, Text).contains(i) for i in ids],
            ),
        )
    )
    return [r for (r,) in rows.all()]


async def _ids(session: AsyncSession, column, *where) -> list[uuid.UUID]:  # noqa: ANN001
    return [r for (r,) in (await session.execute(select(column).where(*where))).all()]


async def _finish(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    subject_type: str,
    reason: str,
    requested_on: dt.date,
    actor_user_id: str | None,
    actor_name: str | None,
    keys: list[tuple[str, str]],
    receipt_ids: list[uuid.UUID],
    deletions: list[tuple[type, list[uuid.UUID]]],
) -> ErasureRequest:
    if reason not in REASONS:
        raise ValueError(f"reason must be one of {REASONS}")
    # The log row is written ONCE, at the end, already pointing at its ERASE
    # receipt: the app role may only insert into `erasure_requests`, never
    # change or delete a row, so the log cannot be rewritten after the fact
    # and `verify_chain` can trust it as the licence's backing.
    request_id = uuid.uuid4()
    erase = await verification.erase_receipts(
        session, tenant_id=tenant_id, receipt_ids=receipt_ids, request_id=request_id,
        subject_type=subject_type, actor_user_id=actor_user_id, actor_name=actor_name,
    )
    counts: dict[str, int] = {
        "receipts_blacked_out": len((erase.payload or {}).get("redacted", {})),
        # Zero means nothing can stop this person coming back: no e-mail and
        # no import id to fingerprint. The caller must say so.
        "suppressions_written": len(keys),
    }
    for model, ids in deletions:
        if ids:
            await session.execute(
                delete(model)
                .where(model.tenant_id == tenant_id, model.id.in_(ids))
                .execution_options(synchronize_session=False)
            )
        counts[model.__tablename__] = counts.get(model.__tablename__, 0) + len(ids)
    request = ErasureRequest(
        id=request_id, tenant_id=tenant_id, subject_type=subject_type, reason=reason,
        requested_on=requested_on, executed_by_user_id=actor_user_id,
        executed_by_name=actor_name, counts=counts, erase_receipt_id=erase.id,
    )
    session.add(request)
    session.add_all(
        TenantSuppression(tenant_id=tenant_id, request_id=request_id, kind=k, digest=d)
        for k, d in keys
    )
    await session.flush()
    # Bulk deletes bypassed the identity map; drop what it still holds about
    # the person, then reload the one object handed back.
    session.expire_all()
    await session.refresh(request)
    return request


async def erase_candidate(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    candidate_id: uuid.UUID,
    confirm_name: str,
    reason: str,
    requested_on: dt.date,
    actor_user_id: str | None,
    actor_name: str | None,
) -> ErasureRequest:
    _key()  # refuse before touching anything
    cand = (
        await session.execute(
            select(Candidate).where(Candidate.tenant_id == tenant_id, Candidate.id == candidate_id)
        )
    ).scalar_one_or_none()
    if cand is None:
        raise NotFound("candidate")
    if not _same_name(confirm_name, cand.full_name):
        raise NameMismatch("the name does not match")

    t = tenant_id
    applications = await _ids(session, Application.id, Application.tenant_id == t, Application.candidate_id == cand.id)
    steps = await _ids(session, ProcessStep.id, ProcessStep.tenant_id == t, ProcessStep.application_id.in_(applications))
    assessments = await _ids(
        session, ApplicationAssessment.id, ApplicationAssessment.tenant_id == t,
        ApplicationAssessment.application_id.in_(applications),
    )
    per_candidate = {
        model: await _ids(session, model.id, model.tenant_id == t, model.candidate_id == cand.id)
        # FollowUp first: it may point at one of the notes deleted after it.
        for model in (FollowUp, MatchReceipt, CandidateDocument, CandidateNotice, ManagerInteraction, Interview)
    }
    # A manager's follow-up confirmed from a note naming this candidate
    # carries that note's text: it goes with the note. ELI-82: so does the
    # "Feedback Kunde zu <Kandidat>" one a presentation put on the client
    # contact — it goes with the process (the FK cascades too; listed so
    # the counts name it and nothing rests on the cascade).
    per_candidate[FollowUp] = sorted({
        *per_candidate[FollowUp],
        *await _ids(session, FollowUp.id, FollowUp.tenant_id == t,
                    or_(FollowUp.source_interaction_id.in_(per_candidate[ManagerInteraction]),
                        FollowUp.application_id.in_(applications))),
    })
    linked = {str(cand.id), *map(str, applications), *map(str, steps), *map(str, assessments)}
    for ids in per_candidate.values():
        linked |= set(map(str, ids))
    records = await _ids(
        session, EnrichmentRecord.id, EnrichmentRecord.tenant_id == t,
        EnrichmentRecord.entity_id.in_([uuid.UUID(i) for i in linked]),
    )
    linked |= set(map(str, records))
    proposals = await _proposals_naming(session, t, linked)
    receipts = await _receipts_naming(session, t, linked)

    return await _finish(
        session, tenant_id=t, subject_type="candidate", reason=reason,
        requested_on=requested_on, actor_user_id=actor_user_id, actor_name=actor_name,
        keys=_keys(t, email=cand.email, import_ids=_import_ids(
            cand.external_source, cand.external_id, cand.merged_identities or [])),
        receipt_ids=receipts,
        deletions=[
            (ProcessStep, steps), (ApplicationAssessment, assessments), (Application, applications),
            *per_candidate.items(), (EnrichmentRecord, records), (AgentProposal, proposals),
            (Candidate, [cand.id]),
        ],
    )


async def erase_manager(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    manager_id: uuid.UUID,
    confirm_name: str,
    reason: str,
    requested_on: dt.date,
    actor_user_id: str | None,
    actor_name: str | None,
) -> ErasureRequest:
    """A client contact. Their mandates stay — they belong to the client
    company — and lose the link to the person."""
    _key()
    boss = (
        await session.execute(
            select(Manager).where(Manager.tenant_id == tenant_id, Manager.id == manager_id)
        )
    ).scalar_one_or_none()
    if boss is None:
        raise NotFound("manager")
    if not _same_name(confirm_name, boss.full_name):
        raise NameMismatch("the name does not match")

    t = tenant_id
    notes = await _ids(session, ManagerInteraction.id, ManagerInteraction.tenant_id == t,
                       ManagerInteraction.manager_id == boss.id)
    # Theirs, and any (e.g. a candidate's) copied from a note about them.
    follow_ups = await _ids(session, FollowUp.id, FollowUp.tenant_id == t,
                            or_(FollowUp.manager_id == boss.id, FollowUp.source_interaction_id.in_(notes)))
    # ELI-46: the numbers besides the primary. The FK cascades too; listed so
    # the erasure's counts name them and nothing rests on the cascade.
    phones = await _ids(session, ManagerPhone.id, ManagerPhone.tenant_id == t, ManagerPhone.manager_id == boss.id)
    other_phones = [p.number for p in boss.extra_phones]
    linked = {str(boss.id), *map(str, notes)}
    records = await _ids(session, EnrichmentRecord.id, EnrichmentRecord.tenant_id == t,
                         EnrichmentRecord.entity_id.in_([boss.id, *notes]))
    linked |= set(map(str, records))
    proposals = await _proposals_naming(session, t, linked)
    receipts = await _receipts_naming(session, t, linked)
    await session.execute(
        update(Job).where(Job.tenant_id == t, Job.manager_id == boss.id).values(manager_id=None)
        .execution_options(synchronize_session=False)
    )
    return await _finish(
        session, tenant_id=t, subject_type="manager", reason=reason,
        requested_on=requested_on, actor_user_id=actor_user_id, actor_name=actor_name,
        keys=_keys(
            t, email=boss.email, import_ids=_import_ids(boss.external_source, boss.external_id),
            phone=boss.phone,
            other_phones=other_phones,
            # Keyed on the employer as the ads name it (the hub link), and on
            # the workspace's own name for it — a renamed company or one
            # created by hand must still hold the person back.
            person_at=[
                surname_at_company(name, boss.last_name or boss.full_name)
                for name in await employer_names(session, t, boss.company_id)
            ],
        ),
        receipt_ids=receipts,
        deletions=[(FollowUp, follow_ups), (ManagerPhone, phones), (ManagerInteraction, notes), (EnrichmentRecord, records),
                   (AgentProposal, proposals), (Manager, [boss.id])],
    )


async def employer_names(session: AsyncSession, tenant_id: uuid.UUID, company_id: uuid.UUID | None) -> list[str]:
    """The employer's names: the workspace's own, and the corpus name of every
    hub company linked to it (tenant-scoped link)."""
    from app.domain.companies.models import Company
    from app.domain.hub.models import HubCompany, HubCompanyLink

    if company_id is None:
        return []
    row = (
        await session.execute(
            select(Company.name, Company.merged_identities).where(
                Company.tenant_id == tenant_id, Company.id == company_id
            )
        )
    ).first()
    own = row.name if row else None
    # ELI-79: a company merged into this one is still this employer — a
    # person erased under its old name must stay held back here.
    merged = [m.get("name") for m in ((row.merged_identities if row else None) or [])]
    linked = (
        await session.scalars(
            select(HubCompany.name)
            .join(HubCompanyLink, HubCompanyLink.hub_company_id == HubCompany.id)
            .where(HubCompanyLink.tenant_id == tenant_id, HubCompanyLink.company_id == company_id)
        )
    ).all()
    return list(dict.fromkeys(n for n in (own, *linked, *merged) if n))


class PersonGuard:
    """Answers "did this workspace erase the person an ad names?" (ELI-22).

    Same contract as `ImportGuard`: loaded once, free for a workspace with no
    erasures, and a workspace WITH erasures but no key cannot check — the
    caller gets `NotConfigured` rather than a list that lets them back.
    """

    def __init__(self, tenant_id: uuid.UUID, digests: dict[str, dt.date]) -> None:
        self._tenant = tenant_id
        self._digests = digests

    def blocks(self, **kw) -> bool:
        return self.erased_on(**kw) is not None

    def erased_on(
        self,
        *,
        company_name: str | None,
        surname: str | None,
        phone: str | None,
        email: str | None = None,
        other_names: tuple[str, ...] = (),
    ) -> dt.date | None:
        """When the person asked to be erased, or None if they did not."""
        if not self._digests:
            return None
        keys = _keys(
            self._tenant, email=email, import_ids=[], phone=phone,
            person_at=[surname_at_company(n, surname) for n in (company_name, *other_names)],
        )
        dates = [self._digests[d] for _, d in keys if d in self._digests]
        return max(dates) if dates else None


async def person_guard(session: AsyncSession, tenant_id: uuid.UUID) -> PersonGuard:
    rows = (
        await session.execute(
            select(TenantSuppression.digest, ErasureRequest.requested_on)
            .join(ErasureRequest, ErasureRequest.id == TenantSuppression.request_id)
            .where(TenantSuppression.tenant_id == tenant_id, TenantSuppression.lifted_at.is_(None))
        )
    ).all()
    if rows:
        _key()  # raises NotConfigured
    return PersonGuard(tenant_id, {d: on for d, on in rows})


# --- the import precondition -----------------------------------------------


class ImportGuard:
    """Answers "was this person erased here?" for one import run.

    Loaded once per run. A workspace with no suppressions needs no key and
    pays nothing. A workspace WITH suppressions and no key refuses to import
    at all: "could not check" must not become "let them back in".
    """

    def __init__(self, tenant_id: uuid.UUID, digests: set[str]) -> None:
        self._tenant = tenant_id
        self._digests = digests

    def blocks(self, *, source: str, external_id: str | None, email: str | None) -> bool:
        if not self._digests:
            return False
        keys = _keys(self._tenant, email=email, import_ids=_import_ids(source, external_id))
        return any(d in self._digests for _, d in keys)


async def active_digests(session: AsyncSession, tenant_id: uuid.UUID) -> set[str]:
    rows = await session.execute(
        select(TenantSuppression.digest).where(
            TenantSuppression.tenant_id == tenant_id, TenantSuppression.lifted_at.is_(None)
        )
    )
    return {d for (d,) in rows.all()}


async def import_guard(session: AsyncSession, tenant_id: uuid.UUID) -> ImportGuard:
    digests = await active_digests(session, tenant_id)
    if digests:
        _key()  # raises NotConfigured
    return ImportGuard(tenant_id, digests)


# --- a person added again by hand -------------------------------------------


class Suppressed(Exception):
    """The address belongs to someone this workspace erased. Carries the date
    they asked — never the address."""

    def __init__(self, requested_on: dt.date) -> None:
        super().__init__(f"erased on request of {requested_on.isoformat()}")
        self.requested_on = requested_on


async def guard_readd(
    session: AsyncSession, *, tenant_id: uuid.UUID, email: str | None, override: bool
) -> bool:
    """Refuse to create, by hand, a person this workspace erased — unless the
    recruiter confirms they came back of their own accord.

    Confirming lifts ONLY the e-mail fingerprint, and logs who lifted it. The
    import-id fingerprints stay: the old ATS record is the data the person
    asked to have deleted, and a re-application does not bring that back.
    Returns True when a suppression was lifted.
    """
    rows = await _active_email_rows(session, tenant_id, email)
    if not rows:
        return False
    if not override:
        raise Suppressed(max(on for _, on in rows))
    from app.core.context import current_actor_var

    actor = current_actor_var.get()
    now = dt.datetime.now(dt.UTC)
    for row, _ in rows:
        row.lifted_at = now
        row.lifted_by_user_id = getattr(actor, "user_id", None)
        row.lifted_by_name = getattr(actor, "name", None)
    await session.flush()
    return True


async def suppressed_on(
    session: AsyncSession, *, tenant_id: uuid.UUID, email: str | None
) -> dt.date | None:
    """The day this address's owner asked to be erased here, or None. For a
    preview that must ask BEFORE anything is written; never raises."""
    try:
        rows = await _active_email_rows(session, tenant_id, email)
    except NotConfigured:
        return None  # the save itself will say so (503)
    return max(on for _, on in rows) if rows else None


async def _active_email_rows(session: AsyncSession, tenant_id: uuid.UUID, email: str | None) -> list:
    if not email or not email.strip():
        return []
    if not await active_digests(session, tenant_id):
        return []  # nothing erased here: no key needed, nothing to check
    key = digest(tenant_id, "email", email)
    return (
        await session.execute(
            select(TenantSuppression, ErasureRequest.requested_on)
            .join(ErasureRequest, ErasureRequest.id == TenantSuppression.request_id)
            .where(
                TenantSuppression.tenant_id == tenant_id,
                TenantSuppression.kind == "email",
                TenantSuppression.digest == key,
                TenantSuppression.lifted_at.is_(None),
            )
        )
    ).all()
