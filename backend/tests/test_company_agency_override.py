"""ELI-79: "Ist keine Personalberatung" — a workspace corrects Markt's flag.

Markt marks an employer as a staffing firm by its NAME, once, at ingest
(`hub_companies.staffing_name`). That row is the SHARED corpus: one
workspace's correction must not change what another sees, so it is never
written there. It lives on the workspace's own company
(`companies.is_agency`, NULL = follow Markt) and applies to the Markt sites
linked to that company (`hub_company_link`). What must hold:

  * "Personalberatungen ausblenden" shows a flagged employer the workspace
    said is none, and hides an unflagged one it said is one — for that
    workspace only;
  * NULL follows the corpus flag;
  * the "+ Lead" prefill's `is_agency` says the same;
  * the switch on the company page records a receipt naming the person,
    and never touches `hub_companies`;
  * a merge carries the override where the kept company has none.
"""

from __future__ import annotations

import datetime as dt
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.companies import merge
from app.domain.companies.models import Company
from app.domain.hub import service as hub
from app.domain.hub.adapters.base import FetchResult, SourcedCompany, SourcedPosting
from app.domain.hub.models import HubCompany, HubCompanyLink, HubJobPosting
from app.domain.hub.schemas import source_detail_url
from app.domain.verification.models import Receipt

DEFAULT = settings.default_tenant_id
OTHER = uuid.uuid4()
API = settings.api_v1_prefix

AGENCY = "Muster Personalberatung GmbH"  # flagged by the name rule
EMPLOYER = "Klinikum Musterstadt gGmbH"  # not flagged


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _result(employer: str, n: int = 2) -> FetchResult:
    now = dt.datetime.now(dt.UTC)
    slug = employer.split()[0].lower()
    return FetchResult(
        source="bundesagentur", request_url="https://example.test/feed", fetched_at=now,
        http_status=200, robots_allowed=True, total_available=n, content_hash=None,
        postings=[
            SourcedPosting(
                external_id=f"{slug}:{i}", title=f"Pflegefachkraft {i}",
                company=SourcedCompany(name=employer, postal_code="10115", city="Berlin", country="DEUTSCHLAND"),
                postal_code="10115", city="Berlin", country="DEUTSCHLAND", raw={},
            )
            for i in range(n)
        ],
    )


async def _seed() -> dict:
    async with SessionLocal() as s:
        for i, result in enumerate((_result(AGENCY), _result(EMPLOYER))):
            await hub.merge_fetch(s, result=result, key=f"k{i}")
    async with SessionLocal() as s:
        sites = {h.name: h for h in (await s.scalars(select(HubCompany))).all()}
    assert sites[AGENCY].staffing_name is True and sites[EMPLOYER].staffing_name is False
    return {"agency_site": sites[AGENCY].id, "employer_site": sites[EMPLOYER].id}


async def _own(name: str, hub_id: uuid.UUID, *, is_agency: bool | None, tenant: uuid.UUID = DEFAULT) -> uuid.UUID:
    async with SessionLocal() as s:
        company = Company(tenant_id=tenant, name=name, location="Berlin", is_agency=is_agency)
        s.add(company)
        await s.flush()
        s.add(HubCompanyLink(tenant_id=tenant, hub_company_id=hub_id, company_id=company.id, relationship="prospect"))
        await s.commit()
        return company.id


async def _visible(tenant: uuid.UUID | None) -> tuple[set[str], int]:
    async with SessionLocal() as s:
        hits = await hub.search_employers(s, q="pflegefachkraft", exclude_agencies=True, tenant_id=tenant)
        total = await hub.count_employers(s, q="pflegefachkraft", exclude_agencies=True, tenant_id=tenant)
    return {h["name"] for h in hits}, total


# --- Markt ---------------------------------------------------------------------


async def test_not_an_agency_shows_a_flagged_employer_for_this_workspace_only() -> None:
    ids = await _seed()
    await _own(AGENCY, ids["agency_site"], is_agency=False)
    assert await _visible(DEFAULT) == ({AGENCY, EMPLOYER}, 2)
    assert await _visible(OTHER) == ({EMPLOYER}, 1)
    assert await _visible(None) == ({EMPLOYER}, 1)


