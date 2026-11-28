"""ELI-80: „Bei Notiz ‚nicht erreicht‘ soll keine weitere Eingabe erforderlich sein.“

A not-reached note — the kind `na`, or a call whose outcome is
`not_reached` (the Leads row's „Anruf loggen“) — is saved without a word,
and Tracking (ELI-64) never counts it: not as a Kontaktpunkt, not as a
Business Call. Mirrors frontend `ui/notReachedEli80.test.tsx`.
"""

from __future__ import annotations

import datetime as dt
import uuid

from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.core.database import SessionLocal, create_all
from app.domain.activity import service
from app.domain.companies.models import Company
from app.domain.managers.models import Manager

TENANT = settings.default_tenant_id
NOV = dt.datetime(2026, 11, 15, 12, tzinfo=dt.UTC)


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _a_lead() -> uuid.UUID:
    async with SessionLocal() as session:
        company = Company(tenant_id=TENANT, name="Ruf GmbH")
        session.add(company)
        await session.flush()
        manager = Manager(tenant_id=TENANT, company_id=company.id, full_name="Ina Ruf", stage="bus_dev")
        session.add(manager)
        await session.commit()
        return manager.id


async def _kpi(key: str) -> int:
    async with SessionLocal() as s:
        panel = await service.tracking(s, tenant_id=TENANT, period="monat", at=NOV)
    return next(k for k in panel["kpis"] if k["key"] == key)["ist"]


async def _log(client: AsyncClient, manager_id: uuid.UUID, body: dict) -> dict:
    r = await client.post(
        f"{settings.api_v1_prefix}/managers/{manager_id}/interactions",
        json={"occurred_at": NOV.isoformat(), **body},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_a_not_reached_note_is_saved_without_text_and_never_counted() -> None:
    await create_all()
    lead = await _a_lead()
    async with _api() as client:
        empty = await _log(client, lead, {"interaction_type": "na", "summary": ""})
        missing = await _log(client, lead, {"interaction_type": "na"})
    assert empty["summary"] in ("", None)
    assert missing["summary"] is None
    assert await _kpi("contact_points") == 0
    assert await _kpi("business_calls") == 0


async def test_a_call_logged_as_not_reached_is_no_contact_point_and_no_call() -> None:
    """The Leads row files its calls as `business_call` + an outcome. A call
    that did not connect is the same unanswered call as `na` and must count
    the same: not at all."""
    await create_all()
    lead = await _a_lead()
    async with _api() as client:
        for outcome in ("not_reached", "voicemail"):
            await _log(client, lead, {"interaction_type": "business_call", "summary": "", "outcome": outcome})
        # A call that did connect still counts, text or not.
        await _log(client, lead, {"interaction_type": "business_call", "summary": "", "outcome": "call_back",
                                  "next_action_at": "2026-11-20T08:00:00Z"})
    assert await _kpi("contact_points") == 1
    assert await _kpi("business_calls") == 1


async def test_an_old_voicemail_row_is_not_counted_either() -> None:
    """New calls sent as `voicemail` are filed as `not_reached`; rows written
    before ELI-35 still hold `voicemail` and must count the same."""
    from app.domain.managers.models import ManagerInteraction

    await create_all()
    lead = await _a_lead()
    async with SessionLocal() as s:
        s.add(ManagerInteraction(tenant_id=TENANT, manager_id=lead, interaction_type="business_call",
                                 occurred_at=NOV, outcome="voicemail"))
        await s.commit()
    assert await _kpi("contact_points") == 0
    assert await _kpi("business_calls") == 0


async def test_a_not_reached_call_does_not_move_the_contact_date() -> None:
    """„Letzter Kontakt“ follows the same rule as Kontaktpunkte."""
    await create_all()
    lead = await _a_lead()
    async with _api() as client:
        await _log(client, lead, {"interaction_type": "business_call", "summary": "", "outcome": "not_reached"})
        profile = await client.get(f"{settings.api_v1_prefix}/managers/{lead}")
        assert profile.json()["last_contact_at"] is None
        await _log(client, lead, {"interaction_type": "business_call", "summary": "", "outcome": "meeting_booked"})
        profile = await client.get(f"{settings.api_v1_prefix}/managers/{lead}")
    assert (profile.json()["last_contact_at"] or "").startswith("2026-11-15")
