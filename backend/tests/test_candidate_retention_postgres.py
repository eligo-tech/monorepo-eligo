"""ELI-72 on Postgres, as the runtime role, under RLS: "Kandidat löschen"
archives, the lists leave the person out, and the daily purge erases every
workspace's candidates archived more than 180 days ago.

The purge is an operator request pinned to the ingest token's workspace. A
loop that listed "archived candidates" would see that one workspace only
under RLS (the #256 mistake), so the workspaces come from `tenants` — only
this file can show that. Skipped unless Postgres.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, admin_engine, current_tenant_var, engine
from app.domain.candidates import archive
from app.domain.candidates import service as candidates
from app.domain.candidates.models import Candidate
from app.domain.erasure import service as erasure
from app.domain.erasure.models import ErasureRequest
from app.domain.tenants.models import Tenant
from app.domain.verification import service as verification

pytestmark = pytest.mark.skipif(not settings.is_postgres, reason="Postgres only")


@pytest.fixture(autouse=True)
async def _fresh_db(monkeypatch):
    """Overrides conftest: the app role may not drop tables; rows are unique per run."""
    monkeypatch.setattr(settings, "suppression_key", "p" * 40)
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


async def _workspace(days: int) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """A workspace with one candidate archived `days` ago and one live one."""
    tenant = uuid.uuid4()
    with _as(None):
        async with SessionLocal() as s:
            s.add(Tenant(id=tenant, clerk_org_id=f"org_{tenant.hex}", name="W"))
            await s.commit()
    with _as(tenant):
        async with SessionLocal() as s:
            old = Candidate(tenant_id=tenant, full_name="Alt Archiv", email=f"alt-{tenant.hex}@example.org")
            live = Candidate(tenant_id=tenant, full_name="Lebend Aktiv")
            s.add_all([old, live])
            await s.commit()
        async with SessionLocal() as s:
            await archive.archive_candidate(s, tenant_id=tenant, candidate_id=old.id,
                                            actor_user_id="u_admin", actor_name="Admin")
        async with SessionLocal() as s:
            # Back-date the archive: the clock is what the test is about.
            row = await s.get(Candidate, old.id)
            row.archived_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
            await s.commit()
    return tenant, old.id, live.id


async def test_archive_hides_the_candidate_under_rls() -> None:
    tenant, old, live = await _workspace(days=1)
    with _as(tenant):
        async with SessionLocal() as s:
            listed = {c.id for c in await candidates.list_candidates(s, tenant_id=tenant)}
            got = await candidates.get_candidate(s, tenant_id=tenant, candidate_id=old)
            ok, why = await verification.verify_chain(s, tenant_id=tenant)
    assert listed == {live} and got is None
    assert ok, why


async def test_the_purge_erases_in_every_workspace_although_the_request_is_pinned_to_one() -> None:
    a, a_old, a_live = await _workspace(days=181)
    b, b_old, b_live = await _workspace(days=400)
    c, c_young, c_live = await _workspace(days=179)
    with _as(a):  # as the operator request runs: pinned to the ingest token's workspace
        result = await archive.purge_all_workspaces()
        assert current_tenant_var.get() == str(a)
    assert result["workspaces"] >= 3 and result["erased"] >= 2
    for tenant, gone, kept in ((a, a_old, a_live), (b, b_old, b_live)):
        with _as(tenant):
            async with SessionLocal() as s:
                ids = set((await s.scalars(select(Candidate.id).where(Candidate.tenant_id == tenant))).all())
                (request,) = (await s.scalars(
                    select(ErasureRequest).where(ErasureRequest.tenant_id == tenant))).all()
                ok, why = await verification.verify_chain(s, tenant_id=tenant)
        assert ids == {kept} and gone not in ids, tenant
        assert request.reason == "retention"
        assert ok, why
    with _as(c):
        async with SessionLocal() as s:
            ids = set((await s.scalars(select(Candidate.id).where(Candidate.tenant_id == c))).all())
    assert ids == {c_young, c_live}


async def test_without_the_key_the_purge_fails_before_touching_any_workspace(monkeypatch) -> None:
    tenant, old, _ = await _workspace(days=400)
    monkeypatch.setattr(settings, "suppression_key", None)
    with _as(tenant), pytest.raises(erasure.NotConfigured):
        await archive.purge_all_workspaces()
    with _as(tenant):
        async with SessionLocal() as s:
            assert await s.get(Candidate, old) is not None
