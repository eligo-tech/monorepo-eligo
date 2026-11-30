"""ELI-79 on Postgres, as the runtime role, under RLS.

SQLite does not enforce foreign keys here, has no `FOR UPDATE` and no RLS:
only this file shows that the merge re-points every reference BEFORE the
duplicate is deleted (else the FK refuses the delete), that it runs as the
app role inside the workspace's policy, that another workspace's company is
invisible to it, and that the agency correction filters Markt as production
runs it. Skipped unless Postgres.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, admin_engine, current_tenant_var, engine
from app.domain.companies.models import Company
from app.domain.hub.models import EMPLOYER, HubCompany, HubCompanyLink, HubJobPosting
from app.domain.hub.resolution import normalize_company_name
from app.domain.jobs.models import Job
from app.domain.managers.models import Manager
from app.domain.tenants.models import Tenant

pytestmark = pytest.mark.skipif(not settings.is_postgres, reason="Postgres only")
API = settings.api_v1_prefix
NOW = dt.datetime(2026, 11, 30, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
async def _fresh_db():
    """Overrides conftest: the app role may not drop tables; rows are unique per run."""
    yield
    await engine.dispose()
    await admin_engine.dispose()


@contextlib.contextmanager
def _as(tenant: uuid.UUID | None):
    token = current_tenant_var.set(str(tenant) if tenant else None)
    try:
        yield
    finally:
        current_tenant_var.reset(token)


async def _workspace() -> uuid.UUID:
    tenant = uuid.uuid4()
    with _as(None):
        async with SessionLocal() as s:
            s.add(Tenant(id=tenant, clerk_org_id=f"org_{tenant.hex}", name="HR test"))
            await s.commit()
    return tenant


@contextlib.asynccontextmanager
async def _client(tenant: uuid.UUID, role: str = "admin"):
    """A request as this workspace's user. Admin by default: a merge deletes
    the duplicate row, so it is admin-only (ELI-27); the agency correction is
    called as a recruiter, who may make it."""
    from app.core.auth import Actor, _set_tenant_guc, get_current_actor
    from app.core.database import get_db
    from app.main import app

    async def pinned(db=Depends(get_db)) -> Actor:
        current_tenant_var.set(str(tenant))
        await _set_tenant_guc(db, tenant)
        return Actor(tenant_id=tenant, user_id="user_x", name="Anna", role=role, role_known=True)

    app.dependency_overrides[get_current_actor] = pinned
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
    finally:
        app.dependency_overrides.pop(get_current_actor, None)


async def _seed(tenant: uuid.UUID, tag: str) -> dict:
    """A duplicate with a manager, a lead, a mandate and a Markt site."""
    name = f"Siemens SBK {tag}"
    with _as(tenant):
        async with SessionLocal() as s:
            dup = Company(tenant_id=tenant, name=name, location="München", industry="Krankenkasse")
            keep = Company(tenant_id=tenant, name=f"SBK {tag}", location="München")
            s.add_all([dup, keep])
            await s.flush()
            people = [
                Manager(tenant_id=tenant, company_id=dup.id, full_name="Petra Lang", source="third_party_source",
                        source_detail="https://example.test/ad"),
                Manager(tenant_id=tenant, company_id=dup.id, full_name="Jonas Weber", stage="bus_dev"),
            ]
            s.add_all(people)
            s.add(Job(tenant_id=tenant, title="Leitung", client_company_id=dup.id))
            hub = HubCompany(
                name=f"{name} Personalberatung", normalized_name=normalize_company_name(f"{name} Personalberatung"),
                dedupe_key=f"k-{uuid.uuid4()}", resolution_basis="name_place", city="München",
                source="bundesagentur", kind=EMPLOYER, first_seen_at=NOW, last_seen_at=NOW, staffing_name=True,
            )
            s.add(hub)
            await s.flush()
            s.add(HubJobPosting(
                hub_company_id=hub.id, title=f"Sachbearbeiter {tag}", source="bundesagentur",
                external_id=f"x-{uuid.uuid4().hex[:10]}", posted_at=NOW, first_seen_at=NOW, last_seen_at=NOW,
                is_active=True, content_hash=uuid.uuid4().hex, segment=EMPLOYER,
            ))
            s.add(HubCompanyLink(tenant_id=tenant, hub_company_id=hub.id, company_id=dup.id, relationship="prospect"))
            await s.commit()
            return {"dup": dup.id, "keep": keep.id, "hub": hub.id, "people": [p.id for p in people]}


async def test_the_merge_runs_as_the_app_role_and_leaves_nothing_on_the_duplicate() -> None:
    tenant = await _workspace()
    ids = await _seed(tenant, uuid.uuid4().hex[:6])
    async with _client(tenant) as c:
        preview = await c.get(f"{API}/companies/{ids['dup']}/merge-into/{ids['keep']}")
        assert preview.status_code == 200, preview.text
        assert (preview.json()["managers"], preview.json()["leads"], preview.json()["mandates"]) == (1, 1, 1)
        merged = await c.post(f"{API}/companies/{ids['dup']}/merge-into/{ids['keep']}")
        assert merged.status_code == 200, merged.text
    with _as(tenant):
        async with SessionLocal() as s:
            assert await s.get(Company, ids["dup"]) is None
            kept = await s.get(Company, ids["keep"])
            people = (await s.scalars(select(Manager).where(Manager.id.in_(ids["people"])))).all()
            job = await s.scalar(select(Job).where(Job.tenant_id == tenant))
            link = await s.scalar(select(HubCompanyLink).where(HubCompanyLink.hub_company_id == ids["hub"]))
    assert kept.industry == "Krankenkasse"
    assert {p.company_id for p in people} == {ids["keep"]}
    assert job.client_company_id == ids["keep"] and link.company_id == ids["keep"]


async def test_another_workspaces_company_is_invisible_to_the_merge() -> None:
    mine, theirs = await _workspace(), await _workspace()
    ids = await _seed(mine, uuid.uuid4().hex[:6])
    foreign = await _seed(theirs, uuid.uuid4().hex[:6])
    async with _client(mine) as c:
        into_foreign = await c.post(f"{API}/companies/{ids['dup']}/merge-into/{foreign['keep']}")
        from_foreign = await c.post(f"{API}/companies/{foreign['dup']}/merge-into/{ids['keep']}")
    assert into_foreign.status_code == 404 and from_foreign.status_code == 404
    with _as(theirs):
        async with SessionLocal() as s:
            assert await s.get(Company, foreign["dup"]) is not None


async def test_the_agency_correction_shows_the_site_in_markt_for_this_workspace_only() -> None:
    mine, theirs = await _workspace(), await _workspace()
    tag = uuid.uuid4().hex[:6]
    ids = await _seed(mine, tag)
    q = {"q": f"Sachbearbeiter {tag}", "exclude_agencies": "true", "correct": "false"}
    async with _client(mine, role="recruiter") as c:
        before = await c.get(f"{API}/hub/search", params=q)
        r = await c.put(f"{API}/companies/{ids['dup']}/agency", json={"is_agency": False})
        assert r.status_code == 200, r.text
        after = await c.get(f"{API}/hub/search", params=q)
    async with _client(theirs) as c:
        other = await c.get(f"{API}/hub/search", params=q)
    assert before.status_code == after.status_code == other.status_code == 200
    assert before.json()["items"] == [] and other.json()["items"] == []
    assert [h["name"] for h in after.json()["items"]] == [f"Siemens SBK {tag} Personalberatung"]
    with _as(None):
        async with SessionLocal() as s:
            assert (await s.get(HubCompany, ids["hub"])).staffing_name is True
