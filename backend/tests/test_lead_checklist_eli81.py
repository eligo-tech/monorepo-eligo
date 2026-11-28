"""ELI-81: the lead checklist — Kontaktanfrage · Anruf · E-Mail Vorstellung ·
Profile gesendet · FollowUp.

What these pin:

1. **A box ticks itself from the record.** No checklist table: each step is
   read off the notes (`manager_interactions`) and the Wiedervorlagen.
2. **Ticking by hand writes exactly one ordinary note** of that kind, by the
   person who ticked — so the history shows it and Tracking counts it.
3. **Ticking a box that is already done writes nothing.** There is no
   untick: a box backed by a real call or note cannot be undone here.
4. **A workspace sees only its own.**
"""

from __future__ import annotations

import datetime as dt
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import SessionLocal, create_all
from app.domain.activity import service as tracking
from app.domain.companies.models import Company
from app.domain.followups.models import FollowUp
from app.domain.managers import checklist
from app.domain.managers.models import Manager, ManagerInteraction

TENANT = settings.default_tenant_id
OTHER = uuid.UUID("00000000-0000-0000-0000-0000000000b2")
NOV = dt.datetime(2026, 11, 15, 12, tzinfo=dt.UTC)
API = settings.api_v1_prefix


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _lead(tenant: uuid.UUID = TENANT, name: str = "Ina Dorsch") -> uuid.UUID:
    async with SessionLocal() as s:
        company = Company(tenant_id=tenant, name=f"{name} GmbH")
        s.add(company)
        await s.flush()
        m = Manager(tenant_id=tenant, company_id=company.id, full_name=name, stage="bus_dev")
        s.add(m)
        await s.commit()
        return m.id


async def _note(manager_id: uuid.UUID, kind: str, *, outcome: str | None = None, tenant: uuid.UUID = TENANT,
                by: str | None = "Jonas", when: dt.datetime = NOV) -> None:
    async with SessionLocal() as s:
        s.add(ManagerInteraction(tenant_id=tenant, manager_id=manager_id, interaction_type=kind,
                                 occurred_at=when, outcome=outcome, actor_name=by, summary="x"))
        await s.commit()


def _done(steps: list[dict]) -> dict[str, bool]:
    return {s["key"]: s["done"] for s in steps}


async def _steps(manager_id: uuid.UUID, tenant: uuid.UUID = TENANT) -> list[dict]:
    async with SessionLocal() as s:
        return (await checklist.for_managers(s, tenant_id=tenant, manager_ids=[manager_id]))[manager_id]


async def test_the_five_steps_in_the_tickets_order() -> None:
    assert checklist.STEPS == ("contact_request", "call", "intro_email", "profiles_sent", "follow_up")


async def test_a_fresh_lead_has_nothing_ticked() -> None:
    await create_all()
    lead = await _lead()
    steps = await _steps(lead)
    assert [s["key"] for s in steps] == list(checklist.STEPS)
    assert not any(s["done"] for s in steps)


async def test_existing_notes_tick_the_right_boxes() -> None:
    await create_all()
    lead = await _lead()
    # A call that did not connect is no Anruf; a message is no Vorstellung.
    await _note(lead, "business_call", outcome="not_reached")
    await _note(lead, "na")
    await _note(lead, "message")
    assert not any(_done(await _steps(lead)).values())

    await _note(lead, "BD Call", by="Tobias")  # imported spelling, no outcome = reached
    await _note(lead, "Anonyme Profile gesendet")
    steps = await _steps(lead)
    assert _done(steps) == {
        "contact_request": False, "call": True, "intro_email": False, "profiles_sent": True, "follow_up": False,
    }
    call = next(s for s in steps if s["key"] == "call")
    assert call["by"] == "Tobias"
    assert call["at"].date() == NOV.date()


async def test_the_wrong_person_on_the_phone_is_no_anruf() -> None:
    """„Falsche Person / nicht mehr da“: the lead was not spoken to."""
    await create_all()
    lead = await _lead()
    await _note(lead, "business_call", outcome="wrong_person")
    assert _done(await _steps(lead))["call"] is False


async def test_a_reached_outcome_ticks_the_call() -> None:
    await create_all()
    lead = await _lead()
    await _note(lead, "business_call", outcome="call_back")
    assert _done(await _steps(lead))["call"] is True