async def test_an_agency_hides_an_unflagged_employer_for_this_workspace_only() -> None:
    ids = await _seed()
    await _own(EMPLOYER, ids["employer_site"], is_agency=True)
    assert await _visible(DEFAULT) == (set(), 0)
    assert await _visible(OTHER) == ({EMPLOYER}, 1)


async def test_no_override_follows_markts_flag() -> None:
    ids = await _seed()
    await _own(AGENCY, ids["agency_site"], is_agency=None)
    await _own(EMPLOYER, ids["employer_site"], is_agency=None)
    assert await _visible(DEFAULT) == ({EMPLOYER}, 1)


async def test_another_workspaces_override_does_not_leak() -> None:
    ids = await _seed()
    await _own(AGENCY, ids["agency_site"], is_agency=False, tenant=OTHER)
    assert await _visible(DEFAULT) == ({EMPLOYER}, 1)


async def test_the_search_route_passes_the_workspace() -> None:
    ids = await _seed()
    await _own(AGENCY, ids["agency_site"], is_agency=False)
    async with _api() as c:
        r = await c.get(f"{API}/hub/search", params={"q": "pflegefachkraft", "exclude_agencies": "true"})
    assert r.status_code == 200, r.text
    assert {h["name"] for h in r.json()["items"]} == {AGENCY, EMPLOYER}


# --- the "+ Lead" prefill -----------------------------------------------------------


async def _prefill_agency(site: uuid.UUID) -> bool:
    async with SessionLocal() as s:
        posting = await s.scalar(select(HubJobPosting).where(HubJobPosting.hub_company_id == site).limit(1))
    async with _api() as c:
        r = await c.post(f"{API}/managers/leads/prefill",
                         json={"url": source_detail_url(posting.source, posting.external_id)})
    assert r.status_code == 200, r.text
    assert r.json()["found"] == "corpus"
    return r.json()["is_agency"]


async def test_the_prefill_honours_the_override_and_otherwise_markt() -> None:
    ids = await _seed()
    assert await _prefill_agency(ids["agency_site"]) is True
    await _own(AGENCY, ids["agency_site"], is_agency=False)
    assert await _prefill_agency(ids["agency_site"]) is False
    await _own(EMPLOYER, ids["employer_site"], is_agency=True)
    assert await _prefill_agency(ids["employer_site"]) is True


# --- the switch on the company page ---------------------------------------------------


async def test_the_switch_sets_and_clears_with_a_receipt_and_leaves_the_corpus_alone() -> None:
    ids = await _seed()
    company = await _own(AGENCY, ids["agency_site"], is_agency=None)
    async with _api() as c:
        page = (await c.get(f"{API}/companies/{company}/page")).json()
        assert page["company"]["agency"] == {"markt": True, "override": None}
        r = await c.put(f"{API}/companies/{company}/agency", json={"is_agency": False})
        assert r.status_code == 200, r.text
        assert r.json()["company"]["agency"] == {"markt": True, "override": False}
        cleared = await c.put(f"{API}/companies/{company}/agency", json={"is_agency": None})
        assert cleared.json()["company"]["agency"] == {"markt": True, "override": None}
        missing = await c.put(f"{API}/companies/{uuid.uuid4()}/agency", json={"is_agency": True})
    assert missing.status_code == 404
    async with SessionLocal() as s:
        assert (await s.get(HubCompany, ids["agency_site"])).staffing_name is True
        receipts = (await s.scalars(select(Receipt).where(
            Receipt.subject_id == str(company), Receipt.action == "write"))).all()
    assert [r.payload.get("field") for r in receipts] == ["is_agency", "is_agency"]


async def test_a_merge_carries_the_override_only_where_the_kept_company_has_none() -> None:
    ids = await _seed()
    dup = await _own(AGENCY, ids["agency_site"], is_agency=False)
    async with SessionLocal() as s:
        keep = Company(tenant_id=DEFAULT, name="Muster Beratung", location="Berlin")
        s.add(keep)
        await s.commit()
        keep_id = keep.id
        await merge.merge(s, tenant_id=DEFAULT, source_id=dup, target_id=keep_id, actor="A")
    async with SessionLocal() as s:
        assert (await s.get(Company, keep_id)).is_agency is False
    assert await _visible(DEFAULT) == ({AGENCY, EMPLOYER}, 2)
