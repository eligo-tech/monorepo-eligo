"""ELI-72: "Kandidat löschen" — archive now, erase within 6 months.

T (client): "Es ist nicht möglich, Kandidaten zu löschen." The product owner
decided: to the user it is deleting. The server archives (`archived_at`),
every list leaves the person out (`test_candidate_archive_hidden.py`), and a
daily job erases them after 180 days (`test_candidate_retention.py`).

Here: who may archive (ELI-27: admins only), what it writes (one receipt,
references only), that a second archive keeps the first date, the API-only
restore, and that no import brings an archived person back.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.auth import RECRUITER, Actor, get_current_actor
from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.candidates.models import Candidate
from app.domain.verification import service as verification
from app.domain.verification.models import Receipt

API = settings.api_v1_prefix
T = settings.default_tenant_id
NAME = "Erika Archiv"
EMAIL = "erika.archiv@example.org"


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _candidate(**kw) -> uuid.UUID:
    async with SessionLocal() as s:
        c = Candidate(tenant_id=T, full_name=NAME, email=EMAIL, external_source="aifind",
                      external_id="ext-7", **kw)
        s.add(c)
        await s.commit()
        return c.id


async def _row(cid: uuid.UUID) -> Candidate:
    async with SessionLocal() as s:
        return await s.get(Candidate, cid)


# --- archive · admin only -----------------------------------------------------


@pytest.mark.parametrize("action", ["archive", "restore"])
async def test_a_recruiter_may_not_archive_or_restore(action) -> None:
    from app.main import app

    cid = await _candidate()
    app.dependency_overrides[get_current_actor] = lambda: Actor(
        tenant_id=T, user_id="u_rec", name="R. Ecruiter", role=RECRUITER, role_known=True,
    )
    try:
        async with _api() as c:
            r = await c.post(f"{API}/candidates/{cid}/{action}")
    finally:
        app.dependency_overrides.clear()
    assert r.status_code == 403, r.text
    assert (await _row(cid)).archived_at is None


async def test_archiving_hides_the_candidate_and_writes_one_receipt_without_a_name() -> None:
    cid = await _candidate()
    async with _api() as c:
        r = await c.post(f"{API}/candidates/{cid}/archive")
        assert r.status_code == 200, r.text
        assert r.json()["archived_at"] is not None
        assert (await c.get(f"{API}/candidates/{cid}")).status_code == 404

    row = await _row(cid)
    assert row.archived_at is not None and row.archived_by_name  # the demo admin
    async with SessionLocal() as s:
        receipts = (await s.scalars(select(Receipt).where(Receipt.subject_id == str(cid)))).all()
        ok, why = await verification.verify_chain(s, tenant_id=T)
    assert ok, why
    assert receipts, "archiving left no receipt"
    ledger = json.dumps([[r.summary, r.payload] for r in receipts], default=str)
    assert NAME not in ledger and EMAIL not in ledger
    assert row.archived_by_name not in ledger  # references only: ids, never names
    assert any((r.payload or {}).get("field") == "archived_at" for r in receipts)


async def test_archiving_again_keeps_the_first_date() -> None:
    first = dt.datetime(2026, 5, 1, tzinfo=dt.UTC)
    cid = await _candidate(archived_at=first)
    async with _api() as c:
        r = await c.post(f"{API}/candidates/{cid}/archive")
    assert r.status_code == 200, r.text
    stored = (await _row(cid)).archived_at
    assert stored.replace(tzinfo=stored.tzinfo or dt.UTC) == first


async def test_archive_of_an_unknown_candidate_is_not_found() -> None:
    async with _api() as c:
        r = await c.post(f"{API}/candidates/{uuid.uuid4()}/archive")
    assert r.status_code == 404


async def test_restore_brings_the_candidate_back() -> None:
    cid = await _candidate(archived_at=dt.datetime.now(dt.UTC))
    async with _api() as c:
        r = await c.post(f"{API}/candidates/{cid}/restore")
        assert r.status_code == 200, r.text
        assert r.json()["archived_at"] is None
        assert (await c.get(f"{API}/candidates/{cid}")).status_code == 200
    assert (await _row(cid)).archived_by_name is None


# --- imports never resurrect -------------------------------------------------


async def test_the_ats_import_skips_an_archived_candidate_and_counts_it() -> None:
    from app.domain.atsimport import service as importer
    from app.domain.atsimport.connectors.base import AtsExport, SourcedCandidate

    when = dt.datetime(2026, 6, 1, tzinfo=dt.UTC)
    cid = await _candidate(archived_at=when)
    async with SessionLocal() as s:
        summary = await importer.import_export(s, tenant_id=T, source="aifind", export=AtsExport(
            companies=[], managers=[],
            candidates=[SourcedCandidate(external_id="ext-7", full_name="Erika Neu-Name", email=EMAIL)],
        ))
    assert summary.candidates_archived == 1
    assert summary.candidates_updated == 0 and summary.candidates_created == 0
    row = await _row(cid)
    assert row.full_name == NAME  # untouched
    stored = row.archived_at
    assert stored.replace(tzinfo=stored.tzinfo or dt.UTC) == when
    async with SessionLocal() as s:
        assert len((await s.scalars(select(Candidate).where(Candidate.tenant_id == T))).all()) == 1


async def test_a_new_source_id_with_the_archived_address_is_skipped_too() -> None:
    from app.domain.atsimport import service as importer
    from app.domain.atsimport.connectors.base import AtsExport, SourcedCandidate

    await _candidate(archived_at=dt.datetime.now(dt.UTC))
    async with SessionLocal() as s:
        summary = await importer.import_export(s, tenant_id=T, source="aifind", export=AtsExport(
            companies=[], managers=[],
            candidates=[
                SourcedCandidate(external_id="ext-99", full_name="Erika Zweit", email=EMAIL.upper()),
                SourcedCandidate(external_id="ext-100", full_name="Neu Person", email="neu@example.org"),
            ],
        ))
    assert summary.candidates_archived == 1 and summary.candidates_created == 1
    async with SessionLocal() as s:
        names = set((await s.scalars(select(Candidate.full_name).where(Candidate.tenant_id == T))).all())
    assert names == {NAME, "Neu Person"}


async def test_the_file_import_skips_an_archived_candidate() -> None:
    from app.domain.imports import service as imports

    cid = await _candidate(archived_at=dt.datetime.now(dt.UTC))
    async with SessionLocal() as s:
        result = await imports.commit(
            s, tenant_id=T, entity="candidates",
            rows=[{"Name": "Erika Datei", "E-Mail": EMAIL}],
            mapping={"Name": "full_name", "E-Mail": "email"},
        )
    assert result["created"] == 0 and result["updated"] == 0 and result["skipped"] == 1
    row = await _row(cid)
    assert row.full_name == NAME and row.archived_at is not None


async def test_creating_an_archived_person_again_by_hand_or_cv_is_refused() -> None:
    cid = await _candidate(archived_at=dt.datetime.now(dt.UTC))
    async with _api() as c:
        r = await c.post(f"{API}/candidates", json={"full_name": "Erika Wieder", "email": EMAIL.upper()})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "archived"
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Candidate).where(Candidate.tenant_id == T))).all()
    assert [c.id for c in rows] == [cid]
