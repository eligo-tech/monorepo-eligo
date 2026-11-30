"""ELI-67 Manager filters on Postgres, as the runtime role, under RLS.

`test_manager_filters.py` proves the semantics on SQLite; this file proves the
same SQL — word matching by nested replace() and LIKE, the PLZ range
predicate, the date cut-off on a timestamptz — runs on Postgres, and that
another workspace's rows stay out even through the company PLZ fallback.
Skipped unless Postgres.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid

import pytest

from app.core.config import settings
from app.core.database import SessionLocal, admin_engine, current_tenant_var, engine
from app.domain.companies.models import Company
from app.domain.managers import service
from app.domain.managers.models import Manager
from app.domain.tenants.models import Tenant

pytestmark = pytest.mark.skipif(not settings.is_postgres, reason="Postgres only")
NOW = dt.datetime.now(dt.UTC)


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


async def _workspace(people: list[dict], location: str | None = None) -> uuid.UUID:
    tenant = uuid.uuid4()
    with _as(None):
        async with SessionLocal() as s:
            s.add(Tenant(id=tenant, clerk_org_id=f"org_{tenant.hex}", name="HR test"))
            await s.commit()
    with _as(tenant):
        async with SessionLocal() as s:
            company = Company(tenant_id=tenant, name=f"Firma {tenant.hex[:6]}", location=location)
            s.add(company)
            await s.flush()
            for p in people:
                s.add(Manager(tenant_id=tenant, company_id=company.id, **p))
            await s.commit()
    return tenant


async def _names(tenant: uuid.UUID, **filters) -> list[str]:
    with _as(tenant):
        async with SessionLocal() as s:
            return sorted(m.full_name for m in await service.list_managers(s, tenant_id=tenant, **filters))


async def test_every_filter_runs_on_postgres() -> None:
    tenant = await _workspace(
        [
            dict(full_name="A Head IT", role_title="Head of IT", postal_code="80331"),
            dict(full_name="B Mitarbeiter", role_title="Mitarbeiter Vertrieb", postal_code="63739"),
            dict(full_name="C Informatik", department="Wirtschaftsinformatik", postal_code="97877",
                 last_contact_at=NOW - dt.timedelta(days=10)),
            dict(full_name="D Firma", role_title="CFO"),
            dict(full_name="E Wien", postal_code="1010", country="Österreich",
                 last_contact_at=NOW - dt.timedelta(days=400)),
            dict(full_name="F Grenze", postal_code="21039"),
        ],
        location="Leopoldstr. 1, 80802 München",
    )
    assert await _names(tenant, area_group="it") == ["A Head IT", "C Informatik"]
    assert await _names(tenant, area="it") == ["A Head IT"]
    assert await _names(tenant, area="%") == []
    assert await _names(tenant, area_group="vertrieb") == ["B Mitarbeiter"]
    assert await _names(tenant, land="BY") == ["A Head IT", "B Mitarbeiter", "D Firma"]
    assert await _names(tenant, land="BW") == ["C Informatik"]
    assert await _names(tenant, land="HH") == []
    assert await _names(tenant, land="AT") == ["E Wien"]
    assert await _names(tenant, contacted="none") == ["A Head IT", "B Mitarbeiter", "D Firma", "F Grenze"]
    assert await _names(tenant, contacted="with") == ["C Informatik", "E Wien"]
    since = (NOW - dt.timedelta(days=182)).date()
    assert "C Informatik" not in await _names(tenant, no_contact_since=since)
    assert "E Wien" in await _names(tenant, no_contact_since=since)
    assert await _names(tenant, area_group="it", land="BY", no_contact_since=since) == ["A Head IT"]
    with _as(tenant):
        async with SessionLocal() as s:
            assert await service.count_land_unknown(s, tenant_id=tenant) == 0


async def test_another_workspace_stays_out_under_rls() -> None:
    mine = await _workspace([dict(full_name="Meiner", role_title="CIO", postal_code="80331")])
    await _workspace([dict(full_name="Fremder", role_title="CIO")], location="80331 München")
    assert await _names(mine, area_group="it", land="BY") == ["Meiner"]
