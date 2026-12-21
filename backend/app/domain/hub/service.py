"""Information-hub business logic — ingestion, corpus reads, tenant overlay.

Two layers with different ownership, and the split is the whole design:

  * **The corpus** (`hub_companies`, `hub_job_postings`, `hub_observations`) is
    SHARED. Public facts about the outside world are the same for everyone, so
    they are stored once and crawled once. Ingestion takes no `tenant_id`.
  * **The overlay** (`hub_company_link`) is tenant-scoped like everything else:
    which corpus companies this tenant is watching, and which of their own CRM
    rows each maps to.

Ingestion is deliberately NOT an agent commit path. Agents propose changes to
the system-of-record and must pass `verification.verify_and_commit`; a posting
landing in the corpus asserts nothing about anyone's record and owes no receipt.
The receipt is owed at the crossing — adopting a corpus company into
`companies` — which is what `HubCompanyLink.company_id` marks.

What ingestion does owe is the gate in `gate.py`: preconditions on the fetch,
postconditions per record, and a re-query proving the rows landed.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import base64
import hashlib
import html
import json
import time
import re
import uuid

from sqlalchemy import Select, String, and_, case, cast, func, literal, or_, select, update
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domain.hub import gate, headcount, suppression
from app.domain.hub.spelling import (
    closest_word,
    has_other_spelling,
    umlaut_variants,
)
from app.domain.hub.adapters.base import FetchResult, SourceAdapter, SourcedPosting, SourceQuery
from app.domain.hub.families import job_family
from app.domain.hub.vacancy import vacancy_count, vacancy_counts_by, vacancy_key
from app.domain.hub.models import (
    JOB_FAMILY_RULES,
    UNCLASSIFIED,
    EMPLOYER,
    HubCompany,
    HubCompanyLink,
    HubCorpusSnapshot,
    HubJobPosting,
    HubObservation,
    HubPostingPayload,
    PARTNER_DUE,
    PARTNER_RETRY,
    PARTNER_SEEN,
)
from app.domain.hub.resolution import (
    extract_legal_form,
    identity_key,
    looks_like_natural_person,
    looks_like_staffing_firm,
    normalize_company_name,
    normalize_domain,
)
from app.domain.common.enums import ConfidenceSource
from app.domain.companies.models import Company
from app.domain.hub.schemas import IngestRequest, IngestSummary, RejectedRecord
from app.domain.verification import service as verification
from app.domain.verification.schemas import ProposedChange

logger = get_logger(__name__)


def _posting_hash(posting: SourcedPosting) -> str:
    """Fingerprint the fields that make a posting materially different.

    `last_seen_at` and the raw payload are excluded on purpose: a re-crawl that
    returns an identical vacancy must be a cheap touch, not a rewrite.
    """
    material = "|".join(
        str(part)
        for part in (
            posting.title,
            posting.description,
            posting.occupation,
            posting.employment_type,
            posting.postal_code,
            posting.city,
            posting.salary_min,
            posting.salary_max,
            posting.posted_at,
            posting.source_url,
        )
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def query_key(request: IngestRequest) -> str:
    """Stable fingerprint of a crawl slice — the *question*, not the answer.

    Two callers asking for "Berlin, 25km, page 1, no staffing" produce the same
    key, which is what lets the second one reuse the first one's fetch.
    `page` is part of the key on purpose: page 2 is a different question.
    """
    fields = {
            "source": request.source,
            "what": (request.what or "").strip().lower() or None,
            "where": (request.where or "").strip().lower() or None,
            "berufsfeld": request.berufsfeld,
            "radius_km": request.radius_km,
            "published_since_days": request.published_since_days,
            "page": request.page,
            "size": request.size,
            "include_staffing": request.include_staffing,
    }
    if request.sector is not None:  # only when set: older keys stay reusable
        fields["sector"] = request.sector
    # Only a non-default segment joins the fingerprint, so every existing
    # employer observation keeps its key and stays reusable.
    if request.segment != EMPLOYER:
        fields["segment"] = request.segment
    material = json.dumps(fields, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


async def _recent_observation(
    session: AsyncSession, *, key: str, max_age_minutes: int
) -> HubObservation | None:
    """The newest successful fetch of this exact slice, if it is still fresh.

    Only a 200 counts: reusing a failed fetch would cache an outage.
    """
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=max_age_minutes)
    return await session.scalar(
        select(HubObservation)
        .where(
            HubObservation.query_key == key,
            HubObservation.http_status == 200,
            HubObservation.fetched_at >= cutoff,
        )
        .order_by(HubObservation.fetched_at.desc())
        .limit(1)
    )


# --------------------------------------------------------------------------
# Ingestion — writes the SHARED corpus, so it takes no tenant
# --------------------------------------------------------------------------


async def ingest(
    session: AsyncSession,
    *,
    adapter: SourceAdapter,
    request: IngestRequest,
) -> IngestSummary:
    """Fetch one slice from a public source and merge it into the shared corpus.

    With `max_age_minutes` set, a recent fetch of the identical slice short-
    circuits the whole thing: no request, no writes, a summary saying so. That
    is what makes a per-user "refresh" button safe — the corpus is shared, so
    the first press does the work and the rest are free.
    """
    key = query_key(request)
    if request.max_age_minutes is not None:
        fresh = await _recent_observation(
            session, key=key, max_age_minutes=request.max_age_minutes
        )
        if fresh is not None:
            # Postgres returns an aware timestamptz; SQLite hands back a naive
            # datetime for the same column. Everything is written as UTC, so
            # re-attach the zone rather than branching on the dialect.
            fetched_at = fresh.fetched_at
            if fetched_at.tzinfo is None:
                fetched_at = fetched_at.replace(tzinfo=dt.UTC)
            age = int((dt.datetime.now(dt.UTC) - fetched_at).total_seconds() // 60)
            return IngestSummary(
                source=request.source,
                skipped=True,
                skipped_reason=(
                    f"corpus already current — this slice was fetched "
                    f"{age} minute(s) ago"
                ),
                reused_age_minutes=age,
                observation_id=fresh.id,
                fetched=fresh.record_count,
                total_available=fresh.total_available,
                companies_created=0,
                companies_matched=0,
                postings_created=0,
                postings_updated=0,
                notes=[f"✓ reused observation {str(fresh.id)[:8]} ({age} min old)"],
            )

    query = SourceQuery(
        what=request.what,
        where=request.where,
        berufsfeld=request.berufsfeld,
        radius_km=request.radius_km,
        published_since_days=request.published_since_days,
        page=request.page,
        size=request.size,
        include_staffing=request.include_staffing,
        segment=request.segment,
        sector=request.sector,
    )
    result = await adapter.fetch(query)
    return await merge_fetch(session, result=result, key=key, segment=request.segment)


async def merge_fetch(
    session: AsyncSession, *, result: FetchResult, key: str, segment: str = EMPLOYER
) -> IngestSummary:
    """Record one retrieval and merge its records into the corpus.

    Everything after the fetch, shared by every source: the observation, the
    gate, the opt-out list, identity, the upsert and the recount. `key` is the
    observation's query fingerprint; `segment` applies to records whose source
    does not decide their own.
    """
    rules = await suppression.load(session)

    observation = HubObservation(
        source=result.source,
        query_key=key,
        request_url=result.request_url,
        http_status=result.http_status,
        robots_allowed=result.robots_allowed,
        record_count=len(result.postings),
        total_available=result.total_available,
        content_hash=result.content_hash,
        fetched_at=result.fetched_at,
        note=result.note,
    )
    session.add(observation)
    # Committed BEFORE the gate runs: if a precondition then rejects this fetch,
    # the request rolls back, and the record that we asked and were refused must
    # survive that rollback. A refusal is evidence too.
    await session.commit()

    # --- precondition: is this retrieval usable at all? ------------------
    # Raises PreconditionFailed; the router maps that to 422.
    notes = [outcome.as_note() for outcome in gate.check_fetch(result)]

    now = dt.datetime.now(dt.UTC)
    rejected: list[RejectedRecord] = []
    accepted: list[tuple[SourcedPosting, str, str, str]] = []  # posting, basis, key, segment
    suppressed = 0

    # --- postcondition: per record --------------------------------------
    for posting in result.postings:
        # The record's own segment when its source decides per ad (EURES has
        # no staffing filter, so its adapter classifies); otherwise the query's.
        record_segment = posting.segment or segment
        # The opt-out list first, so a refused record never reaches `rejected`
        # — that list names the company, and naming it re-publishes it.
        if rules.blocks_company(posting.company.name, kind=record_segment):
            suppressed += 1
            continue
        ok, reason = gate.check_posting(posting, now=now)
        if not ok:
            rejected.append(
                RejectedRecord(
                    external_id=posting.external_id or None,
                    company=posting.company.name or None,
                    reason=reason,
                )
            )
            continue
        identity = identity_key(
            name=posting.company.name,
            website_domain=posting.company.website_domain,
            postal_code=posting.company.postal_code,
            city=posting.company.city,
            area=posting.company.area,
        )
        if identity is None:  # unreachable via check_posting; never trust that
            rejected.append(
                RejectedRecord(
                    external_id=posting.external_id or None,
                    company=posting.company.name or None,
                    reason="employer identity did not resolve",
                )
            )
            continue
        basis, dedupe = identity
        if record_segment != EMPLOYER:
            # Own namespace: "Die Autobahn GmbH des Bundes" named in an agency's
            # ad must not resolve onto the employer's row.
            dedupe = f"pav:{dedupe}"
        accepted.append((posting, basis, dedupe, record_segment))

    # --- merge companies -------------------------------------------------
    # One query for every company in the batch rather than one per posting: a
    # 100-record page touches ~60 distinct employers, most already known.
    dedupe_keys = {key for _, _, key, _ in accepted}
    existing_companies: dict[str, HubCompany] = {}
    if dedupe_keys:
        rows = await session.execute(
            select(HubCompany).where(HubCompany.dedupe_key.in_(dedupe_keys))
        )
        existing_companies = {row.dedupe_key: row for row in rows.scalars().all()}

    company_by_key: dict[str, HubCompany] = dict(existing_companies)

    for posting, basis, key, record_segment in accepted:
        company = company_by_key.get(key)
        sourced = posting.company
        if company is None:
            company = HubCompany(
                name=sourced.name,
                normalized_name=normalize_company_name(sourced.name),
                legal_form=extract_legal_form(sourced.name),
                dedupe_key=key,
                resolution_basis=basis,
                website_domain=normalize_domain(sourced.website_domain),
                street=sourced.street,
                postal_code=sourced.postal_code,
                city=sourced.city,
                region=sourced.region,
                country=sourced.country,
                latitude=sourced.latitude,
                longitude=sourced.longitude,
                industry=sourced.industry,
                suspected_natural_person=looks_like_natural_person(sourced.name),
                staffing_name=looks_like_staffing_firm(sourced.name),
                source=result.source,
                kind=record_segment,
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(company)
            company_by_key[key] = company
        else:
            company.last_seen_at = now
            # Backfill only. An observed value never overwrites one already
            # present — a later verified fact (VAT, register) outranks anything
            # a job board says, and this keeps ingest from trampling it.
            for field, value in (
                ("street", sourced.street),
                ("postal_code", sourced.postal_code),
                ("city", sourced.city),
                ("region", sourced.region),
                ("country", sourced.country),
                ("latitude", sourced.latitude),
                ("longitude", sourced.longitude),
                ("industry", sourced.industry),
            ):
                if getattr(company, field) is None and value is not None:
                    setattr(company, field, value)
            domain = normalize_domain(sourced.website_domain)
            if company.website_domain is None and domain:
                company.website_domain = domain
        # ELI-54: a size the source states in a structured field (EURES
        # `organisationSizeCode`), dated by this fetch; `headcount.replaces`
        # decides against what is stored. Written only when it changes.
        if sourced.employees_min is not None and headcount.replaces(
            new_source=result.source, new_as_of=result.fetched_at,
            cur_source=company.employees_source, cur_as_of=company.employees_as_of,
        ) and (company.employees_min, company.employees_max) != (sourced.employees_min, sourced.employees_max):
            company.employees_min = sourced.employees_min
            company.employees_max = sourced.employees_max
            company.employees_source = result.source
            company.employees_source_ref = f"{result.source}:{posting.external_id}"[:200]
            company.employees_evidence = (sourced.employees_evidence or "")[:500] or None
            company.employees_as_of = result.fetched_at
            company.employees_updated_at = now

    # Counted per distinct company, not per posting — one employer with eleven
    # vacancies is one matched company, not eleven.
    companies_matched = len(existing_companies)
    companies_created = len(company_by_key) - companies_matched

    await session.flush()  # assign company ids

    # --- merge postings --------------------------------------------------
    external_ids = {posting.external_id for posting, _, _, _ in accepted}
    existing_postings: dict[str, HubJobPosting] = {}
    if external_ids:
        rows = await session.execute(
            select(HubJobPosting).where(
                HubJobPosting.source == result.source,
                HubJobPosting.external_id.in_(external_ids),
            )
        )
        existing_postings = {row.external_id: row for row in rows.scalars().all()}

    postings_created = 0
    postings_updated = 0
    posting_external_ids_created: list[str] = []

    for posting, _, key, record_segment in accepted:
        company = company_by_key[key]
        content_hash = _posting_hash(posting)
        row = existing_postings.get(posting.external_id)

        if row is None:
            posting_id = uuid.uuid4()
            session.add(
                HubJobPosting(
                    id=posting_id,
                    hub_company_id=company.id,
                    observation_id=observation.id,
                    title=posting.title,
                    occupation=posting.occupation,
                    berufsfeld=posting.berufsfeld,
                    region=posting.region,
                    employment_type=posting.employment_type,
                    location_text=posting.location_text,
                    postal_code=posting.postal_code,
                    city=posting.city,
                    country=posting.country,
                    latitude=posting.latitude,
                    longitude=posting.longitude,
                    remote_possible=posting.remote_possible,
                    salary_min=posting.salary_min,
                    salary_max=posting.salary_max,
                    salary_currency=posting.salary_currency,
                    posted_at=posting.posted_at,
                    expires_at=posting.expires_at,
                    source=result.source,
                    source_url=posting.source_url,
                    external_id=posting.external_id,
                    content_hash=content_hash,
                    segment=record_segment,
                    # A source that ships the text in its listing (EURES) has
                    # nothing left to fetch: recorded, so the progress counts agree.
                    description_fetched_at=now if posting.description else None,
                    # An ad with no place (all of EURES) counts as itself from
                    # the start, instead of waiting for the backfill to say so.
                    vacancy_key=vacancy_key(
                        company.normalized_name, posting.title,
                        postal_code=posting.postal_code, city=posting.city, country=posting.country,
                    ) or f"id:{posting_id.hex}",
                    job_family=job_family(posting.title, posting.berufsfeld, source=result.source),
                    job_family_rules=JOB_FAMILY_RULES,
                    first_seen_at=now,
                    last_seen_at=now,
                    is_active=True,
                    payload=HubPostingPayload(
                        raw=rules.redact_json(posting.raw),
                        description=rules.redact(posting.description),
                    ),
                )
            )
            postings_created += 1
            posting_external_ids_created.append(posting.external_id)
            continue

        # Seen before: a touch when nothing changed, a rewrite when it did.
        # A touch moves `last_seen_at` only. `observation_id` is indexed, and
        # changing an indexed column rewrites every index on this table (~18),
        # which on each crawl's re-seen ads drained the Disk IO budget
        # (2026-11-12). It keeps naming the fetch that produced the row's
        # current content: it moves on a change or a return, not on a sighting.
        reobserved = row.closed_at is not None or not row.is_active or row.content_hash != content_hash
        row.last_seen_at = now
        if reobserved:
            row.observation_id = observation.id
        if row.closed_at is not None:
            # The source published a reference it had taken down (liveness.py).
            # Closure deleted its payload: restore the raw copy now, and ask
            # for the ad text and the partner page again.
            row.closed_at = None
            # A source that ships its text (EURES, Personio) has nothing left to fetch.
            row.description_fetched_at = now if posting.description else None
            row.source_page_fetched_at = None
            row.source_page_status = None
            row.payload = HubPostingPayload(
                raw=rules.redact_json(posting.raw), description=rules.redact(posting.description)
            )
        # Listed again, so no longer a suspect.
        row.unlisted_at = None
        row.check_due_at = None
        row.is_active = True
        # Backfill only. A posting first seen by a regional sweep has no field;
        # the next berufsfeld shard that returns it supplies one. Never clear a
        # known field because this particular slice did not ask for it.
        if posting.berufsfeld and not row.berufsfeld:
            row.berufsfeld = posting.berufsfeld
        # `region` belongs on the TOUCH path too, not only when content changed.
        # Almost every re-crawl returns an identical posting, so a backfill that
        # only runs on change effectively never runs — which is why the
        # Bundesland filter stayed empty after the column was added.
        if posting.region and not row.region:
            row.region = posting.region
        if row.content_hash != content_hash:
            row.title = posting.title
            if row.payload is None:
                row.payload = HubPostingPayload()
            row.payload.description = rules.redact(posting.description)
            # The text changed without a fetch stamp: queue the ad for the
            # contacts pass (`hub/ad_contacts.py`) to read it again.
            row.contacts_rules = None
            row.occupation = posting.occupation
            row.employment_type = posting.employment_type
            row.location_text = posting.location_text
            row.postal_code = posting.postal_code
            row.city = posting.city
            row.latitude = posting.latitude
            row.longitude = posting.longitude
            row.remote_possible = posting.remote_possible
            row.salary_min = posting.salary_min
            row.salary_max = posting.salary_max
            row.posted_at = posting.posted_at
            row.source_url = posting.source_url
            row.content_hash = content_hash
            row.payload.raw = rules.redact_json(posting.raw)
        # Recomputed on every touch: a changed title or place is a different
        # vacancy, and an ad the backfill has not reached gets its key here.
        # An unchanged value writes nothing (the ORM compares). Only with the
        # row's OWN company: a re-crawl resolving to another firm does not move
        # the row, so it must not take that firm's name either.
        # An ad that cannot be keyed (no place, title only a gender tag) takes
        # its own id — counted as itself, and out of the backfill's queue.
        if company.id == row.hub_company_id:
            row.vacancy_key = vacancy_key(
                company.normalized_name, row.title,
                postal_code=row.postal_code, city=row.city, country=row.country,
            ) or f"id:{row.id.hex}"
        # From the row's current title and field (either may have changed
        # above); an unchanged value writes nothing.
        row.job_family = job_family(row.title, row.berufsfeld, source=row.source)
        row.job_family_rules = JOB_FAMILY_RULES
        postings_updated += 1

    await session.flush()

    # --- recompute the BD signal for every company this slice touched ----
    touched = [company.id for company in company_by_key.values()]
    if touched:
        # Vacancies, not ads: a board relaying one role three times is one.
        counts = await session.execute(
            select(HubJobPosting.hub_company_id, vacancy_count())
            .where(
                HubJobPosting.hub_company_id.in_(touched),
                HubJobPosting.is_active.is_(True),
            )
            .group_by(HubJobPosting.hub_company_id)
        )
        open_counts = dict(counts.all())
        for company in company_by_key.values():
            company.open_postings_count = open_counts.get(company.id, 0)

    await session.commit()

    # --- postcondition: prove the rows are actually in the database ------
    # Re-queried after commit, not inferred from the ORM's bookkeeping.
    observed = await session.scalar(
        select(func.count(HubJobPosting.id)).where(
            HubJobPosting.source == result.source,
            HubJobPosting.external_id.in_(external_ids or {""}),
        )
    )
    landed = gate.check_persisted(expected=len(accepted), observed=observed or 0)
    # The source's own facets describe how the result set divides. Passing them
    # up means the crawler's shard plan comes from the API rather than from a
    # list in our code that silently goes stale.
    shard_plan = [
        {"value": value, "count": count}
        for value, count in sorted(
            (result.facet_counts or {}).items(), key=lambda kv: -kv[1]
        )
    ]
    notes.append(landed.as_note())
    if suppressed:
        notes.append(f"✗ {suppressed} record(s) refused: company on the opt-out list")
        # On the observation too: it is the durable record of this retrieval.
        observation.note = "; ".join(
            filter(None, [observation.note, f"suppressed={suppressed}"])
        )[:500]
        await session.commit()
    if rejected:
        notes.append(f"✗ {len(rejected)} record(s) rejected by postconditions")

    logger.info(
        "hub ingest source=%s fetched=%d companies=+%d/~%d postings=+%d/~%d rejected=%d suppressed=%d",
        result.source,
        len(result.postings),
        companies_created,
        companies_matched,
        postings_created,
        postings_updated,
        len(rejected),
        suppressed,
    )

    return IngestSummary(
        source=result.source,
        observation_id=observation.id,
        fetched=len(result.postings),
        total_available=result.total_available,
        companies_created=companies_created,
        companies_matched=companies_matched,
        postings_created=postings_created,
        postings_updated=postings_updated,
        posting_external_ids_created=posting_external_ids_created,
        rejected=rejected,
        suppressed=suppressed,
        dropped=result.dropped,
        notes=notes,
        shard_plan=shard_plan,
    )


async def deactivate_stale_postings(
    session: AsyncSession, *, older_than_days: int = 14
) -> dict[str, int]:
    """Close postings the crawler has stopped seeing.

    A *delta* crawl (only postings published since yesterday) is cheap but blind
    to removals: a filled vacancy simply stops appearing, and nothing in the
    delta says so. Absence is only observable over time, which is what
    `last_seen_at` records.

    Postings are deactivated, never deleted — a role that closed is itself a BD
    signal ("they filled it"), and the audit trail should show the vacancy
    existed. This also serves GDPR storage limitation: the active corpus stays
    current instead of accumulating years of dead listings.
    """
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=older_than_days)
    rows = await session.execute(
        select(HubJobPosting.id, HubJobPosting.hub_company_id).where(
            HubJobPosting.is_active.is_(True), HubJobPosting.last_seen_at < cutoff
        )
    )
    stale = rows.all()
    if not stale:
        return {"deactivated": 0, "companies_recounted": 0}

    posting_ids = [row[0] for row in stale]
    company_ids = {row[1] for row in stale}

    await session.execute(
        update(HubJobPosting)
        .where(HubJobPosting.id.in_(posting_ids))
        .values(is_active=False)
    )
    from app.domain.hub import ad_contacts

    await ad_contacts.forget(session, posting_ids)  # a closed ad names no one to call
    await session.flush()

    # The denormalized signal must follow, or "who is hiring hardest" keeps
    # counting vacancies that closed.
    from app.domain.hub.liveness import recount_open_postings

    await recount_open_postings(session, company_ids)
    await session.commit()

    logger.info(
        "hub maintenance: deactivated %d stale postings across %d companies",
        len(posting_ids),
        len(company_ids),
    )
    return {"deactivated": len(posting_ids), "companies_recounted": len(company_ids)}


async def fetch_missing_descriptions(
    session: AsyncSession,
    *,
    adapter: SourceAdapter,
    limit: int = 200,
    priority_terms: list[str] | None = None,
    external_ids: list[str] | None = None,
    delay: float = 0.3,
    segment: str | None = None,
) -> dict[str, int]:
    """Fill in ad text for postings that have none, most useful first.

    The listing endpoint never returns a description, so a corpus built from it
    can only search headlines — and a stack is usually named in the body:
    measured, 5% of TypeScript roles and 33% of Java roles carry the term in
    their title. Everything else was unfindable.

    Filling all of it would be one request per posting, ~26,000 against a free
    public service, mostly for ads nobody will place. So `priority_terms` — the
    union of saved searches — decides the order, and the text deepens where
    people actually recruit. Called with no terms it simply takes the newest.

    Idempotent and resumable: only rows with no description are considered, so
    an interrupted run costs nothing and the next one continues.
    """
    if not hasattr(adapter, "fetch_description"):
        return {"attempted": 0, "stored": 0, "empty": 0}

    # Never ATTEMPTED, not merely "has no description". A posting whose detail
    # call 404s never gains text, so selecting on the text alone re-picks it
    # forever — which is exactly what happened in production until the run was
    # killed. One attempt per posting; the timestamp leaves room for a
    # deliberate retry policy later.
    # `description_fetched_at IS NULL` alone is the "never attempted" marker —
    # migration 0015 made it so, and it is now the ONLY test available here
    # since the text itself moved to hub_posting_payload. Dropping the old
    # `description IS NULL` arm changes nothing: 0015 backfilled the timestamp
    # for every row that already carried text.
    stmt = select(HubJobPosting).where(
        HubJobPosting.is_active.is_(True),
        HubJobPosting.description_fetched_at.is_(None),
        HubJobPosting.source == adapter.name,
    )
    if segment is not None:
        stmt = stmt.where(HubJobPosting.segment == segment)
    if external_ids is not None:
        # Exact run scope supplied by the nightly coordinator. Do not let its
        # description pass drift into the historical backlog when some new
        # postings have no fetchable text or the run is repeated.
        stmt = stmt.where(HubJobPosting.external_id.in_(external_ids))
    if priority_terms:
        # Postings a saved profile would surface come first. A CASE rather than
        # a filter, so the run still makes progress once those are exhausted.
        wanted = or_(
            *[
                or_(
                    func.lower(HubJobPosting.title).like(f"%{term}%"),
                    func.lower(HubJobPosting.occupation).like(f"%{term}%"),
                )
                for term in priority_terms
            ]
        )
        stmt = stmt.order_by(
            case((wanted, 0), else_=1), HubJobPosting.posted_at.desc().nulls_last()
        )
    else:
        stmt = stmt.order_by(HubJobPosting.posted_at.desc().nulls_last())

    from app.domain.hub.adapters.base import SourceUnreachable

    rows = (await session.execute(stmt.limit(limit))).scalars().all()
    rules = await suppression.load(session)
    stored = empty = attempted = 0
    unreachable = False
    for row in rows:
        try:
            text = await adapter.fetch_description(row.external_id)
        except SourceUnreachable as exc:
            # The source is down, not this posting. Stop, and leave every
            # remaining row UNSTAMPED: marking them attempted would retire
            # them permanently over an outage, and the text is the whole
            # reason the corpus is searchable.
            logger.warning("descriptions: source unreachable, stopping pass (%s)", exc)
            unreachable = True
            break
        except Exception as exc:
            # One bad posting must not end the run.
            logger.info("description fetch failed for %s: %s", row.external_id, exc)
            text = None
        # Stamped on every outcome a SOURCE gave us, including "no text": the
        # point is that this posting has been tried, not that it yielded.
        row.description_fetched_at = dt.datetime.now(dt.UTC)
        attempted += 1
        if text:
            if row.payload is None:
                row.payload = HubPostingPayload()
            row.payload.description = rules.redact(text)
            stored += 1
        else:
            empty += 1
        if delay:
            await asyncio.sleep(delay)
    await session.commit()

    logger.info(
        "descriptions: attempted=%d stored=%d empty=%d unreachable=%s",
        attempted, stored, empty, unreachable,
    )
    return {
        "attempted": attempted,
        "stored": stored,
        "empty": empty,
        "source_unreachable": unreachable,
    }


async def _watched_employer_names() -> list[str]:
    """Employers ANY workspace watches, as corpus `normalized_name`s only.

    A deliberate cross-tenant read on the OWNER connection, same reasoning as
    `searches.service.list_crawl_profiles`: the app role is RLS-bound, and an
    ingest request is pinned to one tenant, so reading `hub_company_link`
    through it sees that tenant's links alone — the "watched first" order
    silently did nothing in production. Returns names of PUBLIC corpus
    employers and nothing else: no tenant, no count, no link row. The crawler
    learns what to read first, never who is interested.
    """
    from app.core.database import AdminSessionLocal

    async with AdminSessionLocal() as admin:
        rows = await admin.execute(
            select(HubCompany.normalized_name)
            .where(HubCompany.id.in_(select(HubCompanyLink.hub_company_id)))
            .distinct()
        )
        return list(rows.scalars().all())


async def fetch_missing_partner_pages(
    session: AsyncSession,
    *,
    fetcher,
    limit: int = 100,
) -> dict[str, int]:
    """Read the partner-board page behind `source_url`, watched employers first.

    Same shape as `fetch_missing_descriptions`: never-attempted rows,
    stamped on every outcome, so an interrupted run costs nothing and a page
    that 404s is not picked again tomorrow. The one exception is 429/503 —
    "not now", not "not ever" — which becomes eligible again after
    `PARTNER_RETRY_AFTER_DAYS`. Concurrent runs claim disjoint batches
    (`SKIP LOCKED`).

    Order is the demand signal: postings of employers ANY workspace watches
    come first, because that is where a recruiter will press "Ansprechpartner
    finden". Only the ordering reads `hub_company_link`; nothing about which
    tenant watches what leaves this function.

    Every fetch — including a refusal by robots.txt or a skipped host — lands
    as one `hub_observations` row: the corpus's evidence of what was retrieved,
    when, and with what result.
    """
    import hashlib

    from app.domain.hub.adapters.partner_pages import (
        STATUS_ROBOTS,
        strip_control,
    )

    # Three small queries instead of one OR + CASE that no index can serve:
    # on prod each 20-ad batch seq-scanned the ads table and sorted ~134k due
    # rows (2026-11-16, ~10 GB a weekly run). Watched employers first (a few
    # companies, via the company index); then never-read ads, newest first —
    # exactly the partial index `ix_hub_posting_partner_due`, so the walk stops
    # at the batch size; then the few throttled pages due again. Predicates are
    # bare (`is_active`, not `IS true`) so the planner can match the index.
    now = dt.datetime.now(dt.UTC)
    never = and_(
        HubJobPosting.is_active,
        HubJobPosting.source_url.is_not(None),
        HubJobPosting.source_page_fetched_at.is_(None),
    )
    # The index predicate verbatim (`ix_hub_posting_partner_retry`), so even a
    # cached generic plan can use it; THROTTLED is pinned to it by a test.
    retry = and_(
        sql_text(PARTNER_RETRY),
        HubJobPosting.source_page_fetched_at < now - dt.timedelta(days=PARTNER_RETRY_AFTER_DAYS),
    )

    async def claim(where, n: int, taken: list) -> list:
        if n <= 0:
            return []
        stmt = select(HubJobPosting).where(where)
        if taken:
            stmt = stmt.where(HubJobPosting.id.not_in([r.id for r in taken]))
        return list(
            (
                await session.execute(
                    stmt.order_by(HubJobPosting.posted_at.desc().nulls_last())
                    .limit(n)
                    # The weekly job and the manual "partner pages" workflow may
                    # run at once. Without this both select the same rows and
                    # fetch every page twice. Rows are held until the batch
                    # commits; the other run takes the next ones. (A no-op on
                    # SQLite, which has one writer anyway.)
                    .with_for_update(skip_locked=True, of=HubJobPosting)
                )
            ).scalars()
        )

    rows: list = []
    names = await _watched_employer_names()
    if names:
        watched = HubJobPosting.hub_company_id.in_(
            select(HubCompany.id).where(HubCompany.normalized_name.in_(names))
        )
        rows += await claim(and_(watched, or_(never, retry)), limit, rows)
    rows += await claim(never, limit - len(rows), rows)
    rows += await claim(retry, limit - len(rows), rows)

    rules = await suppression.load(session)
    stored = failed = skipped = 0
    for row in rows:
        page = await fetcher.fetch(row.source_url)
        now = dt.datetime.now(dt.UTC)
        observation = HubObservation(
            source="partner_page",
            request_url=row.source_url[:1000],
            http_status=page.status if page.status >= 100 else None,
            robots_allowed=page.status != STATUS_ROBOTS,
            record_count=1 if page.text else 0,
            content_hash=(
                hashlib.sha256(page.text.encode()).hexdigest() if page.text else None
            ),
            fetched_at=now,
            note=strip_control(page.note)[:500] if page.note else None,
        )
        session.add(observation)
        await session.flush()
        row.source_page_fetched_at = now
        row.source_page_status = page.status
        if page.text:
            if row.payload is None:
                row.payload = HubPostingPayload()
            # Belt and braces: the fetcher already strips control characters,
            # but a NUL reaching Postgres fails the entire batch.
            row.payload.source_page_text = rules.redact(strip_control(page.text))
            row.payload.source_page_url = (page.final_url or row.source_url)[:1000]
            row.payload.source_page_observation_id = observation.id
            stored += 1
        elif page.status < 100:
            skipped += 1
        else:
            failed += 1
    await session.commit()
    logger.info(
        "partner pages: attempted=%d stored=%d failed=%d skipped=%d",
        len(rows), stored, failed, skipped,
    )
    return {"attempted": len(rows), "stored": stored, "failed": failed, "skipped": skipped}


async def partner_pages_progress(session: AsyncSession) -> dict[str, int]:
    """How many active postings have a partner page, and how many were read.

    Two index-only counts, one per half of the queue (`PARTNER_DUE`,
    `PARTNER_SEEN`); the total is their sum. Counting the total directly has
    no index and scanned the ads table (~790 MB a run, 2026-11-16)."""
    due = await session.scalar(
        select(func.count()).select_from(HubJobPosting).where(sql_text(PARTNER_DUE))
    )
    attempted, read = (
        await session.execute(
            select(func.count(), func.count().filter(HubJobPosting.source_page_status == 200))
            .select_from(HubJobPosting)
            .where(sql_text(PARTNER_SEEN))
        )
    ).one()
    return {
        "with_source_url": int(due or 0) + int(attempted or 0),
        "source_page_attempted": int(attempted or 0),
        "source_page_read": int(read or 0),
    }


async def descriptions_progress(session: AsyncSession) -> dict[str, int]:
    """How much of the active corpus is searchable by its text."""
    total = (
        await session.scalar(
            select(func.count(HubJobPosting.id)).where(
                HubJobPosting.is_active.is_(True)
            )
        )
    ) or 0
    with_text = (
        await session.scalar(
            select(func.count(HubJobPosting.id))
            .join(
                HubPostingPayload,
                HubPostingPayload.hub_job_posting_id == HubJobPosting.id,
            )
            .where(
                HubJobPosting.is_active.is_(True),
                HubPostingPayload.description.is_not(None),
            )
        )
    ) or 0
    attempted = (
        await session.scalar(
            select(func.count(HubJobPosting.id)).where(
                HubJobPosting.is_active.is_(True),
                HubJobPosting.description_fetched_at.is_not(None),
            )
        )
    ) or 0
    # Deliberately NOT called "attempted": `fetch_missing_descriptions` already
    # returns that name for the size of ONE batch, and the endpoint merges both
    # dicts. The collision silently replaced the batch count with a corpus-wide
    # total, which broke the caller's `attempted == 0` exhaustion check — the
    # loop could never end. One word, two meanings, is what caused the original
    # incident too.
    return {
        "active_postings": total,
        "with_description": with_text,
        "corpus_attempted": attempted,
        "remaining": max(total - attempted, 0),
    }


# --------------------------------------------------------------------------
# Corpus reads — shared, so no tenant filter
# --------------------------------------------------------------------------


def _paginate(stmt: Select, *, limit: int, offset: int) -> Select:
    return stmt.limit(limit).offset(offset)


# Every recruiter-facing read is about EMPLOYERS. Agencies (the agency finder's
# leads) live in the same tables and must stay invisible here — they are each
# customer's competitors. One predicate per table, applied on every read path;
# `tests/test_hub_segment.py` walks the routes to prove none forgot it.
def _employer_company():
    return HubCompany.kind == EMPLOYER


def _employer_posting():
    return HubJobPosting.segment == EMPLOYER


async def list_companies(
    session: AsyncSession,
    *,
    q: str | None = None,
    city: str | None = None,
    hiring_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> list[HubCompany]:
    """Corpus companies, most actively hiring first.

    That ordering is the point of the hub: a recruiter wants whoever has the most
    open roles right now, not an alphabetical register extract.
    """
    stmt = select(HubCompany).where(_employer_company())
    if q:
        needle = f"%{normalize_company_name(q) or q.lower()}%"
        stmt = stmt.where(
            or_(
                HubCompany.normalized_name.like(needle),
                func.lower(HubCompany.name).like(f"%{q.lower()}%"),
            )
        )
    if city:
        stmt = stmt.where(func.lower(HubCompany.city) == city.lower())
    if hiring_only:
        stmt = stmt.where(HubCompany.open_postings_count > 0)
    stmt = stmt.order_by(HubCompany.open_postings_count.desc(), HubCompany.name)
    rows = await session.execute(_paginate(stmt, limit=limit, offset=offset))
    return list(rows.scalars().all())


async def count_companies(session: AsyncSession) -> int:
    return (
        await session.scalar(select(func.count(HubCompany.id)).where(_employer_company()))
    ) or 0


async def get_company(
    session: AsyncSession, *, hub_company_id: uuid.UUID, kind: str = EMPLOYER
) -> HubCompany | None:
    """One corpus company of the given kind. An agency asked for through the
    employer path is simply not found — the caller answers 404."""
    return await session.scalar(
        select(HubCompany).where(HubCompany.id == hub_company_id, HubCompany.kind == kind)
    )


async def list_postings(
    session: AsyncSession,
    *,
    hub_company_id: uuid.UUID | None = None,
    q: str | None = None,
    city: str | None = None,
    source: str | None = None,
    active_only: bool = True,
    limit: int = 50,
    offset: int = 0,
    segment: str = EMPLOYER,
) -> list[HubJobPosting]:
    stmt = select(HubJobPosting).where(HubJobPosting.segment == segment)
    if hub_company_id is not None:
        stmt = stmt.where(HubJobPosting.hub_company_id == hub_company_id)
    if q:
        stmt = stmt.where(func.lower(HubJobPosting.title).like(f"%{q.lower()}%"))
    if city:
        stmt = stmt.where(func.lower(HubJobPosting.city) == city.lower())
    if source:
        stmt = stmt.where(HubJobPosting.source == source)
    if active_only:
        stmt = stmt.where(HubJobPosting.is_active.is_(True))
    stmt = stmt.order_by(
        HubJobPosting.posted_at.desc().nulls_last(), HubJobPosting.title
    )
    rows = await session.execute(_paginate(stmt, limit=limit, offset=offset))
    return list(rows.scalars().all())


async def list_observations(
    session: AsyncSession, *, limit: int = 50
) -> list[HubObservation]:
    """The evidence ledger the corpus was built from, newest fetch first."""
    rows = await session.execute(
        select(HubObservation).order_by(HubObservation.fetched_at.desc()).limit(limit)
    )
    return list(rows.scalars().all())


#: Corpus-wide counts, recomputed at most every 10 minutes. Counting distinct
#: VACANCIES over ~600k ads sorts to disk (measured 2.6 s and 54 MB of temp on
#: 600k rows, against 31 ms for counting ads); on every Markt load that is IO
#: the database does not have. The corpus changes nightly, not per minute.
CORPUS_CACHE_SECONDS = 600
_corpus_cache: dict[str, tuple[float, object]] = {}


async def _cached(name: str, compute):
    hit = _corpus_cache.get(name)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    value = await compute()
    _corpus_cache[name] = (time.monotonic() + CORPUS_CACHE_SECONDS, value)
    return value


async def corpus_stats(session: AsyncSession) -> dict:
    """Corpus-wide aggregates (see `_corpus_stats`): the weekly job's stored
    numbers, live only while none are stored. Cached."""
    return await _cached("stats", lambda: _stored_or_live(session, "stats", _corpus_stats))


async def corpus_facets(session: AsyncSession) -> dict:
    """Filter options with counts (see `_corpus_facets`): stored by the weekly
    job, live only while none are stored. Cached."""
    return await _cached("facets", lambda: _stored_or_live(session, "facets", _corpus_facets))


async def _stored_or_live(session: AsyncSession, name: str, compute) -> dict:
    """The stored snapshot, or — on a fresh deploy with none yet — the live
    numbers. Never writes: presentation reads, the weekly job refreshes."""
    row = await session.get(HubCorpusSnapshot, name)
    if row is not None:
        return dict(row.payload)
    value = await compute(session)
    if name == "stats":
        value["snapshot_at"] = None
    return value


#: The weekly refresh's own statement_timeout. The database's 2 minutes guard
#: requests; this is one machine-only job a week, at the end of hours of writes
#: (run 50468879674: the region facet cancelled three times in a row).
_SNAPSHOT_BUDGET_MS = 600_000


async def _snapshot_time_limit(session: AsyncSession) -> None:
    """Raise statement_timeout for this transaction only (SET LOCAL ends at the
    refresh's commit). Postgres only — SQLite has no statement timeout."""
    if session.bind.dialect.name == "postgresql":
        await session.execute(sql_text(f"SET LOCAL statement_timeout = '{_SNAPSHOT_BUDGET_MS}ms'"))


async def refresh_corpus_snapshots(session: AsyncSession) -> dict:
    """Recompute Markt's totals and filter counts and store them, replacing the
    previous ones. Machine-only, called at the end of the weekly jobs."""
    await _snapshot_time_limit(session)
    computed_at = dt.datetime.now(dt.UTC)
    stats = await _corpus_stats(session)
    facets = await _corpus_facets(session)
    # JSON: the one datetime goes in as ISO text; the response model parses it.
    last = stats["last_ingest_at"]
    stats = {**stats, "last_ingest_at": last.isoformat() if last else None,
             "snapshot_at": computed_at.isoformat()}
    for name, payload in (("stats", stats), ("facets", facets)):
        row = await session.get(HubCorpusSnapshot, name)
        if row is None:
            session.add(HubCorpusSnapshot(name=name, payload=payload, computed_at=computed_at))
        else:
            row.payload, row.computed_at = payload, computed_at
    await session.commit()
    _corpus_cache.clear()
    return {"computed_at": computed_at.isoformat(), "open_postings": stats["open_postings"]}


async def _corpus_stats(session: AsyncSession) -> dict:
    """Corpus-wide aggregates, counted in the DATABASE.

    The screen used to derive these from whatever page it had loaded, so a
    500-row page reported "500 Unternehmen" against a corpus of 13,851. A number
    that describes the page while claiming to describe the corpus is worse than
    no number.
    """
    postings_active = select(vacancy_count()).where(
        HubJobPosting.is_active.is_(True), _employer_posting()
    )
    return {
        "companies": (
            await session.scalar(select(func.count(HubCompany.id)).where(_employer_company()))
        ) or 0,
        # Distinct EMPLOYERS, collapsing the one-row-per-site fragmentation that
        # `name_place` identity produces (Netto has a row per store postcode).
        "employers": (
            await session.scalar(
                select(func.count(func.distinct(HubCompany.normalized_name))).where(
                    _employer_company()
                )
            )
        ) or 0,
        "hiring": (
            await session.scalar(
                select(func.count(HubCompany.id)).where(
                    HubCompany.open_postings_count > 0, _employer_company()
                )
            )
        ) or 0,
        "open_postings": (await session.scalar(postings_active)) or 0,
        "cities": (
            await session.scalar(
                select(func.count(func.distinct(HubCompany.city))).where(
                    HubCompany.city.is_not(None), _employer_company()
                )
            )
        ) or 0,
        # How much of the corpus rests on the weakest identity rung.
        # Rows whose NAME looks like a person's — sole traders. Counted so the
        # GDPR exposure of a shared corpus is a number on screen, not a footnote.
        "suspected_personal_data": (
            await session.scalar(
                select(func.count(HubCompany.id)).where(
                    HubCompany.suspected_natural_person.is_(True), _employer_company()
                )
            )
        ) or 0,
        "unverified_identity": (
            await session.scalar(
                select(func.count(HubCompany.id)).where(
                    HubCompany.resolution_basis == "name_place", _employer_company()
                )
            )
        ) or 0,
        "sources": (
            await session.scalar(
                select(func.count(func.distinct(HubCompany.source))).where(
                    _employer_company()
                )
            )
        ) or 0,
        "last_ingest_at": await session.scalar(
            select(func.max(HubObservation.fetched_at))
        ),
    }


async def _corpus_facets(session: AsyncSession) -> dict:
    """Filter options with counts, derived from the corpus itself.

    Not a hardcoded taxonomy: the options are what the corpus actually holds, so
    a Berufsfeld appears only once postings carrying it have been ingested. That
    keeps the UI from offering filters that return nothing.
    """
    regions = await session.execute(
        vacancy_counts_by(
            HubJobPosting.region,
            HubJobPosting.is_active.is_(True),
            HubJobPosting.region.is_not(None),
            _employer_posting(),
        )
    )
    fields = await session.execute(
        vacancy_counts_by(
            HubJobPosting.berufsfeld,
            HubJobPosting.is_active.is_(True),
            HubJobPosting.berufsfeld.is_not(None),
            _employer_posting(),
        )
    )
    tech = await session.scalar(
        select(vacancy_count()).where(
            HubJobPosting.is_active.is_(True), HubJobPosting.job_family == "tech", _employer_posting()
        )
    )
    # Older ads not labelled yet (the nightly backfill's queue): the screen
    # says the tech count is still growing instead of presenting it as whole.
    pending = await session.scalar(select(func.count(HubJobPosting.id)).where(sql_text(UNCLASSIFIED)))
    return {
        "regions": [{"value": v, "count": c} for v, c in regions.all()],
        "berufsfelder": [{"value": v, "count": c} for v, c in fields.all()],
        "families": [{"value": "tech", "count": int(tech or 0)}],
        "families_pending": int(pending or 0),
        # ELI-54: who has a headcount, and whether the filter is offered.
        "headcount": await headcount.coverage(session),
    }


# Strongest identity first — used to label a rolled-up employer by the best
# evidence any of its sites carries.
_BASIS_RANK = {"vat": 0, "register": 1, "domain": 2, "name_place": 3}


# Ad-text matching, served by the trigram index on hub_posting_payload
# (migration 0018).
#
# Matching the ad TEXT is the behaviour we want (see `_term_matches`), but
# `lower(description) LIKE '%term%'` cannot use an index, and the nightly pass
# has now filled 90,450 descriptions averaging 2.4 KB into a 518 MB table.
# `search_employers` evaluates the predicate three times per request, so one
# search measured 107.8s against a database whose `statement_timeout` is 120s —
# i.e. it fails on the deployed instance and merely crawls locally.
#
# Excluding the column takes the same search to 9.7s. The cost is real: only 5%
# of TypeScript roles and 33% of Java roles name the stack in their TITLE, so
# most keyword hits are lost until this is turned back on.
#
# The fix is migration 0016 (pg_trgm GIN indexes on these exact expressions),
# which makes the full predicate fast without changing what it matches. After
# running it, set this to True and delete this comment.
SEARCH_AD_TEXT = True


def _companies_matching(term: str):
    """Company ids whose OWN fields carry the term.

    Split out so the predicate can be referenced from a posting-side filter as
    a membership test. Every branch here is single-table, so the trigram
    indexes serve it: the planner reports a BitmapOr over the three company
    indexes at a cost of ~97 for the whole subquery.
    """
    needle = f"%{term}%"
    return select(HubCompany.id).where(
        _employer_company(),
        or_(
            func.lower(HubCompany.name).like(needle),
            func.lower(HubCompany.city).like(needle),
            HubCompany.normalized_name.like(
                f"%{normalize_company_name(term) or term}%"
            ),
        )
    )


def _term_matches(
    term: str,
    name_hit_ids: list | None = None,
    description_ids: list | None = None,
):
    """One search word, matched against everything a posting can be found by.

    Includes the ad TEXT, so once descriptions are stored a search reaches the
    requirements rather than only the headline — which is where a stack is
    actually named: measured, only 5% of TypeScript roles and 33% of Java roles
    carry the term in their title. Gated on `SEARCH_AD_TEXT` while the corpus
    has no index to serve it.

    A hit on the COMPANY counts too, so searching "Netto" still reports Netto's
    whole vacancy count rather than only ads with "Netto" in the title. That
    company hit is expressed as MEMBERSHIP rather than as another arm of the
    OR, and the distinction is the difference between a search that answers and
    one that gets killed.

    An OR reaching across two tables cannot be pushed down to either table's
    index: the planner has to join first and filter afterwards. With
    `lower(hub_companies.name)` sitting in this OR, EXPLAIN showed a hash join
    of all 154,367 postings against all 81,540 companies with the whole
    predicate as a Join Filter — sequential scans of both tables, no index used,
    ~122s and cancelled by statement_timeout. Every arm below names
    `hub_job_postings` alone, so ix_hub_posting_title_trgm and
    ix_hub_posting_occupation_trgm can finally serve it.
    """
    needle = f"%{term}%"
    fields = [
        func.lower(HubJobPosting.title).like(needle),
        func.lower(HubJobPosting.occupation).like(needle),
    ]
    if SEARCH_AD_TEXT and description_ids:
        # A literal id list, NOT a subquery. The subquery version reached across
        # tables from inside the OR and cost a full sequential scan; see
        # `_description_hits`. Empty or None means the arm is dropped: nothing
        # matched, or the term is too common for its ad-text hits to mean
        # anything.
        fields.append(HubJobPosting.id.in_(description_ids))
    # The company arm is added ONLY when some company actually matched by name,
    # and as a literal id list rather than a correlated subquery. When nothing
    # matched — the common case; "embedded" matches no company name — the arm
    # disappears and what remains is pure hub_job_postings, which the bitmap
    # scan answers in 0.5ms. Leaving an always-present subquery here is what
    # cost 111s: the planner cannot see it is empty, so it abandons the bitmap
    # scan and walks the table.
    if name_hit_ids:
        fields.append(HubJobPosting.hub_company_id.in_(name_hit_ids))
    return or_(*fields)



def _snippet(text: str | None, terms: list[str], width: int = 150) -> str | None:
    """The fragment of ad text that made this posting match.

    Ad-text search broke the screen's own rule. `MarktScreen` puts it well: an
    employer in a result list without its matching roles is an assertion; with
    them it is evidence. Once a term can match the BODY, the role title stops
    carrying that evidence — "Cloud Engineer Spezialist:in" under a TypeScript
    search looks like a bug until you can see the words that matched.

    Returned only when the term is absent from title and occupation, i.e. only
    when the match would otherwise be unexplained. A snippet under a role whose
    title already says "TypeScript" is noise.
    """
    if not text or not terms:
        return None
    low = text.lower()
    found = [(t, low.find(t)) for t in terms if low.find(t) >= 0]
    if not found:
        return None
    # Centre on the window that covers the MOST query terms, not on the earliest
    # match. Searching "typescript entwickler" against a Deutsche Bahn ad, the
    # earliest hit was "Entwickler:in" in a sentence about career paths — true,
    # but it explains nothing. The window naming both words is the evidence.
    def coverage(pos: int) -> tuple[int, int]:
        window = low[max(0, pos - width // 3) : pos + width]
        return (sum(t in window for t in terms), -pos)

    at = max((pos for _, pos in found), key=coverage)
    start = max(0, at - width // 3)
    end = min(len(text), at + width)
    # Trim to whitespace so the fragment does not begin or end mid-word.
    if start > 0:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < at else start
    if end < len(text):
        space = text.rfind(" ", at, end)
        end = space if space > at else end
    # The source ships ad text with markdown emphasis and HTML entities
    # ("**TypeScript**", "&#160;"). Harmless in a stored blob, but a snippet is
    # read by a human, so it gets unescaped and stripped of the markers.
    fragment = html.unescape(text[start:end]).replace("**", "")
    fragment = " ".join(fragment.split())
    return f"{'…' if start > 0 else ''}{fragment}{'…' if end < len(text) else ''}"



def _role_relevance(terms: list[str]):
    """How strongly one posting answers the query. Deterministic, no model.

    Ordering by role COUNT made the biggest employer the best answer, which is
    backwards for a search: a discounter with five loosely-matching ads outranked
    the company with one exact one. Measured on "typescript entwickler", the top
    hit was an employer whose roles mention TypeScript in passing, while
    "Web-Engineer (React / TypeScript)" sat far below.

    Where a term appears is the signal:

      4  the title contains EVERY term        "Fullstack TypeScript Developer"
      3  the title contains SOME term          "Webentwickler ..." for two terms
      2  only the occupation label does        "Softwareentwickler/in"
      1  only the ad body does                 "...Grundkenntnisse in TypeScript"

    A title is written to name the job; a body mentions everything the job
    touches. That difference is exactly the precision problem the snippets
    exposed — a business analyst needing conversational TypeScript scored the
    same as a TypeScript engineer.

    This is the deterministic half of layer 4 (CLAUDE.md §2.2). An LLM re-rank
    belongs ON TOP of this, within the set already filtered, never instead of it.
    """
    if not terms:
        return literal(1)
    title = [func.lower(HubJobPosting.title).like(f"%{t}%") for t in terms]
    occupation = [func.lower(HubJobPosting.occupation).like(f"%{t}%") for t in terms]
    return case(
        (and_(*title), 4),
        (or_(*title), 3),
        (or_(*occupation), 2),
        else_=1,
    )




#: Above this many hits a term is doing its job and is never second-guessed.
#: Measured on the live corpus: "strasse" has 204 hits of its own and "neue"
#: 950, so both stay as typed, while "muenchen" has 2 and "koeln" 2.
_WEAK_TERM_HITS = 25
#: And the other spelling has to be properly better, not merely bigger. When
#: the typed term reaches nothing at all, any spelling that reaches something
#: is already an improvement, which `max(1, …)` expresses.
_STRONG_FACTOR = 10
#: Counting stops here. The question is "a handful or plenty", and counting
#: 3,122 Münchner rows to learn "plenty" costs more than the answer is worth.
_HIT_CAP = 200


async def _term_hits(session: AsyncSession, term: str) -> int:
    """Roughly how much of the corpus a word reaches. Capped, indexed, cheap.

    Both arms are `lower(col) LIKE` on the expressions migration 0016 indexed
    with pg_trgm, and both stop at `_HIT_CAP`, so this is a bounded bitmap
    probe — affordable for every term of every search, which is what lets the
    rewrite below stay evidence rather than a guess.
    """
    needle = f"%{term}%"
    titles = (
        select(literal(1))
        .where(
            HubJobPosting.is_active.is_(True),
            _employer_posting(),
            func.lower(HubJobPosting.title).like(needle),
        )
        .limit(_HIT_CAP)
        .subquery()
    )
    names = (
        select(literal(1))
        .where(
            _employer_company(),
            or_(
                func.lower(HubCompany.name).like(needle),
                func.lower(HubCompany.city).like(needle),
            ),
        )
        .limit(_HIT_CAP)
        .subquery()
    )
    return int(
        (await session.scalar(select(func.count()).select_from(titles))) or 0
    ) + int((await session.scalar(select(func.count()).select_from(names))) or 0)


async def _nearest_known_word(session: AsyncSession, term: str) -> str | None:
    """The corpus's own spelling of a term that matched nothing at all.

    Postgres only: `word_similarity` and its `<<%` operator come from pg_trgm,
    and the GIN indexes from migration 0016 serve the operator, so this is a
    bounded index lookup rather than a scan of 360,126 titles. On SQLite — what
    CI runs — there is no such operator and no suggestion; the umlaut half of
    the rewrite is dialect-independent and is what the regression test pins.

    Titles first, company names second: a misspelt role is the common case,
    and the role word is the one that changes an answer.
    """
    if session.bind is None or session.bind.dialect.name != "postgresql":
        return None
    for column, own_kind in (
        (HubJobPosting.title, _employer_posting()),
        (HubCompany.name, _employer_company()),
    ):
        folded = func.lower(column)
        rows = await session.execute(
            # `term <<% text` is pg_trgm's "is this word a close match for some
            # word inside that text", and the GIN indexes from migration 0016
            # serve it with the column on the right — which is why the term is
            # a literal on the left rather than the other way round.
            select(column)
            .where(literal(term).op("<<%")(folded), own_kind)
            .order_by(func.word_similarity(literal(term), folded).desc())
            .limit(20)
        )
        hit = closest_word(term, [r for (r,) in rows if r])
        if hit:
            return hit
    return None


async def _better_spelling(session: AsyncSession, term: str) -> str | None:
    """The word the corpus knows, when the typed one reaches almost nothing.

    Two different failures, two different remedies:

    * **The other umlaut convention.** "muenchen" is not a typo, it is how a
      German writes München when the keyboard fights back — and it reaches 2
      rows against 3,122. Taken only when the typed term is weak AND the other
      spelling is an order of magnitude stronger, which is what keeps
      "strasse" (204 hits of its own) and "neue" (950, whose variant "nü" would
      drag in every Nürnberg employer) as typed.
    * **A genuine typo.** "pflegefachkaft" is not quite nothing — two of the
      360,126 ads carry the same slip — so "reaches nothing" was the wrong
      test for it. Weak is the test, and the neighbour has to clear the same
      order-of-magnitude bar the umlaut variants do.
    """
    hits = await _term_hits(session, term)
    if hits > _WEAK_TERM_HITS:
        return None
    best: tuple[int, str] | None = None
    for variant in umlaut_variants(term):
        if len(variant) < 4:
            continue  # "neue" → "nü": two characters cannot be a word
        count = await _term_hits(session, variant)
        if count >= max(1, hits * _STRONG_FACTOR) and (
            best is None or count > best[0]
        ):
            best = (count, variant)
    if best:
        return best[1]
    near = await _nearest_known_word(session, term)
    if near and await _term_hits(session, near) >= max(1, hits * _STRONG_FACTOR):
        return near
    return None


async def _resolve_terms(
    session: AsyncSession, terms: list[str]
) -> tuple[list[str], list[dict]]:
    """Replace terms the corpus cannot answer with the ones it can.

    Returns the terms to search with and what was changed, so the caller can
    say so. A term that is working is never touched — guessing at a word that
    already answers is how a search starts answering a question nobody asked.
    """
    resolved: list[str] = []
    corrections: list[dict] = []
    for term in terms:
        alternative = None if len(term) < 4 else await _better_spelling(session, term)
        if alternative:
            corrections.append({"from": term, "to": alternative})
            resolved.append(alternative)
        else:
            resolved.append(term)
    return resolved, corrections


#: Re-exported so the router depends on the domain, not on a helper module.
query_may_be_misspelt = has_other_spelling


async def resolve_query(
    session: AsyncSession, q: str | None
) -> tuple[str | None, list[dict]]:
    """The query the corpus can answer, plus what had to change to get there.

    Deliberately NOT called from inside `search_employers`. A search that
    quietly rewrites its own input cannot be asked for the literal one, and the
    reader is never told why their word came back different. The router calls
    this only after a thin answer, declares the substitution, and offers the
    verbatim search — see `_THIN_RESULT`.
    """
    terms = [t for t in (q or "").lower().split() if t]
    if not terms:
        return q, []
    resolved, corrections = await _resolve_terms(session, terms)
    return (" ".join(resolved) if corrections else q), corrections


async def _search_candidates(
    session: AsyncSession,
    *,
    q: str | None,
    city: str | None,
    regions: list[str] | None,
    berufsfelder: list[str] | None,
    families: list[str] | None = None,
    exclude_agencies: bool = False,
    sizes: list[str] | None = None,
    employees: list[str] | None = None,
    employees_unknown: bool = False,
    tenant_id: uuid.UUID | None = None,
):
    """Which employers the query matches, and the pieces built along the way.

    Extracted so the search and its TOTAL cannot drift: two copies of "what
    counts as a candidate" would eventually disagree, and the count would then
    promise a page that does not exist.

    Returns the candidate id select, the parsed terms, the per-term company-name
    hits, the per-term ad-text hits, and the posting-side filters.
    """
    candidates = select(HubCompany.id).where(_employer_company())

    # EVERY word must match SOMEWHERE — the query is a set of terms, not a
    # phrase. Matching `%python entwickler%` literally required the two words to
    # be adjacent in that order, so "Pflegefachkraft als Praxisanleitung" was
    # invisible to a search for "pflegefachkraft praxisanleitung". Measured on
    # the corpus: that one query lost 5 of 5 real matches.
    terms = [t for t in (q or "").lower().split() if t]

    # Resolve the company-name side FIRST, one cheap indexed query per term, so
    # the posting predicate below stays single-table. See `_term_matches`.
    name_hits: dict[str, list] = {}
    description_hits: dict[str, list | None] = {}
    for term in terms:
        name_hits[term] = list(
            (await session.execute(_companies_matching(term))).scalars().all()
        )
        if SEARCH_AD_TEXT:
            description_hits[term] = await _description_hits(session, term)

    if terms:
        by_company = select(HubCompany.id).where(
            _employer_company(),
            *[
                or_(
                    func.lower(HubCompany.name).like(f"%{term}%"),
                    func.lower(HubCompany.city).like(f"%{term}%"),
                    HubCompany.normalized_name.like(
                        f"%{normalize_company_name(term) or term}%"
                    ),
                )
                for term in terms
            ]
        )
        # A company also qualifies when one of its postings satisfies every
        # term — matching per POSTING, not across the whole employer, so
        # "python entwickler" does not hit a company that has a Python role and
        # a separate unrelated Entwickler role.
        # No join to HubCompany: `_term_matches` carries the company side as a
        # subquery, and joining here would reintroduce the cross-table filter
        # that made this unservable by any index.
        by_role = select(HubJobPosting.hub_company_id).where(
            HubJobPosting.is_active.is_(True),
            _employer_posting(),
            *[
                _term_matches(term, name_hits[term], description_hits.get(term))
                for term in terms
            ],
        )
        candidates = candidates.where(
            or_(HubCompany.id.in_(by_company), HubCompany.id.in_(by_role))
        )

    if city and city.strip():
        candidates = candidates.where(
            func.lower(HubCompany.city).like(f"%{city.strip().lower()}%")
        )

    # Structured filters run against POSTINGS, so an employer qualifies through
    # a matching role rather than through its head-office address.
    posting_filters = []
    if regions:
        posting_filters.append(HubJobPosting.region.in_(regions))
    if berufsfelder:
        posting_filters.append(HubJobPosting.berufsfeld.in_(berufsfelder))
    if families:
        posting_filters.append(HubJobPosting.job_family.in_(families))
    if posting_filters:
        candidates = candidates.where(
            HubCompany.id.in_(
                select(HubJobPosting.hub_company_id).where(
                    HubJobPosting.is_active.is_(True), _employer_posting(), *posting_filters
                )
            )
        )

    if exclude_agencies:
        # A stored verdict (`HubCompany.staffing_name`), not a name scan —
        # unless this workspace corrected it for a site it linked (ELI-79,
        # `companies.is_agency`; never written to the shared row).
        from app.domain.companies.agency import not_an_agency

        candidates = candidates.where(not_an_agency(tenant_id))

    if sizes:
        candidates = candidates.where(_employer_sized(candidates, sizes))

    # ELI-54 headcount. An employer is sized when ANY of its sites is; a range
    # matches every bucket it overlaps (`headcount.bucket_predicate`).
    if employees:
        candidates = candidates.where(
            HubCompany.normalized_name.in_(headcount.sized_names(employees))
        )
    if employees_unknown:
        candidates = candidates.where(
            HubCompany.normalized_name.not_in(headcount.sized_names())
        )

    return candidates, terms, name_hits, description_hits, posting_filters


#: ELI-27 "Unternehmensgröße". The corpus has no headcount, so size is the
#: employer's open ads in the corpus, all its sites together — labelled "offene
#: Stellen" in the UI, never "Mitarbeiter". Inclusive bounds; None = open-ended.
SIZE_BUCKETS: dict[str, tuple[int, int | None]] = {
    "s": (1, 4),
    "m": (5, 19),
    "l": (20, 99),
    "xl": (100, None),
}


def _employer_sized(candidates: Select, sizes: list[str]):
    """Employers (by `normalized_name`) whose open ads fall in a bucket.

    Summed over ALL the employer's sites, not just the matched ones: a city
    filter must not shrink a chain to its one branch there. Bounded to the
    names already in the candidate set, so the sum never walks the corpus.
    `open_postings_count` is maintained at ingest and by liveness.
    """
    total = func.sum(HubCompany.open_postings_count)
    ranges = [
        total >= lo if hi is None else total.between(lo, hi)
        for lo, hi in (SIZE_BUCKETS[s] for s in sizes)
    ]
    names = select(HubCompany.normalized_name).where(HubCompany.id.in_(candidates))
    sized = (
        select(HubCompany.normalized_name)
        .where(_employer_company(), HubCompany.normalized_name.in_(names))
        .group_by(HubCompany.normalized_name)
        .having(or_(*ranges))
    )
    return HubCompany.normalized_name.in_(sized)


#: How many ad-text hits a term may have before its description arm is dropped.
#: Roughly 10% of the ~211,000 active ads: a word in more than one ad in ten is
#: not a discriminator in prose — "erfahrung" is in 38% of them, "und" in 71%.
#: Deliberately an absolute number rather than a share of a live count, so the
#: cutoff does not need a second query to know itself; it is a cliff, not a
#: measurement. Past it the arm is DROPPED rather than resolved: fetching 150,000
#: ids costs seconds and then matches nearly everything, making the search both
#: slower AND less useful. Title and occupation still apply, so the term is never
#: ignored — only its weakest evidence is.
_AD_TEXT_HIT_CAP = 21_000
#: Terms a real count found over the cap, with when that verdict expires.
#: Over the cap the ad-text arm is dropped, so re-matching only re-pays for a
#: result that is thrown away — 1.3 s for "sap" on production (2026-11-03).
#: In-process and for a day: the corpus only grows overnight, and a term this
#: common does not fall back under 21,000 in a night. Postgres's own estimate
#: cannot replace the count — it said 48 rows for terms with 3,560–14,015.
_TOO_COMMON: dict[str, float] = {}
_TOO_COMMON_TTL_SECONDS = 24 * 3600
#: The ad-text match may take this long, then the search goes on without it.
#: Production, 2026-11-04: "sap" took 14.5 s of a 17.7 s search — the 2.8 GB
#: ad-text table does not fit the 512 MB cache (24% heap hit rate), so the
#: match reads long texts from disk. Past the budget the term is treated as
#: too common for the day: titles, occupations and names still answer.
_AD_TEXT_BUDGET_MS = 500
_TIMEOUT_MEMORY_SECONDS = 15 * 60


class AdTextTimeout(Exception):
    """The ad-text match exceeded `_AD_TEXT_BUDGET_MS`."""


async def _run_ad_text_match(session: AsyncSession, stmt) -> list:
    """Run the match under the time budget, in a savepoint so a cancelled
    statement does not poison the request's transaction. Postgres only —
    SQLite has no statement timeout and test corpora are tiny."""
    if session.bind.dialect.name != "postgresql":
        return list((await session.execute(stmt)).scalars().all())
    from sqlalchemy import text as sql
    from sqlalchemy.exc import DBAPIError

    previous = (await session.execute(sql("SHOW statement_timeout"))).scalar()
    savepoint = await session.begin_nested()
    try:
        await session.execute(sql(f"SET LOCAL statement_timeout = '{_AD_TEXT_BUDGET_MS}ms'"))
        ids = list((await session.execute(stmt)).scalars().all())
    except DBAPIError as exc:
        await savepoint.rollback()  # also undoes the SET LOCAL
        if "statement timeout" in str(exc).lower() or "canceling statement" in str(exc).lower():
            raise AdTextTimeout() from exc
        raise
    # SET LOCAL outlives a released savepoint; put the caller's limit back.
    await session.execute(sql("SELECT set_config('statement_timeout', :v, true)"), {"v": previous})
    await savepoint.commit()
    return ids


async def _description_hits(session: AsyncSession, term: str) -> list | None:
    """Postings whose ad TEXT contains the term, as concrete ids.

    Resolved up front rather than left as a subquery inside the OR, for exactly
    the reason the company arm is: `p.id IN (select ... from hub_posting_payload)`
    reaches across tables, so the planner abandons the bitmap scan and walks
    every posting. EXPLAIN on "sap": a sequential scan over 211,004 rows to keep
    7,419, with the payload lookup as a SubPlan — 2.62s, against 0.99s for the
    same answer with the ids resolved first.

    Returns None when the term is too common to be worth matching on (see
    `_AD_TEXT_HIT_CAP`); the caller then omits the arm entirely. The LIMIT is
    cap + 1 so one row past the cliff is enough to know we are past it — the
    150,479 rows holding "und" are never fetched.
    """
    # Memoised on the session — one request. The result page and its total
    # both ask, and the match is the expensive half of a search: 1.29–1.40 s
    # for "sap" on production (2026-11-03), paid twice before this.
    memo: dict = session.info.setdefault("hub_description_hits", {})
    if term in memo:
        return memo[term]
    if _TOO_COMMON.get(term, 0.0) > time.monotonic():
        memo[term] = None
        return None
    try:
        ids = await _run_ad_text_match(
            session,
            select(HubPostingPayload.hub_job_posting_id)
            .where(func.lower(HubPostingPayload.description).like(f"%{term}%"))
            .limit(_AD_TEXT_HIT_CAP + 1),
        )
    except AdTextTimeout:
        logger.info("ad-text match for %r over %d ms budget — skipped", term, _AD_TEXT_BUDGET_MS)
        # Short memory: a timeout may be a cold cache, not a common term —
        # measured 2026-11-04, "zerspanungsmechaniker" (2,308 ads) timed out
        # too. Retry after a while rather than lose its ad text for a day.
        _TOO_COMMON[term] = time.monotonic() + _TIMEOUT_MEMORY_SECONDS
        memo[term] = None
        return None
    if len(ids) > _AD_TEXT_HIT_CAP:
        _TOO_COMMON[term] = time.monotonic() + _TOO_COMMON_TTL_SECONDS
        memo[term] = None
    else:
        memo[term] = ids
    return memo[term]


def _role_match(
    terms: list[str],
    name_hits: dict,
    posting_filters: list,
    description_hits: dict | None = None,
) -> list:
    """What counts as a matching role. ONE definition.

    The headline count, the evidence list, the relevance score and the total all
    read from this. When the number and the roles under it were built from
    different predicates, a search for "Embedded" showed "2 Rollen" above a
    single Embedded role — a count that disagrees with the evidence beneath it is
    worse than no count.
    """
    hits = description_hits or {}
    match: list = [HubJobPosting.is_active.is_(True), _employer_posting(), *posting_filters]
    match.extend(
        _term_matches(term, name_hits[term], hits.get(term)) for term in terms
    )
    return match


def _keyset(cursor: str | None, terms: list[str], roles):
    """Continue after a previous page, without OFFSET.

    `OFFSET n` re-runs the whole GROUP BY and discards n rows, so page six costs
    what page one did plus the waste — on a corpus this size that is seconds per
    page, paid again on every page. A keyset asks "what comes after this point"
    and stays flat however deep the reader goes.

    The sort is (relevance DESC, roles DESC, name ASC): mixed directions, so a
    row-value comparison will not express it and the three cases are spelled out.
    And because relevance and roles are AGGREGATES, this belongs in HAVING —
    in WHERE the columns do not exist yet.
    """
    if not cursor:
        return []
    position = _decode_cursor(cursor)
    if position is None:
        return []
    rel, role_count, name = position
    relevance = func.max(_role_relevance(terms))
    return [
        or_(
            relevance < rel,
            and_(relevance == rel, roles < role_count),
            and_(
                relevance == rel,
                roles == role_count,
                HubCompany.normalized_name > name,
            ),
        )
    ]


def encode_cursor(hit: dict) -> str:
    """Opaque position in the result order: (relevance, open_roles, name)."""
    raw = json.dumps(
        [hit["relevance"], hit["open_roles"], hit["normalized_name"]],
        separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[int, int, str] | None:
    """None for anything unreadable — a bad cursor restarts, never 500s."""
    try:
        rel, roles, name = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return int(rel), int(roles), str(name)
    except Exception:
        return None


async def search_employers(
    session: AsyncSession,
    *,
    q: str | None = None,
    city: str | None = None,
    regions: list[str] | None = None,
    berufsfelder: list[str] | None = None,
    families: list[str] | None = None,
    min_roles: int = 0,
    limit: int = 40,
    roles_per_employer: int = 6,
    cursor: str | None = None,
    min_relevance: int = 1,
    exclude_agencies: bool = False,
    sizes: list[str] | None = None,
    employees: list[str] | None = None,
    tenant_id: uuid.UUID | None = None,
) -> list[dict]:
    """Search the corpus and return EMPLOYERS, not company rows.

    Two deliberate departures from the old listing:

    * **Rolled up by identity.** `name_place` gives one row per site, so a
      discounter with 200 branches produced 200 rows and buried every specialist
      employer beneath it. Grouping by `normalized_name` turns that into
      "Netto — 203 Standorte, 1,240 offene Rollen", which is one useful BD row
      instead of 203 useless ones.
    * **Matched on ROLES as well as names.** A recruiter asks "who is hiring
      embedded engineers near Stuttgart", so a company qualifies when its
      postings match, and the matching postings come back with it — the answer
      has to show its own evidence.

    Searchable text today is company name, city, posting title and occupation.
    Posting descriptions are not stored (the source's search endpoint does not
    return them), so this is keyword matching, not semantic retrieval.

    `regions` and `berufsfelder` are OR-within, AND-across: several Bundesländer
    widen the area, a Berufsfeld narrows within it. Both filter on POSTING
    fields, so an employer qualifies when a matching role does — a nationwide
    chain is not excluded from "Bayern" because its head office sits elsewhere.
    """
    (
        candidates,
        terms,
        name_hits,
        description_hits,
        posting_filters,
    ) = await _search_candidates(
        session, q=q, city=city, regions=regions, berufsfelder=berufsfelder, families=families,
        exclude_agencies=exclude_agencies, sizes=sizes, employees=employees, tenant_id=tenant_id,
    )

    # ONE predicate for what counts as a matching role, used for both the
    # headline number and the evidence list below. Previously the number was
    # SUM(open_postings_count) — every active posting at the employer — while
    # the list was filtered, so a search for "Embedded" showed "2 Rollen" above
    # a single Embedded role. A count that disagrees with the evidence under it
    # is worse than no count; sharing the predicate makes them agree by
    # construction rather than by remembering to update both.
    role_match = _role_match(terms, name_hits, posting_filters, description_hits)

    # Vacancies, not ads (`vacancy.py`): one role relayed by three boards or
    # seen on two sources is one. The evidence list below dedupes the same way.
    roles = vacancy_count()
    grouped = await session.execute(
        select(
            HubCompany.normalized_name,
            # DISTINCT: the join multiplies a company row by its postings.
            func.count(func.distinct(HubCompany.id)).label("sites"),
            roles.label("roles"),
            # Shortest name is the least cluttered of the variants a source
            # emits ("Netto Marken-Discount Stiftung & Co. KG" vs the same plus
            # a branch suffix).
            func.min(HubCompany.name).label("name"),
            # The employer is as relevant as its BEST role. Summing would let
            # volume win again by another route, which is the thing being fixed.
            func.max(_role_relevance(terms)).label("relevance"),
        )
        # OUTER join with the predicate in the ON clause: an employer that
        # matched by name but has no matching role still appears, honestly
        # showing 0, instead of vanishing from its own search.
        .outerjoin(
            HubJobPosting,
            and_(HubJobPosting.hub_company_id == HubCompany.id, *role_match),
        )
        .where(HubCompany.id.in_(candidates))
        .group_by(HubCompany.normalized_name)
        .having(
            roles >= min_roles,
            # "Only where the title says it." For a broad term the tail is
            # mostly incidental mentions — "sap" matches an ad that lists it
            # among nice-to-haves — and narrowing beats paging through them.
            func.max(_role_relevance(terms)) >= min_relevance,
            *_keyset(cursor, terms, roles),
        )
        # Relevance first, volume only as a tie-break: among employers whose
        # titles name the role, more open roles is genuinely the better lead.
        .order_by(
            func.max(_role_relevance(terms)).desc(),
            roles.desc(),
            func.min(HubCompany.name),
        )
        .limit(limit)
    )
    groups = grouped.all()
    if not groups:
        return []

    names = [row.normalized_name for row in groups]

    # Sites per employer: cities, and the strongest identity any site carries.
    site_rows = await session.execute(
        select(
            HubCompany.id,
            HubCompany.normalized_name,
            HubCompany.city,
            HubCompany.resolution_basis,
            HubCompany.website_domain,
            HubCompany.employees_min,
            HubCompany.employees_max,
            HubCompany.employees_source,
            HubCompany.employees_source_ref,
            HubCompany.employees_evidence,
            HubCompany.employees_as_of,
        ).where(HubCompany.normalized_name.in_(names), _employer_company())
    )
    cities: dict[str, list[str]] = {}
    basis: dict[str, str] = {}
    domains: dict[str, str] = {}
    ids: dict[str, list[uuid.UUID]] = {}
    sizes_by: dict[str, dict] = {}
    for row in site_rows.all():
        ids.setdefault(row.normalized_name, []).append(row.id)
        # ELI-54: the newest dated size any site carries, with its evidence —
        # with a headcount filter, of the sites it matched.
        if row.employees_min is not None and (
            not employees
            or any(headcount.overlaps(row.employees_min, row.employees_max, b) for b in employees)
        ):
            seen = sizes_by.get(row.normalized_name)
            as_of = headcount.as_utc(row.employees_as_of)
            if seen is None or (as_of or headcount.OLDEST) > (seen["as_of"] or headcount.OLDEST):
                sizes_by[row.normalized_name] = {
                    "min": row.employees_min,
                    "max": row.employees_max,
                    "source": row.employees_source,
                    "source_ref": row.employees_source_ref,
                    "evidence": row.employees_evidence,
                    "as_of": as_of,
                }
        if row.city:
            bucket = cities.setdefault(row.normalized_name, [])
            if row.city not in bucket:
                bucket.append(row.city)
        current = basis.get(row.normalized_name)
        if current is None or _BASIS_RANK.get(
            row.resolution_basis, 9
        ) < _BASIS_RANK.get(current, 9):
            basis[row.normalized_name] = row.resolution_basis
        if row.website_domain and row.normalized_name not in domains:
            domains[row.normalized_name] = row.website_domain

    # The roles that justify each hit. Filtered by the same query, so the result
    # shows why the employer matched rather than an arbitrary sample.
    # Numbered PER EMPLOYER, not globally. A flat `LIMIT limit * 40` spent its
    # budget on whoever came first: searching "pflegefachkraft", Alloheim's 144
    # matching roles exhausted it and employers further down arrived with no
    # roles at all — an entry in the result list carrying none of the evidence
    # the list exists to show. The window makes the cost limit x
    # roles_per_employer regardless of how lopsided the corpus is.
    # One row per VACANCY first — the best-matching, newest copy — so the list
    # agrees with the vacancy count above it. Then the per-employer numbering.
    vacancy = func.coalesce(HubJobPosting.vacancy_key, cast(HubJobPosting.id, String))
    one_per_vacancy = (
        select(
            HubJobPosting.id.label("posting_id"),
            HubCompany.normalized_name.label("employer"),
            _role_relevance(terms).label("relevance"),
            HubJobPosting.posted_at.label("posted_at"),
            func.row_number()
            .over(
                partition_by=vacancy,
                order_by=(_role_relevance(terms).desc(), HubJobPosting.posted_at.desc().nulls_last(),
                          HubJobPosting.id),
            )
            .label("copy"),
            # Copies of this vacancy that match the query — counted here, in
            # the rows already being read, not by a second pass over the table.
            func.count().over(partition_by=vacancy).label("copies"),
        )
        .join(HubCompany, HubJobPosting.hub_company_id == HubCompany.id)
        .where(HubCompany.normalized_name.in_(names), _employer_company(), *role_match)
        .subquery()
    )
    ranked_roles = (
        select(
            one_per_vacancy.c.posting_id,
            one_per_vacancy.c.employer,
            one_per_vacancy.c.copies,
            func.row_number()
            .over(
                partition_by=one_per_vacancy.c.employer,
                # Relevance FIRST, then recency. The employer's score is the max
                # over its roles, so ordering the evidence by date alone showed
                # a rel=4 employer beneath a role that does not demonstrate 4 —
                # "citema systems, rel=4, HF-Entwicklungsingenieur" for a Python
                # search, where the Python role existed but sat further down.
                # The row that earned the score is the row worth showing first.
                order_by=(
                    one_per_vacancy.c.relevance.desc(),
                    one_per_vacancy.c.posted_at.desc().nulls_last(),
                ),
            )
            .label("rn"),
        )
        # The SAME predicate that produced the count above (inside the
        # subquery), keeping one copy per vacancy.
        .where(one_per_vacancy.c.copy == 1)
        .subquery()
    )
    role_stmt = (
        select(HubJobPosting, ranked_roles.c.employer, ranked_roles.c.copies)
        .join(ranked_roles, ranked_roles.c.posting_id == HubJobPosting.id)
        .where(ranked_roles.c.rn <= roles_per_employer)
        .order_by(ranked_roles.c.employer, ranked_roles.c.rn)
    )
    matched: dict[str, list[HubJobPosting]] = {}
    for posting, name, copies in (await session.execute(role_stmt)).all():
        posting.copies = int(copies or 1)
        bucket = matched.setdefault(name, [])
        if len(bucket) < roles_per_employer:
            # Transient, set for the search response only: it is a property of
            # THIS query, not of the posting, so it is not a column.
            headline = f"{posting.title or ''} {posting.occupation or ''}".lower()
            # Explain the terms the headline does NOT already account for.
            # "Webentwickler Portalloesungen" answers "entwickler" but says
            # nothing about "typescript", and suppressing the snippet because
            # ONE term matched left exactly that half unexplained.
            unexplained = [t for t in terms if t not in headline]
            posting.match_snippet = (
                _snippet(posting.description, unexplained) if unexplained else None
            )
            bucket.append(posting)

    return [
        {
            "normalized_name": row.normalized_name,
            "name": row.name,
            "sites": row.sites,
            "open_roles": int(row.roles or 0),
            "relevance": int(row.relevance or 1),
            "cities": cities.get(row.normalized_name, [])[:6],
            "city_count": len(cities.get(row.normalized_name, [])),
            "resolution_basis": basis.get(row.normalized_name, "name_place"),
            "website_domain": domains.get(row.normalized_name),
            "hub_company_ids": ids.get(row.normalized_name, []),
            "headcount": sizes_by.get(row.normalized_name),
            "matching_roles": matched.get(row.normalized_name, []),
        }
        for row in groups
    ]


async def count_employers(
    session: AsyncSession,
    *,
    q: str | None = None,
    city: str | None = None,
    regions: list[str] | None = None,
    berufsfelder: list[str] | None = None,
    families: list[str] | None = None,
    min_relevance: int = 1,
    exclude_agencies: bool = False,
    sizes: list[str] | None = None,
    employees: list[str] | None = None,
    employees_unknown: bool = False,
    tenant_id: uuid.UUID | None = None,
) -> int:
    """How many employers the query matches in total.

    Counts DISTINCT employers over the same candidate set the search uses, so
    "312 Unternehmen · stärkste 40 gezeigt" is honest rather than a guess. It
    deliberately does not join postings: the roll-up and its role counts are the
    expensive half, and a total does not need them.
    """
    (
        candidates,
        terms,
        name_hits,
        description_hits,
        posting_filters,
    ) = await _search_candidates(
        session, q=q, city=city, regions=regions, berufsfelder=berufsfelder, families=families,
        exclude_agencies=exclude_agencies, sizes=sizes, employees=employees,
        employees_unknown=employees_unknown, tenant_id=tenant_id,
    )
    if min_relevance <= 1:
        # Nothing is excluded, so the cheap shape is also the correct one.
        total = await session.scalar(
            select(func.count(func.distinct(HubCompany.normalized_name))).where(
                HubCompany.id.in_(candidates)
            )
        )
        return int(total or 0)

    # Filtered: relevance only exists after the roll-up, so the count has to pay
    # for the same grouping the search does. Approximating here would let the
    # header promise pages that do not exist, which is worse than no header.
    role_match = _role_match(terms, name_hits, posting_filters, description_hits)
    grouped = (
        select(HubCompany.normalized_name)
        .outerjoin(
            HubJobPosting,
            and_(HubJobPosting.hub_company_id == HubCompany.id, *role_match),
        )
        .where(HubCompany.id.in_(candidates))
        .group_by(HubCompany.normalized_name)
        .having(func.max(_role_relevance(terms)) >= min_relevance)
        .subquery()
    )
    total = await session.scalar(select(func.count()).select_from(grouped))
    return int(total or 0)


# --------------------------------------------------------------------------
# Tenant overlay — this is where tenant_id (and the JWT) actually matter
# --------------------------------------------------------------------------


async def track_company(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    hub_company_id: uuid.UUID,
    relationship: str = "watching",
    note: str | None = None,
) -> HubCompanyLink:
    """Record (or update) this tenant's interest in a corpus company.

    Tracking asserts nothing about the system-of-record, so it leaves no receipt.
    Adoption — pointing ``company_id`` at one of the tenant's own CRM rows — is
    the crossing that does, and it goes through the verification gate.
    """
    link = await session.scalar(
        select(HubCompanyLink).where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id == hub_company_id,
        )
    )
    if link is None:
        link = HubCompanyLink(
            tenant_id=tenant_id,
            hub_company_id=hub_company_id,
            relationship=relationship,
            note=note,
        )
        session.add(link)
    else:
        link.relationship = relationship
        if note is not None:
            link.note = note
    await session.commit()
    await session.refresh(link)
    return link


class AlreadyAdopted(Exception):
    """This corpus company is already one of the tenant's own."""


async def adopt_company(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    hub_company_id: uuid.UUID,
    actor: str | None = None,
    manager: dict | None = None,
    kind: str = EMPLOYER,
    as_prospect: bool = True,
) -> tuple[Company, HubCompanyLink, object | None]:
    """Take a corpus company into this tenant's system-of-record.

    THE crossing. Everything before it is observation of the outside world:
    shared, re-crawlable, asserting nothing about anyone's record. This is the
    moment a public fact becomes a tenant's own row, and per CLAUDE.md §2.6 that
    is exactly where a receipt is owed — not at ingest, which would put a million
    market observations into the audit ledger, and not at tracking, which asserts
    nothing.

    So the write goes through `verify_and_commit` rather than around it, with
    the corpus row as the evidence and a postcondition that re-reads the record
    afterwards: the same discipline as `documents/gate.py` — propose, check
    against real state, persist, then prove the row landed.

    `manager` is optional and separate. A company with no contact is not yet
    workable for a recruiter, so capturing one here saves a round trip — but the
    person is usually unknown at adopt time, and inventing a placeholder would
    put an unsourced natural person into the record. Absent means absent.
    """

    # A contact this workspace erased (GDPR Art. 17) is not brought back by
    # adopting the ad that names them: the company is adopted, the person is
    # not. Checked BEFORE any write, so a missing suppression key refuses the
    # whole adoption rather than leaving it half done.
    if manager and (manager.get("full_name") or "").strip():
        from app.domain.erasure import service as erasure

        try:
            await erasure.guard_readd(
                session, tenant_id=tenant_id, email=manager.get("email"), override=False
            )
        except erasure.Suppressed:
            manager = None
    if manager is not None:
        # And by direct phone / surname at this employer (ELI-22): an ad
        # contact rarely carries the e-mail the line above can check.
        from app.domain.erasure import service as erasure

        corpus_name = await session.scalar(select(HubCompany.name).where(HubCompany.id == hub_company_id))
        guard = await erasure.person_guard(session, tenant_id)
        full = (manager.get("full_name") or "").strip()
        if guard.blocks(
            company_name=corpus_name, surname=manager.get("last_name") or full,
            phone=manager.get("phone"), email=manager.get("email"),
        ):
            manager = None
    from app.domain.managers.models import Manager

    hub_company = await get_company(session, hub_company_id=hub_company_id, kind=kind)
    if hub_company is None:
        raise ValueError(f"no corpus company {hub_company_id}")

    link = await session.scalar(
        select(HubCompanyLink).where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id == hub_company_id,
        )
    )
    if link is not None and link.company_id is not None:
        raise AlreadyAdopted(str(link.company_id))
    # One employer, one company: adopted at ANY of its sites counts. Leads adopt
    # the ad's site, the Markt card its first site — without this the second
    # crossing made a second company of the same name (review of #236).
    sites = await _sibling_company_ids(session, normalized_name=hub_company.normalized_name, kind=kind)
    elsewhere = await session.scalar(
        select(HubCompanyLink.company_id)
        .where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id.in_(sites),
            HubCompanyLink.company_id.is_not(None),
        )
        .order_by(HubCompanyLink.created_at)
        .limit(1)
    )
    if elsewhere is not None:
        raise AlreadyAdopted(str(elsewhere))

    company = Company(
        tenant_id=tenant_id,
        name=hub_company.name,
        domain=hub_company.website_domain,
        location=hub_company.city,
        # Adopting makes an observed employer one of the workspace's own
        # records — a Lead (prospect), not a client. Being picked from the
        # market never makes a company a client — that is a separate, explicit
        # step (ELI-22, ELI-36). `as_prospect=False` is kept for a caller that
        # knows better.
        is_client=not as_prospect,
        source=f"hub:{hub_company.source}",
    )
    session.add(company)
    await session.flush()

    if link is None:
        link = HubCompanyLink(
            tenant_id=tenant_id,
            hub_company_id=hub_company_id,
            relationship="prospect" if as_prospect else "client",
        )
        session.add(link)
    link.company_id = company.id
    link.relationship = "prospect" if as_prospect else "client"
    await session.flush()

    async def _prove_it_landed(_session: AsyncSession, _change) -> None:
        """Re-query the record and prove the crossing happened.

        A receipt that says a row was written, written before anyone looked, is
        the failure mode the gate exists to prevent.
        """
        landed = await _session.scalar(
            select(Company).where(
                Company.id == company.id, Company.tenant_id == tenant_id
            )
        )
        if landed is None:
            raise RuntimeError("adoption did not land in companies")

    await verification.verify_and_commit(
        session,
        change=ProposedChange(
            tenant_id=tenant_id,
            entity_type="company",
            entity_id=company.id,
            field="hub_company_id",
            proposed_value=str(hub_company_id),
            # The corpus row IS the evidence, and it came from a public source.
            source=ConfidenceSource.PUBLIC_WEB,
            source_detail=(
                f"hub_companies/{hub_company_id} · {hub_company.source} · "
                f"resolved by {hub_company.resolution_basis}"
            ),
            confidence=1.0,
        ),
        agent="recruiter_adopt_company",
        apply_hook=_prove_it_landed,
        actor=actor,
    )

    created_manager = None
    if manager and (manager.get("full_name") or "").strip():
        created_manager = Manager(
            tenant_id=tenant_id,
            company_id=company.id,
            full_name=manager["full_name"].strip(),
            role_title=manager.get("role_title"),
            email=manager.get("email"),
            phone=manager.get("phone"),
            source=manager.get("source") or ConfidenceSource.SELF_REPORTED.value,
            source_detail=manager.get("source_detail"),
        )
        # ELI-23: a contact from the ad starts as a bus-dev contact.
        from app.domain.managers.service import stage_for

        created_manager.stage = stage_for(created_manager.source)
        session.add(created_manager)

    await session.commit()
    await session.refresh(company)
    await session.refresh(link)
    if created_manager is not None:
        await session.refresh(created_manager)
    return company, link, created_manager


async def untrack_company(
    session: AsyncSession, *, tenant_id: uuid.UUID, hub_company_id: uuid.UUID
) -> bool:
    link = await session.scalar(
        select(HubCompanyLink).where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id == hub_company_id,
        )
    )
    if link is None:
        return False
    await session.delete(link)
    await session.commit()
    return True


async def list_links(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    relationship: str | None = None,
    limit: int = 200,
) -> list[HubCompanyLink]:
    stmt = select(HubCompanyLink).where(HubCompanyLink.tenant_id == tenant_id)
    if relationship:
        stmt = stmt.where(HubCompanyLink.relationship == relationship)
    rows = await session.execute(stmt.limit(limit))
    return list(rows.scalars().all())


async def tracked_company_ids(
    session: AsyncSession, *, tenant_id: uuid.UUID
) -> set[uuid.UUID]:
    """Corpus company ids this tenant has an overlay row for.

    Lets a corpus listing be annotated with the tenant's own view in one extra
    query, without pushing tenant_id back into the shared tables.
    """
    rows = await session.execute(
        select(HubCompanyLink.hub_company_id).where(
            HubCompanyLink.tenant_id == tenant_id
        )
    )
    return set(rows.scalars().all())


# --------------------------------------------------------------------------
# Workspace — watched employers and the people their ads name
# --------------------------------------------------------------------------

#: A partner page that answered 429/503 ("not now") is tried again after this
#: many days instead of never; every other outcome is final.
PARTNER_RETRY_AFTER_DAYS = 7

#: Ads read per employer when looking for contacts. Newest first, so a large
#: employer (Deutsche Bahn: 185 sites) answers with its current contacts
#: rather than timing out on its history.
CONTACT_POSTINGS_LIMIT = 300
#: Evidence rows kept per person. The count says how often; a handful of
#: quotes is enough to judge whether the parser read the ad right.
CONTACT_EVIDENCE_LIMIT = 5
#: How many unnamed phone numbers / e-mails the company card lists (ELI-25).
CONTACT_UNNAMED_LIMIT = 12


def _reach_key(kind: str, value: str) -> str:
    """One number or address however an ad formats it: digits for a phone,
    lower case for an e-mail."""
    return f"{kind}:{re.sub(r'[^0-9+]', '', value).lstrip('+') if kind == 'phone' else value.lower()}"



async def workspace_company(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    hub_company_id: uuid.UUID,
    normalized_name: str,
    actor: str | None = None,
) -> uuid.UUID:
    """This workspace's company for an employer (ELI-22): the one adopted at
    any of its sites, else this site adopted as a PROSPECT (receipted).

    Commits when it adopts. A concurrent adoption (double click, two tabs, a
    lead and a call at once) is absorbed by re-reading the link — callers must
    not hold loaded rows across this call (a rollback expires them).
    """
    from sqlalchemy.exc import IntegrityError

    async def held() -> uuid.UUID | None:
        sites = await _sibling_company_ids(session, normalized_name=normalized_name)
        return await session.scalar(
            select(HubCompanyLink.company_id)
            .where(
                HubCompanyLink.tenant_id == tenant_id,
                HubCompanyLink.hub_company_id.in_(sites or [hub_company_id]),
                HubCompanyLink.company_id.is_not(None),
            )
            .order_by(HubCompanyLink.created_at)
            .limit(1)
        )

    found = await held()
    if found is not None:
        return found
    try:
        company, _link, _manager = await adopt_company(
            session, tenant_id=tenant_id, hub_company_id=hub_company_id, actor=actor, as_prospect=True
        )
        return company.id
    except (AlreadyAdopted, IntegrityError):
        await session.rollback()
        found = await held()
        if found is None:
            raise
        return found


async def adopt_postings(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    posting_ids: list[uuid.UUID],
    actor: str | None = None,
) -> list[dict]:
    """Take public ads into this workspace as LEAD jobs (ELI-22).

    Per ad: the employer is reused if this workspace already holds it at any of
    its sites, else adopted as a PROSPECT (`adopt_company` — the receipted
    crossing); then a `lead` job is created, linked to the ad by
    `external_source='hub'` / `external_id` (unique per workspace, migration
    0020), so the same ad never lands twice. A lead is business development,
    not a mandate (`JobStatus.LEAD`).

    Each lead is committed as it is made, so a failure later in the selection
    never leaves an adopted employer without the lead it was adopted for. A
    concurrent request (double click, two tabs) is absorbed: an employer
    adopted meanwhile is reused, an ad taken meanwhile is reported as existing.

    A private recruiter's ad is skipped: the agency is not the hiring employer.
    The ad's salary is NOT copied: it has no period (hourly / monthly /
    yearly) and the band is a hard matching filter.
    """
    from sqlalchemy.exc import IntegrityError

    from app.domain.common.enums import JobStatus
    from app.domain.jobs.models import Job

    async def existing_job(posting_id: uuid.UUID):
        return await session.scalar(
            select(Job).where(
                Job.tenant_id == tenant_id,
                Job.external_source == "hub",
                Job.external_id == str(posting_id),
            )
        )

    results: list[dict] = []
    for posting_id in dict.fromkeys(posting_ids):
        skipped = {"posting_id": posting_id, "created": False, "job_id": None, "company_id": None}
        posting = await session.get(HubJobPosting, posting_id)
        if posting is None:
            results.append({**skipped, "skipped": "not_found"})
            continue
        hub_company = await session.get(HubCompany, posting.hub_company_id)
        if hub_company is None or hub_company.kind != EMPLOYER:
            results.append({**skipped, "skipped": "agency"})
            continue

        # Plain values before anything can commit or roll back: a rollback
        # (absorbing a concurrent request) expires every loaded row, and an
        # expired attribute read here would be IO outside the event loop.
        title = posting.title[:200]
        location = posting.city or posting.location_text or None
        hub_company_id, normalized_name = hub_company.id, hub_company.normalized_name

        found = await existing_job(posting_id)
        if found is None:
            company_id = await workspace_company(
                session, tenant_id=tenant_id, hub_company_id=hub_company_id,
                normalized_name=normalized_name, actor=actor,
            )
            job = Job(
                tenant_id=tenant_id,
                title=title,
                client_company_id=company_id,
                location=location,
                status=JobStatus.LEAD.value,
                external_source="hub",
                external_id=str(posting_id),
            )
            session.add(job)
            job_id = job.id = job.id or uuid.uuid4()
            try:
                await session.commit()
            except IntegrityError:
                # Taken by a concurrent request: the unique external identity.
                await session.rollback()
                found = await existing_job(posting_id)
                if found is None:
                    raise
            else:
                results.append({
                    "posting_id": posting_id, "created": True, "job_id": job_id,
                    "company_id": company_id, "skipped": None,
                })
                continue
        results.append({
            "posting_id": posting_id, "created": False, "job_id": found.id,
            "company_id": found.client_company_id, "skipped": None,
        })
    return results


async def _sibling_company_ids(
    session: AsyncSession, *, normalized_name: str, kind: str = EMPLOYER
) -> list[uuid.UUID]:
    """Every corpus row of one employer — one row per site under `name_place`.

    Same kind only: an agency row that shares a client's name is not a site."""
    rows = await session.execute(
        select(HubCompany.id).where(
            HubCompany.normalized_name == normalized_name, HubCompany.kind == kind
        )
    )
    return list(rows.scalars().all())


async def company_contacts(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    hub_company_id: uuid.UUID,
    kind: str = EMPLOYER,
    company_ids: list[uuid.UUID] | None = None,
) -> dict | None:
    """The people an employer's public ads name as contacts, with evidence.

    `company_ids` overrides the sites read: the agency finder folds an
    agency's branches by `agency_rank.group_key`, which differs from the
    normalized-name siblings used for employers.

    Reads ad texts already in the corpus — no fetch, so this is a presentation
    read under ARCHITECTURE.md RULE 1, and RULE 2 allows a person as a public
    source published them. Nothing is written: a contact reaches the record
    only when a recruiter adopts it into `managers`.

    Covers every site of the employer, active ads first: a contact named in a
    closed ad is still the person who hired for that team last month.
    """
    from app.domain.hub.contacts import (
        company_mailboxes,
        extract_contacts,
        person_key,
        unnamed_reach,
    )
    from app.domain.hub.schemas import source_detail_url
    from app.domain.managers.models import Manager

    anchor = await get_company(session, hub_company_id=hub_company_id, kind=kind)
    if anchor is None:
        return None
    ids = company_ids or await _sibling_company_ids(
        session, normalized_name=anchor.normalized_name, kind=kind
    )
    rules = await suppression.load(session)

    rows = (
        await session.execute(
            select(
                HubJobPosting,
                HubPostingPayload.description,
                HubPostingPayload.source_page_text,
                HubPostingPayload.source_page_url,
            )
            .outerjoin(
                HubPostingPayload,
                HubPostingPayload.hub_job_posting_id == HubJobPosting.id,
            )
            .where(HubJobPosting.hub_company_id.in_(ids))
            .order_by(
                HubJobPosting.is_active.desc(),
                HubJobPosting.posted_at.desc().nulls_last(),
            )
            .limit(CONTACT_POSTINGS_LIMIT)
        )
    ).all()

    people: dict[str, dict] = {}
    mailboxes: dict[str, int] = {}
    # ELI-25 safety net: phone numbers and e-mails no recognised person claims.
    unnamed: dict[str, dict] = {}
    with_text = 0
    for posting, description, page_text, page_url in rows:
        # Two public texts per posting: the BA ad ("Anzeige") and, when the
        # nightly job has read it, the partner-board page ("Quelle"). The same
        # person named in both is one mention per text, merged below.
        texts = [
            (
                "anzeige",
                description,
                source_detail_url(posting.source, posting.external_id) or posting.source_url,
            ),
            ("quelle", page_text, page_url or posting.source_url),
        ]
        # Backstop: a text stored before a suppression and missed by its
        # clean-up still never names the person.
        texts = [(origin, rules.redact(text), url) for origin, text, url in texts if text]
        if not texts:
            continue
        with_text += 1
        seen_here: set[str] = set()
        mentions = []
        for origin, text, url in texts:
            for email in company_mailboxes(text):
                mailboxes[email] = mailboxes.get(email, 0) + 1
            for reach in unnamed_reach(text):
                key = _reach_key(reach.kind, reach.value)
                entry = unnamed.get(key)
                if entry is None:
                    unnamed[key] = {
                        "kind": reach.kind,
                        "value": reach.value,
                        "phone_kind": reach.phone_kind,
                        "mention_count": 1,
                        "quote": reach.quote,
                        "url": url,
                        "posting_title": posting.title,
                    }
                else:
                    entry["mention_count"] += 1
            for mention in extract_contacts(text):
                mentions.append((origin, url, mention))
        for origin, url, mention in mentions:
            key = person_key(mention.first_name, mention.last_name)
            # One posting counts once per person, whichever text named them.
            first_in_posting = key not in seen_here
            seen_here.add(key)
            evidence = {
                "posting_id": posting.id,
                "posting_title": posting.title,
                "origin": origin,
                "url": url,
                "posted_at": posting.posted_at,
                "is_active": posting.is_active,
                "quote": mention.quote,
            }
            person = people.get(key)
            if person is None:
                people[key] = {
                    "key": key,
                    "full_name": mention.full_name,
                    "salutation": mention.salutation,
                    "first_name": mention.first_name,
                    "last_name": mention.last_name,
                    "role_title": mention.role_title,
                    "email": mention.email,
                    "phone": mention.phone,
                    "phone_kind": mention.phone_kind,
                    "mobile": mention.mobile,
                    "mention_count": 1,
                    "evidence": [evidence],
                    "manager_id": None,
                    "found_by": "rules",
                }
                continue
            if first_in_posting:
                person["mention_count"] += 1
            if len(person["evidence"]) < CONTACT_EVIDENCE_LIMIT:
                person["evidence"].append(evidence)
            # Rows arrive newest first, so the first value seen is the current
            # one; later ads only fill what it left empty. "Frau Weber" in one
            # ad and "Jutta Weber" in the next become Jutta Weber.
            if person["first_name"] is None and mention.first_name:
                person["first_name"] = mention.first_name
                person["full_name"] = mention.full_name
            for field in ("salutation", "role_title", "email", "phone", "mobile"):
                if person[field] is None and getattr(mention, field):
                    person[field] = getattr(mention, field)
                    if field == "phone":
                        person["phone_kind"] = mention.phone_kind

    # ELI-25: people the nightly model pass found where the rules named
    # nobody — stored, because a model is not called on a page load. Each
    # passed the deterministic checks (`hub/contact_model.ground`).
    from app.domain.hub.models import HubAdContact

    by_posting = {posting.id: (posting, page_url) for posting, _, _, page_url in rows}
    if by_posting:
        found = (
            await session.execute(
                select(HubAdContact).where(
                    HubAdContact.hub_job_posting_id.in_(list(by_posting)),
                    HubAdContact.found_by == "model",
                )
            )
        ).scalars()
        counted: set[tuple[str, uuid.UUID]] = set()
        for c in found:
            if rules.names(c.first_name, c.last_name):
                continue
            posting, page_url = by_posting[c.hub_job_posting_id]
            origin = "quelle" if c.text_source == "page" else "anzeige"
            url = (
                (page_url or posting.source_url)
                if origin == "quelle"
                else source_detail_url(posting.source, posting.external_id) or posting.source_url
            )
            evidence = {
                "posting_id": posting.id,
                "posting_title": posting.title,
                "origin": origin,
                "url": url,
                "posted_at": posting.posted_at,
                "is_active": posting.is_active,
                "quote": c.quote,
            }
            key = person_key(c.first_name, c.last_name)
            person = people.get(key)
            if person is None:
                people[key] = {
                    "key": key,
                    "full_name": c.full_name,
                    "salutation": c.salutation,
                    "first_name": c.first_name,
                    "last_name": c.last_name,
                    "role_title": c.role_title,
                    "email": c.email,
                    "phone": c.phone,
                    "phone_kind": c.phone_kind,
                    "mobile": c.mobile,
                    "mention_count": 1,
                    "evidence": [evidence],
                    "manager_id": None,
                    "found_by": "model",
                }
                counted.add((key, posting.id))
                continue
            if (key, posting.id) not in counted:
                counted.add((key, posting.id))
                person["mention_count"] += 1
            if len(person["evidence"]) < CONTACT_EVIDENCE_LIMIT:
                person["evidence"].append(evidence)
            for field in ("first_name", "salutation", "role_title", "email", "phone", "mobile"):
                if person[field] is None and getattr(c, field):
                    person[field] = getattr(c, field)

    # This workspace's own view: adopted company, and who it already holds.
    link = await session.scalar(
        select(HubCompanyLink).where(
            HubCompanyLink.tenant_id == tenant_id,
            HubCompanyLink.hub_company_id.in_(ids),
            HubCompanyLink.company_id.is_not(None),
        )
    )
    company_id = link.company_id if link else None
    if company_id is not None and people:
        managers = (
            await session.execute(
                select(Manager).where(
                    Manager.tenant_id == tenant_id, Manager.company_id == company_id
                )
            )
        ).scalars()
        held = {
            person_key(m.first_name, m.last_name or m.full_name.split()[-1]): m
            for m in managers
        }
        for key, person in people.items():
            m = held.get(key)
            person["manager_id"] = m.id if m else None
            # ELI-60: shown as "Kein Interesse" — not offered to take again.
            nat = m.no_interest_at if m else None
            person["no_interest_at"] = nat.replace(tzinfo=dt.UTC) if nat is not None and nat.tzinfo is None else nat
            person["removed_reason"] = m.removed_reason if m else None

    contacts = sorted(
        people.values(),
        key=lambda p: (-p["mention_count"], p["last_name"].lower()),
    )
    # A value one ad leaves unnamed may be a named person's in another ad.
    claimed = {_reach_key("phone", n) for p in contacts for n in (p["phone"], p.get("mobile")) if n} | {
        _reach_key("email", p["email"]) for p in contacts if p["email"]
    }
    unnamed_list = sorted(
        (u for k, u in unnamed.items() if k not in claimed),
        key=lambda u: (-u["mention_count"], u["kind"] != "phone", u["value"]),
    )
    # ELI-30, last fallback: the employer's own Impressum — the anchor site's
    # check first, else any sibling's.
    from app.domain.hub.employer_sites import switchboards

    boards = await switchboards(session, ids) if kind == EMPLOYER else {}
    switchboard = boards.get(anchor.id) or next(iter(boards.values()), None)
    return {
        "hub_company_id": anchor.id,
        "company_name": anchor.name,
        "company_id": company_id,
        "contacts": contacts,
        "mailboxes": [
            {"email": email, "mention_count": count}
            for email, count in sorted(mailboxes.items(), key=lambda kv: -kv[1])
        ],
        "unnamed": unnamed_list[:CONTACT_UNNAMED_LIMIT],
        "switchboard": switchboard,
        "postings_scanned": len(rows),
        "postings_with_text": with_text,
    }
