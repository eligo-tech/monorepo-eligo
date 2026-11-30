"""ELI-72: a deleted (archived) candidate is gone from every place that lists
or finds candidates — the guard.

To the user "Löschen" IS deleting: the record waits up to 180 days for the
purge, but nobody may meet it again in that time. Two candidates with the
same surname sit in every list a person appears in — on one mandate, with a
follow-up, a client feedback note and a competing employer each. One is
archived. Every path below must show the live one (so the check is never
vacuous) and neither the id nor the name of the archived one.

A new list of candidates belongs in `PATHS`: if it is not here, nothing
proves it leaves archived people out.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from httpx import ASGITransport, AsyncClient

from app.actions import catalog  # noqa: F401 — registers the actions
from app.actions.core import REGISTRY, ActionContext
from app.core.auth import RECRUITER, Actor
from app.core.config import settings
from app.core.database import SessionLocal
from app.domain.candidates.models import Candidate
from app.domain.followups.models import FollowUp
from app.domain.jobs.models import Job
from app.domain.managers.models import ManagerInteraction
from app.domain.pipeline.models import Application
from app.domain.proposals.models import AgentProposal

API = settings.api_v1_prefix
T = settings.default_tenant_id
LIVE, GONE = "Lena Muster", "Arne Muster"


@pytest.fixture
async def world() -> dict:
    now = dt.datetime.now(dt.UTC)
    async with SessionLocal() as s:
        job = Job(tenant_id=T, title="Backend Mandat")
        live = Candidate(tenant_id=T, full_name=LIVE, email="lena@example.org", city="Berlin", work_permit="citizen",
                         skills=["python"], other_process_companies=["Konkurrenz AG"])
        gone = Candidate(tenant_id=T, full_name=GONE, email="arne@example.org", city="Berlin", work_permit="citizen",
                         skills=["python"], other_process_companies=["Konkurrenz AG"],
                         archived_at=now - dt.timedelta(days=1))
        s.add_all([job, live, gone])
        await s.flush()
        for person in (live, gone):
            s.add(Application(tenant_id=T, candidate_id=person.id, job_id=job.id))
            s.add(FollowUp(tenant_id=T, candidate_id=person.id, due_date=now.date(),
                           text=f"{person.full_name} anrufen"))
            s.add(ManagerInteraction(tenant_id=T, candidate_id=person.id, job_id=job.id,
                                     interaction_type="feedback", occurred_at=now,
                                     summary=f"Kunde mag {person.full_name}"))
            s.add(AgentProposal(tenant_id=T, kind="note", tool="notes.propose_candidate_note",
                                title=f"{person.full_name} · Notiz", asked_by_user_id="u",
                                args={"candidate_id": str(person.id), "summary": "x"}))
        await s.commit()
        return {"job": job.id, "live": live.id, "gone": gone.id}


def _api() -> AsyncClient:
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _http(method: str, path: str, body: dict | None = None) -> str:
    async with _api() as c:
        r = await c.request(method, f"{API}{path}", json=body)
    assert r.status_code == 200, (path, r.status_code, r.text)
    return r.text


async def _action(name: str, args: dict) -> str:
    actor = Actor(tenant_id=T, user_id="u", name="KI", role=RECRUITER, role_known=True,
                  kind="agent", client_id="c")
    async with SessionLocal() as s:
        out = await REGISTRY.invoke(name, ActionContext(session=s, actor=actor), args)
    return json.dumps(out.model_dump(mode="json"))


#: Every path that lists or finds candidates — HTTP for the UI, actions for
#: the MCP server (an AI client reads exactly these).
PATHS = {
    "GET /candidates": lambda w: _http("GET", "/candidates?limit=1000"),
    "GET /candidates/competing-employers": lambda w: _http("GET", "/candidates/competing-employers"),
    "GET /search (global search)": lambda w: _http("GET", "/search?q=Muster"),
    "GET /pipeline/processes (cockpit)": lambda w: _http("GET", "/pipeline/processes"),
    "GET /pipeline/applications": lambda w: _http("GET", "/pipeline/applications"),
    "GET /pipeline/board": lambda w: _http("GET", "/pipeline/board"),
    "POST /matching/job (incl. rejected)": lambda w: _http(
        "POST", "/matching/job", {"job_id": str(w["job"]), "include_rejected": True}),
    "GET /follow-ups (Wiedervorlagen)": lambda w: _http("GET", "/follow-ups?status=all"),
    "GET /jobs/{id}/feedback": lambda w: _http("GET", f"/jobs/{w['job']}/feedback"),
    "MCP candidates.list": lambda w: _action("candidates.list", {}),
    "MCP matching.for_job": lambda w: _action("matching.for_job", {"job_id": str(w["job"])}),
    "MCP pipeline.processes": lambda w: _action("pipeline.processes", {}),
    "GET /proposals (KI-Vorschläge)": lambda w: _http("GET", "/proposals"),
    "MCP proposals.list": lambda w: _action("proposals.list", {}),
}


@pytest.mark.parametrize("path", sorted(PATHS))
async def test_an_archived_candidate_is_in_no_list(world, path) -> None:
    text = await PATHS[path](world)
    # The live namesake is there: the path really lists people.
    assert str(world["live"]) in text or LIVE in text, f"{path} lists nobody — the check is vacuous"
    assert str(world["gone"]) not in text, f"{path} returns the archived candidate's id"
    assert GONE not in text, f"{path} names the archived candidate"


async def test_the_pool_counts_leave_the_archived_out(world) -> None:
    async with _api() as c:
        page = await c.get(f"{API}/candidates?limit=1")
        overview = await c.get(f"{API}/reporting/overview")
    assert page.headers["X-Total-Count"] == "1"
    assert overview.json()["summary"]["total_candidates"] == 1


@pytest.mark.parametrize("path", [
    "/candidates/{id}",
    "/candidates/{id}/interactions",
    "/candidates/{id}/cover-sheet/preview",
])
async def test_reading_an_archived_candidate_by_id_is_not_found(world, path) -> None:
    async with _api() as c:
        gone = await c.get(f"{API}{path.format(id=world['gone'])}")
        live = await c.get(f"{API}{path.format(id=world['live'])}")
    assert gone.status_code == 404, (path, gone.status_code, gone.text)
    assert live.status_code == 200, (path, live.status_code, live.text)


async def test_an_archived_candidate_cannot_be_edited_or_matched_by_id(world) -> None:
    async with _api() as c:
        patch = await c.patch(f"{API}/candidates/{world['gone']}", json={"city": "Köln"})
        pair = await c.get(f"{API}/matching/pair", params={"candidate_id": str(world["gone"]),
                                                            "job_id": str(world["job"])})
        note = await c.post(f"{API}/candidates/{world['gone']}/interactions",
                            json={"interaction_type": "note", "summary": "x"})
    assert patch.status_code == 404
    assert pair.status_code == 404
    assert note.status_code == 404


async def test_an_archived_candidate_cannot_be_put_on_a_mandate(world) -> None:
    async with _api() as c:
        r = await c.post(f"{API}/pipeline/applications",
                         json={"candidate_id": str(world["gone"]), "job_id": str(world["job"])})
    assert r.status_code == 404, r.text
