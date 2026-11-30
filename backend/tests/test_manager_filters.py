"""ELI-67: the Manager list's exact filters — Kontakt, Bereich, Bundesland.

"Alle Manager ohne Notiz die letzten 6 Monate · aus dem Bereich IT · aus
Unternehmen in Bayern · mit / ohne jeglichen Kontakt" — answered by plain
predicates, no model. Every test asserts on the rows the endpoint returns.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.companies.models import Company
from app.domain.managers import service
from app.domain.managers.models import Manager

TENANT = settings.default_tenant_id
OTHER = uuid.uuid4()
NOW = dt.datetime.now(dt.UTC)


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _company(name: str, *, tenant: uuid.UUID = TENANT, location: str | None = None) -> uuid.UUID:
    async with SessionLocal() as s:
        c = Company(tenant_id=tenant, name=name, location=location)
        s.add(c)
        await s.commit()
        return c.id


async def _manager(company_id: uuid.UUID, name: str, *, tenant: uuid.UUID = TENANT, **fields) -> uuid.UUID:
    async with SessionLocal() as s:
        m = Manager(tenant_id=tenant, company_id=company_id, full_name=name, **fields)
        s.add(m)
        await s.commit()
        return m.id


async def _names(**params) -> list[str]:
    async with _api() as c:
        r = await c.get("/api/v1/managers", params=params)
        assert r.status_code == 200, r.text
        return sorted(m["full_name"] for m in r.json())


# --- Kontakt ---------------------------------------------------------------


@pytest.fixture
async def contacts() -> None:
    cid = await _company("Kontakt GmbH")
    await _manager(cid, "Nie Kontakt")
    await _manager(cid, "Frisch Kontakt", last_contact_at=NOW - dt.timedelta(days=10))
    await _manager(cid, "Alt Kontakt", last_contact_at=NOW - dt.timedelta(days=400))
    await _manager(cid, "Mittel Kontakt", last_contact_at=NOW - dt.timedelta(days=120))


async def test_without_any_contact(contacts) -> None:
    assert await _names(contacted="none") == ["Nie Kontakt"]


async def test_with_contact(contacts) -> None:
    assert await _names(contacted="with") == ["Alt Kontakt", "Frisch Kontakt", "Mittel Kontakt"]


async def test_no_contact_since_includes_the_never_contacted(contacts) -> None:
    """ "Kein Kontakt seit 6 Monaten": the stale relationships AND the ones
    that never started — both are people nobody spoke to in that time."""
    since = (NOW - dt.timedelta(days=182)).date().isoformat()
    assert await _names(no_contact_since=since) == ["Alt Kontakt", "Nie Kontakt"]
    since3 = (NOW - dt.timedelta(days=91)).date().isoformat()
    assert await _names(no_contact_since=since3) == ["Alt Kontakt", "Mittel Kontakt", "Nie Kontakt"]


async def test_a_contact_on_the_cutoff_day_counts_as_contact() -> None:
    cid = await _company("Stichtag AG")
    day = dt.date(2026, 5, 1)
    await _manager(cid, "Am Stichtag", last_contact_at=dt.datetime(2026, 5, 1, 9, 30, tzinfo=dt.UTC))
    await _manager(cid, "Am Vortag", last_contact_at=dt.datetime(2026, 4, 30, 23, 0, tzinfo=dt.UTC))
    assert await _names(no_contact_since=day.isoformat()) == ["Am Vortag"]


async def test_an_unknown_contact_choice_is_a_422() -> None:
    async with _api() as c:
        assert (await c.get("/api/v1/managers", params={"contacted": "maybe"})).status_code == 422
        assert (await c.get("/api/v1/managers", params={"no_contact_since": "letzte Woche"})).status_code == 422


# --- Bereich ---------------------------------------------------------------


@pytest.fixture
async def areas() -> None:
    cid = await _company("Bereich SE")
    await _manager(cid, "Head IT", role_title="Head of IT")
    await _manager(cid, "Leiter IT", role_title="IT-Leiter")
    await _manager(cid, "Cio", role_title="CIO")
    await _manager(cid, "Informatik", role_title="Leiterin", department="Wirtschaftsinformatik")
    await _manager(cid, "Mitarbeiter", role_title="Mitarbeiter Vertrieb")
    await _manager(cid, "Italien", role_title="Country Manager Italien")
    await _manager(cid, "Personal", role_title="Personalleiterin")
    await _manager(cid, "Kein Titel")


async def test_area_group_it_matches_words_not_letters(areas) -> None:
    """IT finds "IT", "IT-Leiter", "CIO", "Informatik" — never "Mitarbeiter"
    or "Italien", which merely contain the letters."""
    assert await _names(area_group="it") == ["Cio", "Head IT", "Informatik", "Leiter IT"]


async def test_area_group_vertrieb_and_hr(areas) -> None:
    assert await _names(area_group="vertrieb") == ["Mitarbeiter"]
    assert await _names(area_group="hr") == ["Personal"]


async def test_free_text_area_short_term_is_a_whole_word(areas) -> None:
    assert await _names(area="it") == ["Head IT", "Leiter IT"]


async def test_free_text_area_long_term_is_a_substring_of_role_or_department(areas) -> None:
    assert await _names(area="informatik") == ["Informatik"]
    assert await _names(area="LEITER") == ["Informatik", "Leiter IT", "Personal"]


async def test_free_text_area_takes_like_wildcards_literally(areas) -> None:
    assert await _names(area="%%%%") == []


async def test_an_unknown_area_group_is_a_422() -> None:
    async with _api() as c:
        assert (await c.get("/api/v1/managers", params={"area_group": "astrologie"})).status_code == 422


# --- Bundesland ------------------------------------------------------------


@pytest.fixture
async def places() -> None:
    munich = await _company("Isar GmbH", location="80331 München")
    nowhere = await _company("Ohne Ort GmbH")
    await _manager(nowhere, "Eigene PLZ Bayern", postal_code="80331")
    await _manager(nowhere, "Aschaffenburg", postal_code="63739")  # BY in a Hessian block
    await _manager(nowhere, "Offenbach", postal_code="63065")
    await _manager(munich, "Über Firma Bayern")  # no PLZ of their own → the company's
    await _manager(munich, "Eigene PLZ Berlin", postal_code="10115")  # own PLZ wins
    await _manager(nowhere, "Ohne PLZ")
    await _manager(nowhere, "Wien", postal_code="1010", country="Österreich")
    await _manager(nowhere, "Zürich", postal_code="8001", country="Schweiz")
    await _manager(nowhere, "Paris", postal_code="75001", country="Frankreich")
    await _manager(nowhere, "Grenze", postal_code="21039")  # HH and SH


async def test_land_by_own_postcode_and_company_fallback(places) -> None:
    assert await _names(land="BY") == ["Aschaffenburg", "Eigene PLZ Bayern", "Über Firma Bayern"]
    assert await _names(land="HE") == ["Offenbach"]
    assert await _names(land="BE") == ["Eigene PLZ Berlin"]


async def test_land_never_guesses_a_postcode_on_a_border(places) -> None:
    assert await _names(land="HH") == []
    assert await _names(land="SH") == []


async def test_austria_and_switzerland_by_country(places) -> None:
    assert await _names(land="AT") == ["Wien"]
    assert await _names(land="CH") == ["Zürich"]


async def test_a_foreign_five_digit_code_is_not_german(places) -> None:
    for land in ("BY", "BE", "HE", "NW", "BW", "SN"):
        assert "Paris" not in await _names(land=land)


async def test_the_header_counts_who_has_no_postcode(places) -> None:
    """The UI says how many a Land filter could not place — here "Ohne PLZ"
    only: everyone else has a PLZ (own or the company's) or a country."""
    async with _api() as c:
        r = await c.get("/api/v1/managers", params={"land": "BY"})
        assert r.headers["x-land-unknown-count"] == "1"
        plain = await c.get("/api/v1/managers")
        assert "x-land-unknown-count" not in plain.headers


async def test_an_unknown_land_is_a_422() -> None:
    async with _api() as c:
        assert (await c.get("/api/v1/managers", params={"land": "XX"})).status_code == 422


# --- together, and only this workspace -------------------------------------


async def test_filters_combine_with_and_and_with_stage() -> None:
    cid = await _company("Kombi AG", location="80331 München")
    await _manager(cid, "Treffer", role_title="CIO", postal_code="80331")
    await _manager(cid, "Falscher Bereich", role_title="CFO", postal_code="80331")
    await _manager(cid, "Falsches Land", role_title="CIO", postal_code="10115")
    await _manager(cid, "Kontakt neu", role_title="CIO", postal_code="80331", last_contact_at=NOW)
    await _manager(cid, "Lead", role_title="CIO", postal_code="80331", stage="bus_dev")
    since = (NOW - dt.timedelta(days=182)).date().isoformat()
    assert await _names(area_group="it", land="BY", no_contact_since=since, stage="manager") == ["Treffer"]
    assert await _names(area_group="it", land="BY", contacted="with") == ["Kontakt neu"]
    assert await _names(area="cio", land="BY", contacted="none", q="Lead") == ["Lead"]


async def test_filters_stay_inside_the_workspace() -> None:
    """Another workspace's manager matches every filter — and is not listed,
    not even through its company's PLZ, and not in the unknown count."""
    own = await _company("Eigen GmbH")
    await _manager(own, "Eigener", role_title="CIO", postal_code="80331")
    foreign = await _company("Fremd GmbH", tenant=OTHER, location="80331 München")
    await _manager(foreign, "Fremder", tenant=OTHER, role_title="CIO", postal_code="80331")
    await _manager(foreign, "Fremd ohne PLZ", tenant=OTHER, role_title="CIO")
    async with SessionLocal() as s:
        rows = await service.list_managers(
            s, tenant_id=TENANT, area_group="it", land="BY", contacted="none",
            no_contact_since=dt.date.today(),
        )
        assert [r.full_name for r in rows] == ["Eigener"]
        assert await service.count_land_unknown(s, tenant_id=TENANT) == 0
        other = await service.list_managers(s, tenant_id=OTHER, land="BY")
        assert sorted(r.full_name for r in other) == ["Fremd ohne PLZ", "Fremder"]
