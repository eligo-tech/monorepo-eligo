"""ELI-83: "Angelegt von" on mandates — who brought the job in.

Mandates stay visible to the whole workspace; "freigeben" means the list says
who added each one. `Job` carries `CreatedByMixin` since ELI-64, so the column
is stamped at INSERT; this makes it readable and filterable, exactly like the
leads, managers and companies of ELI-69:

  * `JobRead` carries `created_by_user_id` / `created_by_name`;
  * `GET /jobs?created_by=<user id>|me` narrows the list, inside the workspace;
  * `GET /jobs/creators` lists the choices — this workspace's accounts only.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.auth import ADMIN, Actor, get_current_actor
from app.core.config import settings
from app.core.context import ActorRef, current_actor_var
from app.core.database import SessionLocal
from app.domain.jobs.models import Job

DEFAULT = settings.default_tenant_id
OTHER = uuid.uuid4()
API = settings.api_v1_prefix
JONAS = "user_jonas"
XAVER = "user_xaver"
STRANGER = "user_stranger"


@pytest.fixture(autouse=True)
def _no_ambient_actor():
    token = current_actor_var.set(None)
    yield
    current_actor_var.reset(token)


def _as(user_id: str | None, name: str, tenant: uuid.UUID = DEFAULT) -> None:
    from app.core import auth
    from app.main import app

    async def actor() -> Actor:
        return auth._remembered(
            Actor(tenant_id=tenant, user_id=user_id, name=name, role=ADMIN, role_known=True)
        )

    app.dependency_overrides[get_current_actor] = actor


@pytest.fixture
def api():
    from app.main import app

    yield lambda: AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    app.dependency_overrides.pop(get_current_actor, None)


async def _seed() -> None:
    """Two people in this workspace, one in another, one mandate by nobody."""

    async def add(title: str, tenant: uuid.UUID, by: str | None, name: str) -> None:
        token = current_actor_var.set(ActorRef(user_id=by, name=name))
        try:
            async with SessionLocal() as s:
                s.add(Job(tenant_id=tenant, title=title, status="active"))
                await s.commit()
        finally:
            current_actor_var.reset(token)

    await add("Java Jonas", DEFAULT, JONAS, "Jonas")
    await add("Python Jonas", DEFAULT, JONAS, "Jonas")
    await add("SAP Xaver", DEFAULT, XAVER, "Xaver")
    await add("Import", DEFAULT, None, "")
    await add("Fremd", OTHER, STRANGER, "Fremd")


async def test_plus_mandat_records_who_brought_it(api) -> None:
    _as(JONAS, "Jonas")
    async with api() as c:
        r = await c.post(f"{API}/jobs", json={"title": "Senior Java Entwickler"})
        one = await c.get(f"{API}/jobs/{r.json()['id']}")
    assert r.status_code == 201, r.text
    assert (r.json()["created_by_user_id"], r.json()["created_by_name"]) == (JONAS, "Jonas")
    assert one.json()["created_by_name"] == "Jonas"


async def test_the_list_carries_the_creator(api) -> None:
    await _seed()
    _as(XAVER, "Xaver")
    async with api() as c:
        rows = (await c.get(f"{API}/jobs")).json()
    assert {r["title"]: r["created_by_name"] for r in rows} == {
        "Java Jonas": "Jonas", "Python Jonas": "Jonas", "SAP Xaver": "Xaver", "Import": None,
    }


async def test_jobs_filter_by_creator_and_me(api) -> None:
    await _seed()
    _as(JONAS, "Jonas")
    async with api() as c:
        mine = (await c.get(f"{API}/jobs", params={"created_by": "me"})).json()
        xaver = (await c.get(f"{API}/jobs", params={"created_by": XAVER})).json()
        active_mine = (await c.get(f"{API}/jobs", params={"created_by": "me", "status": "active"})).json()
    assert [r["title"] for r in mine] == ["Java Jonas", "Python Jonas"]
    assert [r["title"] for r in xaver] == ["SAP Xaver"]
    assert [r["title"] for r in active_mine] == ["Java Jonas", "Python Jonas"]


async def test_me_without_an_account_matches_nobody(api) -> None:
    await _seed()
    _as(None, "Demo")
    async with api() as c:
        rows = (await c.get(f"{API}/jobs", params={"created_by": "me"})).json()
    assert rows == []


async def test_the_creator_choices_are_this_workspaces_people_only(api) -> None:
    await _seed()
    _as(JONAS, "Jonas")
    async with api() as c:
        r = await c.get(f"{API}/jobs/creators")
    assert r.status_code == 200, r.text
    assert r.json() == [{"user_id": JONAS, "name": "Jonas"}, {"user_id": XAVER, "name": "Xaver"}]


async def test_a_creator_from_another_workspace_never_shows(api) -> None:
    await _seed()
    _as(JONAS, "Jonas")
    async with api() as c:
        rows = (await c.get(f"{API}/jobs", params={"created_by": STRANGER})).json()
    assert rows == []
