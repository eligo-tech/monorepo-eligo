"""ELI-79: "Unternehmen zusammenführen" — one company held twice becomes one.

"Siemens SBK gibt es gerade zwei mal im System." A person picks the company
to keep; everything that hangs on the duplicate moves there, in one
transaction, and the duplicate is gone. What must hold:

  * EVERY reference to the duplicate moves: managers and leads
    (`managers.company_id`), mandates (`jobs.client_company_id`) and Markt
    links (`hub_company_link.company_id`). Notes, follow-ups and phones hang
    on the person and travel with them untouched;
  * a person's provenance and Art. 14 state travel unchanged — a move is
    not a new collection;
  * the kept company's fields win; an empty one is filled from the
    duplicate; a person's Lead/Kunde decision is carried only where the
    kept company has none;
  * the duplicate's identity is remembered on the kept company, so a
    re-import (by ATS id or by name), "+ Unternehmen" and the erasure guard
    all land on the kept company instead of bringing the duplicate back;
  * a receipt names the person, on both ids;
  * a company cannot be merged into itself (422), nor across workspaces (404).
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.atsimport import service as importer
from app.domain.atsimport.connectors.base import AtsExport, SourcedCompany, SourcedManager
from app.domain.companies import merge, service
from app.domain.companies.models import Company
from app.domain.followups.models import FollowUp
from app.domain.hub.models import EMPLOYER, HubCompany, HubCompanyLink
from app.domain.hub.resolution import normalize_company_name
from app.domain.jobs.models import Job
from app.domain.managers import service as managers
from app.domain.managers.models import Manager, ManagerInteraction
from app.domain.managers.schemas import ManagerCreate
from app.domain.verification.models import Receipt

DEFAULT = settings.default_tenant_id
OTHER = uuid.uuid4()
API = settings.api_v1_prefix
NOW = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
AD = "https://www.arbeitsagentur.de/jobsuche/jobdetail/10000-1"


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _company(name: str, *, tenant: uuid.UUID = DEFAULT, **fields) -> uuid.UUID:
    async with SessionLocal() as s:
        row = Company(tenant_id=tenant, name=name, **fields)
        s.add(row)
        await s.commit()
        return row.id


async def _person(company_id: uuid.UUID, name: str, **extra) -> uuid.UUID:
    async with SessionLocal() as s:
        row = await managers.create_manager(
            s, tenant_id=DEFAULT, payload=ManagerCreate(company_id=company_id, full_name=name),
        )
        for k, v in extra.items():
            setattr(row, k, v)
        await s.commit()
        return row.id


async def _site(name: str, city: str) -> uuid.UUID:
    async with SessionLocal() as s:
        hub = HubCompany(
            name=name, normalized_name=normalize_company_name(name), dedupe_key=f"k-{uuid.uuid4()}",
            resolution_basis="name_place", city=city, source="bundesagentur", kind=EMPLOYER,
            first_seen_at=NOW, last_seen_at=NOW,
        )
        s.add(hub)
        await s.commit()
        return hub.id


async def _link(hub_id: uuid.UUID, company_id: uuid.UUID) -> None:
    async with SessionLocal() as s:
        s.add(HubCompanyLink(tenant_id=DEFAULT, hub_company_id=hub_id, company_id=company_id, relationship="prospect"))
        await s.commit()


async def _seed() -> dict:
    """Siemens SBK twice: the import's row (the duplicate) and the one taken
    from Markt (kept). People, a mandate, a Markt site and a note on each."""
    dup = await _company(
        "Siemens SBK", location="München", industry="Krankenkasse", source="aifind", external_id="acc-7",
        framework_contract_on=dt.date(2026, 3, 1), framework_contract_by="user_t", framework_contract_by_name="T.",
        bd_signals={"from_dup": 1, "shared": "dup"},
    )
    keep = await _company(
        "SBK Siemens-Betriebskrankenkasse", location="München", domain="sbk.org", source="hub:bundesagentur",
        bd_signals={"shared": "keep"},
    )
    boss = await _person(dup, "Petra Lang", source="third_party_source", source_detail=AD)
    lead = await _person(dup, "Jonas Weber", stage="bus_dev", source="third_party_source", source_detail=AD)
    kept_boss = await _person(keep, "Eva Roth")
    async with SessionLocal() as s:
        job = Job(tenant_id=DEFAULT, title="Leitung Kundenservice", client_company_id=dup, manager_id=boss)
        s.add(job)
        note = ManagerInteraction(tenant_id=DEFAULT, manager_id=boss, interaction_type="call",
                                  occurred_at=NOW, summary="Rückruf vereinbart")
        s.add(note)
        s.add(FollowUp(tenant_id=DEFAULT, manager_id=boss, due_date=dt.date(2026, 12, 5), text="Anrufen"))
        await s.commit()
        job_id = job.id
    dup_site, keep_site = await _site("Siemens SBK", "München"), await _site("SBK", "München")
    await _link(dup_site, dup)
    await _link(keep_site, keep)
    return {"dup": dup, "keep": keep, "boss": boss, "lead": lead, "kept_boss": kept_boss, "job": job_id,
            "dup_site": dup_site, "keep_site": keep_site}


async def _merge(ids: dict, *, actor: str | None = "Thomas B.") -> None:
    async with SessionLocal() as s:
        await merge.merge(s, tenant_id=DEFAULT, source_id=ids["dup"], target_id=ids["keep"], actor=actor)


# --- every reference moves -------------------------------------------------


def test_the_merge_knows_every_foreign_key_to_a_company() -> None:
    """The inventory, read from the models: a new table pointing at
    `companies.id` fails here until the merge re-points it too."""
    from app.core.database import Base
    from app.domain import registry  # noqa: F401 — every table on Base

    found = {
        f"{table.name}.{fk.parent.name}"
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name == "companies"
    }
    assert found == set(merge.REPOINTED)


async def test_merge_moves_people_mandates_and_markt_links_and_removes_the_duplicate() -> None:
    ids = await _seed()
    await _merge(ids)
    async with SessionLocal() as s:
        assert await s.get(Company, ids["dup"]) is None
        people = (await s.scalars(select(Manager).where(Manager.tenant_id == DEFAULT))).all()
        assert {p.id: p.company_id for p in people} == {
            ids["boss"]: ids["keep"], ids["lead"]: ids["keep"], ids["kept_boss"]: ids["keep"],
        }
        assert (await s.get(Job, ids["job"])).client_company_id == ids["keep"]
        links = (await s.scalars(select(HubCompanyLink).where(HubCompanyLink.tenant_id == DEFAULT))).all()
        assert {link.hub_company_id: link.company_id for link in links} == {
            ids["dup_site"]: ids["keep"], ids["keep_site"]: ids["keep"],
        }
        # What hangs on the person travels with them, untouched.
        note = await s.scalar(select(ManagerInteraction).where(ManagerInteraction.manager_id == ids["boss"]))
        follow = await s.scalar(select(FollowUp).where(FollowUp.manager_id == ids["boss"]))
        assert note is not None and follow is not None
    async with SessionLocal() as s:
        page = await service.company_page(s, tenant_id=DEFAULT, company_id=ids["keep"])
    assert {m["full_name"] for m in page["managers"]} == {"Petra Lang", "Eva Roth"}
    assert [m["full_name"] for m in page["leads"]] == ["Jonas Weber"]
    assert [j["title"] for j in page["mandates"]] == ["Leitung Kundenservice"]


async def test_a_persons_provenance_and_art14_state_travel_unchanged() -> None:
    ids = await _seed()
    async with SessionLocal() as s:
        before = await s.get(Manager, ids["boss"])
        state = (before.source, before.source_detail, before.art14_notified_at, before.art14_outstanding,
                 before.stage, before.created_by_user_id)
    await _merge(ids)
    async with SessionLocal() as s:
        after = await s.get(Manager, ids["boss"])
        assert (after.source, after.source_detail, after.art14_notified_at, after.art14_outstanding,
                after.stage, after.created_by_user_id) == state
    assert state[3] is True  # the notice is still owed — a move does not discharge it


async def test_the_kept_companys_fields_win_and_empty_ones_are_filled() -> None:
    ids = await _seed()
    await _merge(ids)
    async with SessionLocal() as s:
        kept = await s.get(Company, ids["keep"])
    assert kept.name == "SBK Siemens-Betriebskrankenkasse"
    assert kept.domain == "sbk.org"
    assert kept.location == "München"
    assert kept.industry == "Krankenkasse"  # empty → filled
    assert (kept.framework_contract_on, kept.framework_contract_by_name) == (dt.date(2026, 3, 1), "T.")
    assert kept.bd_signals == {"from_dup": 1, "shared": "keep"}
    assert kept.source == "hub:bundesagentur"


async def test_a_persons_lead_or_kunde_decision_fills_only_an_undecided_company() -> None:
    ids = await _seed()
    async with SessionLocal() as s:
        await service.set_status(s, tenant_id=DEFAULT, company_id=ids["dup"], status="client", actor="A")
    await _merge(ids)
    async with SessionLocal() as s:
        page = await service.company_page(s, tenant_id=DEFAULT, company_id=ids["keep"])
    assert (page["company"]["status"], page["company"]["status_set"]) == ("client", True)

    # Both decided: the kept company's decision stands.
    a = await _company("Alpha GmbH")
    b = await _company("Alpha GmbH", location="Ulm")
    async with SessionLocal() as s:
        await service.set_status(s, tenant_id=DEFAULT, company_id=a, status="client", actor="A")
        await service.set_status(s, tenant_id=DEFAULT, company_id=b, status="lead", actor="A")
        await merge.merge(s, tenant_id=DEFAULT, source_id=a, target_id=b, actor="A")
        page = await service.company_page(s, tenant_id=DEFAULT, company_id=b)
    assert (page["company"]["status"], page["company"]["status_set"]) == ("lead", True)


# --- the duplicate does not come back ---------------------------------------


async def test_the_duplicates_identity_is_remembered_on_the_kept_company() -> None:
    ids = await _seed()
    await _merge(ids)
    async with SessionLocal() as s:
        kept = await s.get(Company, ids["keep"])
        assert [m["name"] for m in kept.merged_identities] == ["Siemens SBK"]
        assert kept.merged_identities[0]["id"] == str(ids["dup"])
        # "+ Unternehmen" with the old name finds the kept company.
        found = await service.find_existing(s, tenant_id=DEFAULT, name="Siemens SBK", location="München")
        assert found is not None and found.id == ids["keep"]
        # The erasure guard still knows the employer by the old name.
        from app.domain.erasure.service import employer_names

        assert "Siemens SBK" in await employer_names(s, DEFAULT, ids["keep"])


async def test_a_reimport_lands_on_the_kept_company_and_keeps_its_name() -> None:
    ids = await _seed()
    await _merge(ids)
    export = AtsExport(
        companies=[SourcedCompany(external_id="acc-7", name="Siemens SBK")],
        managers=[SourcedManager(external_id="m-9", full_name="Uwe Brandt", company_external_id="acc-7")],
    )
    async with SessionLocal() as s:
        summary = await importer.import_export(s, tenant_id=DEFAULT, export=export, source="aifind")
    assert summary.companies_created == 0
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count(Company.id)).where(Company.tenant_id == DEFAULT)) == 1
        kept = await s.get(Company, ids["keep"])
        uwe = await s.scalar(select(Manager).where(Manager.external_id == "m-9"))
    assert kept.name == "SBK Siemens-Betriebskrankenkasse"
    assert uwe.company_id == ids["keep"]


async def test_merging_twice_keeps_the_whole_chain() -> None:
    ids = await _seed()
    await _merge(ids)
    third = await _company("Siemens Betriebskrankenkasse", location="München")
    async with SessionLocal() as s:
        await merge.merge(s, tenant_id=DEFAULT, source_id=ids["keep"], target_id=third, actor="A")
        kept = await s.get(Company, third)
    assert {m["name"] for m in kept.merged_identities} == {"Siemens SBK", "SBK Siemens-Betriebskrankenkasse"}


# --- the trace ----------------------------------------------------------------


async def test_a_receipt_names_the_person_on_both_ids_and_holds_no_names() -> None:
    ids = await _seed()
    await _merge(ids)
    async with SessionLocal() as s:
        rows = (await s.scalars(select(Receipt).where(Receipt.agent == "recruiter_company_merge"))).all()
    on_kept = [r for r in rows if r.subject_id == str(ids["keep"]) and r.action == "write"]
    on_dup = [r for r in rows if r.subject_id == str(ids["dup"])]
    assert on_kept and on_kept[0].payload.get("actor") == "Thomas B."
    assert on_dup and on_dup[0].payload.get("merged_into") == str(ids["keep"])
    for r in rows:
        text = f"{r.summary} {r.payload}"
        assert "Petra" not in text and "Siemens" not in text


# --- refused ------------------------------------------------------------------


async def test_a_company_cannot_be_merged_into_itself() -> None:
    ids = await _seed()
    async with SessionLocal() as s:
        with pytest.raises(merge.SameCompany):
            await merge.merge(s, tenant_id=DEFAULT, source_id=ids["dup"], target_id=ids["dup"], actor="A")
    async with _api() as c:
        r = await c.post(f"{API}/companies/{ids['dup']}/merge-into/{ids['dup']}")
    assert r.status_code == 422


@pytest.mark.parametrize("side", ["source", "target"])
async def test_another_workspaces_company_is_not_found_and_nothing_moves(side: str) -> None:
    ids = await _seed()
    foreign = await _company("Siemens SBK", tenant=OTHER)
    source, target = (foreign, ids["keep"]) if side == "source" else (ids["dup"], foreign)
    async with SessionLocal() as s:
        with pytest.raises(LookupError):
            await merge.merge(s, tenant_id=DEFAULT, source_id=source, target_id=target, actor="A")
    async with _api() as c:
        r = await c.post(f"{API}/companies/{source}/merge-into/{target}")
        preview = await c.get(f"{API}/companies/{source}/merge-into/{target}")
    assert r.status_code == 404 and preview.status_code == 404
    async with SessionLocal() as s:
        assert await s.get(Company, foreign) is not None
        assert await s.get(Company, ids["dup"]) is not None
        assert (await s.get(Manager, ids["boss"])).company_id == ids["dup"]


# --- the API --------------------------------------------------------------------


async def test_the_preview_says_what_moves_and_the_merge_answers_with_the_kept_page() -> None:
    ids = await _seed()
    # The same person at both: shown, never merged automatically.
    await _person(ids["keep"], "Petra Lang")
    async with _api() as c:
        preview = await c.get(f"{API}/companies/{ids['dup']}/merge-into/{ids['keep']}")
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert (body["managers"], body["leads"], body["mandates"], body["market_links"]) == (1, 1, 1, 1)
        assert body["notes"] == 1 and body["follow_ups"] == 1
        assert body["fills"] == ["framework_contract", "industry"]
        assert body["same_names"] == ["Petra Lang"]
        assert body["source"]["name"] == "Siemens SBK" and body["target"]["id"] == str(ids["keep"])

        r = await c.post(f"{API}/companies/{ids['dup']}/merge-into/{ids['keep']}")
        assert r.status_code == 200, r.text
        assert r.json()["company"]["id"] == str(ids["keep"])
        gone = await c.get(f"{API}/companies/{ids['dup']}/page")
    assert gone.status_code == 404
