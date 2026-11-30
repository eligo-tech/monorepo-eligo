"""ELI-82: presenting a candidate puts the client's feedback on the calendar.

"Wenn ein Kandidat vorgestellt wird, sollte nach spätestens 2 Tagen eine
Wiedervorlage für das Feedback beim Kunden erscheinen."

When the process step `vorgestellt` gets its DONE date — the candidate was
actually presented, not merely planned — one open Wiedervorlage appears on
the mandate's client contact (`jobs.manager_id`; the candidate when the
mandate names nobody), due two working days after the presentation's day in
Berlin. It is tied to the process (`follow_ups.application_id`), so ticking
again or correcting the date moves it instead of adding a second one, and
taking the date away removes it while it is still open. A done one is
history and is never touched.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal, create_all
from app.domain.candidates.models import Candidate
from app.domain.common.enums import ApplicationStatus
from app.domain.companies.models import Company
from app.domain.followups.dates import add_working_days
from app.domain.followups.models import FollowUp
from app.domain.jobs.models import Job
from app.domain.managers.models import Manager
from app.domain.pipeline import service as pipeline
from app.domain.pipeline.models import Application

TENANT = settings.default_tenant_id
API = settings.api_v1_prefix

# Thursday 3 Dec 2026, 10:00 UTC (11:00 in Berlin).
THURSDAY = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _process(tenant_id: uuid.UUID = TENANT, *, with_manager: bool = True) -> dict:
    async with SessionLocal() as s:
        company = Company(tenant_id=tenant_id, name="SSI", is_client=True)
        cand = Candidate(tenant_id=tenant_id, full_name="Turgut Kaymal")
        s.add_all([company, cand])
        await s.flush()
        boss = None
        if with_manager:
            boss = Manager(tenant_id=tenant_id, company_id=company.id, full_name="Achim Dreyer")
            s.add(boss)
            await s.flush()
        job = Job(
            tenant_id=tenant_id, title="Data Engineer 1442", client_company_id=company.id,
            manager_id=boss.id if boss else None,
        )
        s.add(job)
        await s.flush()
        app = Application(
            tenant_id=tenant_id, candidate_id=cand.id, job_id=job.id, status=ApplicationStatus.PRESENTED,
        )
        s.add(app)
        await s.commit()
        return {"app": app.id, "manager": boss.id if boss else None, "candidate": cand.id, "job": job.id}


async def _follow_ups(tenant_id: uuid.UUID | None = None) -> list[FollowUp]:
    async with SessionLocal() as s:
        stmt = select(FollowUp).order_by(FollowUp.created_at)
        if tenant_id is not None:
            stmt = stmt.where(FollowUp.tenant_id == tenant_id)
        return list((await s.scalars(stmt)).all())


async def _present(app_id: uuid.UUID, body: dict):
    async with _api() as client:
        return await client.patch(f"{API}/pipeline/applications/{app_id}/steps/vorgestellt", json=body)


# --- the date ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "due"),
    [
        (dt.date(2026, 12, 3), dt.date(2026, 12, 7)),  # Thu → Mon, over the weekend
        (dt.date(2026, 12, 4), dt.date(2026, 12, 8)),  # Fri → Tue
        (dt.date(2026, 12, 1), dt.date(2026, 12, 3)),  # Tue → Thu
        (dt.date(2026, 12, 5), dt.date(2026, 12, 8)),  # Sat → Tue (Mon is day 1)
        (dt.date(2026, 12, 23), dt.date(2026, 12, 28)),  # Wed → Mon: 24 counts, 25/26 do not
    ],
)
def test_two_working_days(start: dt.date, due: dt.date) -> None:
    assert add_working_days(start, 2) == due


# --- the follow-up ----------------------------------------------------------


async def test_presenting_creates_one_follow_up_on_the_client_contact() -> None:
    await create_all()
    p = await _process()
    r = await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    assert r.status_code == 200, r.text

    rows = await _follow_ups()
    assert len(rows) == 1
    f = rows[0]
    assert f.manager_id == p["manager"] and f.candidate_id is None
    assert f.application_id == p["app"]
    assert f.due_date == dt.date(2026, 12, 7)  # Thursday + 2 working days = Monday
    assert f.status == "open"
    assert f.origin == "process"
    assert f.text == "Feedback Kunde zu Turgut Kaymal einholen (Data Engineer 1442)"

    async with _api() as client:
        listed = (await client.get(f"{API}/follow-ups")).json()
    assert [(x["origin"], x["application_id"], x["person_name"]) for x in listed] == [
        ("process", str(p["app"]), "Achim Dreyer")
    ]


async def test_the_day_is_berlins() -> None:
    """23:30 UTC on Thursday is already Friday in Berlin: presented Friday,
    due Tuesday."""
    await create_all()
    p = await _process()
    await _present(p["app"], {"done_at": "2026-12-03T23:30:00Z"})
    assert [f.due_date for f in await _follow_ups()] == [dt.date(2026, 12, 8)]


async def test_without_a_client_contact_it_goes_on_the_candidate() -> None:
    await create_all()
    p = await _process(with_manager=False)
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    rows = await _follow_ups()
    assert [(f.manager_id, f.candidate_id) for f in rows] == [(None, p["candidate"])]


async def test_a_planned_presentation_is_not_a_presentation() -> None:
    await create_all()
    p = await _process()
    r = await _present(p["app"], {"scheduled_at": THURSDAY.isoformat()})
    assert r.status_code == 200, r.text
    assert await _follow_ups() == []


async def test_other_steps_create_nothing() -> None:
    await create_all()
    p = await _process()
    async with _api() as client:
        r = await client.patch(
            f"{API}/pipeline/applications/{p['app']}/steps/interview", json={"done_at": THURSDAY.isoformat()}
        )
    assert r.status_code == 200, r.text
    assert await _follow_ups() == []


async def test_ticking_again_or_redating_moves_it_and_never_duplicates() -> None:
    await create_all()
    p = await _process()
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    await _present(p["app"], {"note": "per Mail"})  # an edit without a date
    assert [f.due_date for f in await _follow_ups()] == [dt.date(2026, 12, 7)]

    # The date was wrong: it was Tuesday.
    await _present(p["app"], {"done_at": "2026-12-01T09:00:00Z"})
    rows = await _follow_ups()
    assert [(f.due_date, f.status) for f in rows] == [(dt.date(2026, 12, 3), "open")]


async def test_unticking_removes_the_open_one() -> None:
    await create_all()
    p = await _process()
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    r = await _present(p["app"], {"clear": ["done_at"]})
    assert r.status_code == 200, r.text
    assert await _follow_ups() == []

    # Presented again later: a fresh one.
    await _present(p["app"], {"done_at": "2026-12-08T09:00:00Z"})
    assert [f.due_date for f in await _follow_ups()] == [dt.date(2026, 12, 10)]


async def test_a_done_one_is_never_touched() -> None:
    await create_all()
    p = await _process()
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    [f] = await _follow_ups()
    async with _api() as client:
        r = await client.patch(f"{API}/follow-ups/{f.id}", json={"status": "done"})
    assert r.status_code == 200, r.text

    await _present(p["app"], {"done_at": "2026-12-01T09:00:00Z"})  # re-dated
    await _present(p["app"], {"clear": ["done_at"]})  # un-ticked
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})  # ticked again
    rows = await _follow_ups()
    assert [(r.id, r.status, r.due_date) for r in rows] == [(f.id, "done", dt.date(2026, 12, 7))]


async def test_a_hand_made_follow_up_is_not_the_process_one() -> None:
    """Un-ticking removes only the follow-up the process made."""
    await create_all()
    p = await _process()
    async with _api() as client:
        r = await client.post(
            f"{API}/follow-ups",
            json={"manager_id": str(p["manager"]), "due_date": "2026-12-04", "text": "Feedback holen"},
        )
        assert r.status_code == 201, r.text
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    await _present(p["app"], {"clear": ["done_at"]})
    assert [(f.origin, f.text) for f in await _follow_ups()] == [("manual", "Feedback holen")]


async def test_another_workspace_neither_sees_nor_reaches_it() -> None:
    await create_all()
    other = uuid.uuid4()
    theirs = await _process(other)
    # Through the API (always this workspace): their process is not found.
    r = await _present(theirs["app"], {"done_at": THURSDAY.isoformat()})
    assert r.status_code == 404
    assert await _follow_ups() == []

    # Their own recruiter presents: the row is theirs, on their contact.
    async with SessionLocal() as s:
        await pipeline.set_step(
            s, tenant_id=other, application_id=theirs["app"], step_key="vorgestellt", done_at=THURSDAY,
        )
    rows = await _follow_ups()
    assert [(f.tenant_id, f.manager_id) for f in rows] == [(other, theirs["manager"])]
    async with _api() as client:
        assert (await client.get(f"{API}/follow-ups")).json() == []


async def test_erasing_the_candidate_takes_the_follow_up_naming_them(monkeypatch) -> None:
    """The follow-up sits on the client contact but its text names the
    candidate: it goes with the candidate's process."""
    from app.domain.erasure import service as erasure

    monkeypatch.setattr(settings, "suppression_key", "k" * 40)
    await create_all()
    p = await _process()
    await _present(p["app"], {"done_at": THURSDAY.isoformat()})
    async with SessionLocal() as s:
        req = await erasure.erase_candidate(
            s, tenant_id=TENANT, candidate_id=p["candidate"], confirm_name="Turgut Kaymal", reason="erasure",
            requested_on=dt.date(2026, 12, 4), actor_user_id="u", actor_name="A",
        )
        await s.commit()
    assert req.counts["follow_ups"] == 1
    assert await _follow_ups() == []
