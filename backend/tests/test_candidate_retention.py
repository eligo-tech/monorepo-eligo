"""ELI-72: the 6-month promise is code — archived for more than 180 days → erased.

The dialog tells the admin "spätestens nach 6 Monaten endgültig gelöscht".
A daily operator job keeps that promise through the EXISTING erasure
(`erasure.erase_candidate`): rows, receipts blacked out, suppression
fingerprint so the next import does not bring them back.

Without `ELIGO_SUPPRESSION_KEY` the erasure cannot write that fingerprint, so
the job must fail loudly and erase nobody — never skip quietly, which would
let the promise lapse unseen, and never erase without the fingerprint.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.candidates import archive
from app.domain.candidates.models import Candidate
from app.domain.erasure import service as erasure
from app.domain.erasure.models import ErasureRequest, TenantSuppression
from app.domain.pipeline.models import Application
from app.domain.jobs.models import Job
from app.domain.verification import service as verification

API = settings.api_v1_prefix
KEY = "r" * 40


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(settings, "suppression_key", KEY)


async def _person(tenant: uuid.UUID, name: str, days: int | None, email: str) -> uuid.UUID:
    now = dt.datetime.now(dt.UTC)
    async with SessionLocal() as s:
        job = Job(tenant_id=tenant, title="Mandat")
        c = Candidate(tenant_id=tenant, full_name=name, email=email, external_source="aifind",
                      external_id=f"x-{name}",
                      archived_at=None if days is None else now - dt.timedelta(days=days))
        s.add_all([job, c])
        await s.flush()
        s.add(Application(tenant_id=tenant, candidate_id=c.id, job_id=job.id))
        await s.commit()
        return c.id


async def _ids(tenant: uuid.UUID) -> set[uuid.UUID]:
    async with SessionLocal() as s:
        return set((await s.scalars(select(Candidate.id).where(Candidate.tenant_id == tenant))).all())


async def test_archived_181_days_is_erased_179_and_restored_are_kept(key) -> None:
    tenant = uuid.uuid4()
    old = await _person(tenant, "Alt Archiv", 181, "alt@example.org")
    young = await _person(tenant, "Jung Archiv", 179, "jung@example.org")
    restored = await _person(tenant, "Zurueck Geholt", 200, "zurueck@example.org")
    live = await _person(tenant, "Lebend Aktiv", None, "lebend@example.org")
    async with SessionLocal() as s:
        await archive.restore_candidate(s, tenant_id=tenant, candidate_id=restored)

    async with SessionLocal() as s:
        counts = await archive.purge_expired(s, tenant_id=tenant)
        await s.commit()

    assert counts == {"erased": 1}
    assert await _ids(tenant) == {young, restored, live}
    assert old not in await _ids(tenant)
    async with SessionLocal() as s:
        apps = (await s.scalars(select(Application.candidate_id).where(Application.tenant_id == tenant))).all()
        (request,) = (await s.scalars(select(ErasureRequest).where(ErasureRequest.tenant_id == tenant))).all()
        fingerprints = (await s.scalars(
            select(TenantSuppression.digest).where(TenantSuppression.tenant_id == tenant))).all()
        ok, why = await verification.verify_chain(s, tenant_id=tenant)
    assert old not in apps  # erased with everything that refers to them
    assert request.reason == "retention" and request.subject_type == "candidate"
    assert request.executed_by_name is None  # the job, not a person
    # The fingerprint is written as for any erasure: the next import skips them.
    assert erasure.digest(tenant, "email", "alt@example.org") in fingerprints
    assert ok, why


async def test_without_the_suppression_key_the_purge_fails_and_erases_nobody(monkeypatch) -> None:
    monkeypatch.setattr(settings, "suppression_key", None)
    tenant = uuid.uuid4()
    old = await _person(tenant, "Alt Archiv", 400, "alt@example.org")
    async with SessionLocal() as s:
        with pytest.raises(erasure.NotConfigured):
            await archive.purge_expired(s, tenant_id=tenant)
        await s.rollback()
    assert old in await _ids(tenant)


async def _workspace(tenant: uuid.UUID) -> uuid.UUID:
    from app.domain.tenants.models import Tenant

    async with SessionLocal() as s:
        s.add(Tenant(id=tenant, clerk_org_id=f"org_{tenant.hex[:8]}", name="W"))
        await s.commit()
    return tenant


async def _purge():
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        return await c.post(f"{API}/candidates/maintenance/purge-archived")


async def test_the_operator_endpoint_fails_loudly_without_the_key(monkeypatch) -> None:
    """The workflow reads the status code: a 503 turns the run red."""
    monkeypatch.setattr(settings, "suppression_key", None)
    tenant = await _workspace(settings.default_tenant_id)
    old = await _person(tenant, "Alt Archiv", 400, "alt@example.org")
    r = await _purge()
    assert r.status_code == 503, r.text
    assert old in await _ids(tenant)


async def test_without_the_key_the_run_goes_red_30_days_before_the_first_deletion(monkeypatch) -> None:
    """Archived 160 days ago: due in 20 days. There is still time to set the
    key, so the run goes red NOW — a month's notice, not a missed promise."""
    monkeypatch.setattr(settings, "suppression_key", None)
    tenant = await _workspace(uuid.uuid4())
    soon = await _person(tenant, "Bald Faellig", 160, "bald@example.org")
    r = await _purge()
    assert r.status_code == 503, r.text
    assert soon in await _ids(tenant)


async def test_without_the_key_and_nothing_due_soon_the_run_stays_green_and_says_so(monkeypatch) -> None:
    """Archived 10 days ago: due in 170 days. A red run every day for half a
    year teaches everyone to ignore it before it matters. Green, nobody
    erased, and the answer names the missing key so the workflow warns."""
    monkeypatch.setattr(settings, "suppression_key", None)
    tenant = await _workspace(uuid.uuid4())
    young = await _person(tenant, "Frisch Archiv", 10, "frisch@example.org")
    r = await _purge()
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["erased"] == 0 and body["key_missing"] == 1 and body["due_within_30_days"] == 0
    assert young in await _ids(tenant)


async def test_the_operator_endpoint_erases_every_workspace(key) -> None:
    a, b = settings.default_tenant_id, uuid.uuid4()
    async with SessionLocal() as s:
        from app.domain.tenants.models import Tenant

        s.add_all([Tenant(id=a, clerk_org_id="org_a", name="A"), Tenant(id=b, clerk_org_id="org_b", name="B")])
        await s.commit()
    in_a = await _person(a, "Alt A", 181, "a@example.org")
    in_b = await _person(b, "Alt B", 365, "b@example.org")
    keep = await _person(b, "Jung B", 10, "jb@example.org")
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(f"{API}/candidates/maintenance/purge-archived")
    assert r.status_code == 200, r.text
    assert r.json()["erased"] == 2
    assert in_a not in await _ids(a)
    assert await _ids(b) == {keep}
    assert in_b not in await _ids(b)