async def test_a_done_wiedervorlage_ticks_follow_up_an_open_one_does_not() -> None:
    await create_all()
    lead = await _lead()
    async with SessionLocal() as s:
        s.add(FollowUp(tenant_id=TENANT, manager_id=lead, due_date=dt.date(2026, 11, 20), text="Nachfassen"))
        await s.commit()
    assert _done(await _steps(lead))["follow_up"] is False
    async with SessionLocal() as s:
        f = await s.scalar(select(FollowUp).where(FollowUp.manager_id == lead))
        f.status = "done"
        f.done_at = NOV
        f.done_by_name = "Xaver"
        await s.commit()
    step = next(s for s in await _steps(lead) if s["key"] == "follow_up")
    assert step["done"] is True and step["by"] == "Xaver"


async def test_a_manual_tick_writes_exactly_one_note_and_counts_in_tracking() -> None:
    await create_all()
    lead = await _lead()
    async with _api() as client:
        first = await client.post(f"{API}/managers/{lead}/checklist/contact_request")
        assert first.status_code == 201, first.text
        assert _done(first.json()["steps"])["contact_request"] is True
        # Ticked again (a double click, a second tab): nothing new is written.
        again = await client.post(f"{API}/managers/{lead}/checklist/contact_request")
        assert again.status_code == 200, again.text
        history = (await client.get(f"{API}/managers/{lead}/interactions")).json()
    assert [h["interaction_type"] for h in history] == ["contact_request"]
    assert history[0]["summary"]
    async with SessionLocal() as s:
        n = await s.scalar(select(func.count()).select_from(ManagerInteraction).where(
            ManagerInteraction.manager_id == lead))
        panel = await tracking.tracking(s, tenant_id=TENANT, period="monat")
    assert n == 1
    contact_points = next(k for k in panel["kpis"] if k["key"] == "contact_points")
    assert contact_points["ist"] == 1


async def test_a_manual_call_tick_is_a_business_call() -> None:
    await create_all()
    lead = await _lead()
    async with _api() as client:
        r = await client.post(f"{API}/managers/{lead}/checklist/call")
        assert r.status_code == 201, r.text
    async with SessionLocal() as s:
        panel = await tracking.tracking(s, tenant_id=TENANT, period="monat")
    assert next(k for k in panel["kpis"] if k["key"] == "business_calls")["ist"] == 1


async def test_every_step_can_be_ticked_by_hand_and_reads_back() -> None:
    await create_all()
    lead = await _lead()
    async with _api() as client:
        for key in checklist.STEPS:
            r = await client.post(f"{API}/managers/{lead}/checklist/{key}")
            assert r.status_code == 201, (key, r.text)
        got = await client.get(f"{API}/managers/{lead}/checklist")
    assert got.status_code == 200
    assert all(_done(got.json()["steps"]).values())


async def test_an_unknown_step_is_refused() -> None:
    await create_all()
    lead = await _lead()
    async with _api() as client:
        r = await client.post(f"{API}/managers/{lead}/checklist/coffee")
    assert r.status_code == 422


async def test_a_workspace_sees_only_its_own() -> None:
    await create_all()
    mine = await _lead()
    theirs = await _lead(OTHER, "Fremd Person")
    await _note(theirs, "contact_request", tenant=OTHER)
    # Their note on MY lead's id cannot exist; their lead is invisible to me.
    async with SessionLocal() as s:
        mine_view = await checklist.for_managers(s, tenant_id=TENANT, manager_ids=[mine, theirs])
    assert theirs not in mine_view
    assert not any(st["done"] for st in mine_view[mine])
    async with _api() as client:
        assert (await client.get(f"{API}/managers/{theirs}/checklist")).status_code == 404
        assert (await client.post(f"{API}/managers/{theirs}/checklist/call")).status_code == 404
    async with SessionLocal() as s:
        n = await s.scalar(select(func.count()).select_from(ManagerInteraction).where(
            ManagerInteraction.manager_id == theirs))
    assert n == 1


async def test_the_leads_list_carries_each_rows_checklist() -> None:
    await create_all()
    lead = await _lead()
    await _note(lead, "profiles_sent")
    async with _api() as client:
        r = await client.get(f"{API}/hub/call-list/contacts")
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["rows"] if x["manager_id"] == str(lead))
    assert [s["key"] for s in row["checklist"]] == list(checklist.STEPS)
    assert _done(row["checklist"])["profiles_sent"] is True
