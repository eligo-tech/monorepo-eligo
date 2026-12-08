"""Every workspace pays. Enforced by behaviour over the whole app, not by grep.

The gate sits in `get_current_actor`, so a route is paid-only the moment it
depends on it — directly or through `get_current_tenant` / `require_admin`.
A few routes must stay open to an unpaid workspace and use
`get_current_actor_unpaid` instead; they are DECLARED below, so a route that
slips onto the unpaid dependency without being declared fails this file, and
so does a declared one that was never wired up.

The behavioural half attacks EVERY paid route with a valid session for an
admitted workspace that has not paid, and requires 402.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.core.config import settings

# Open to an unpaid workspace, each for a reason that outranks payment.
DECLARED_UNPAID_ROUTES: set[tuple[str, str]] = {
    # The 402 screen must be able to say why, and until when it was paid.
    ("GET", "/billing/subscription"),
    # GDPR Art. 17: the workspace is the controller and owes erasure whether
    # or not it pays us. Locking it out would make us the reason it cannot.
    ("POST", "/erasure/candidates/{candidate_id}"),
    ("POST", "/erasure/managers/{manager_id}"),
    ("GET", "/erasure/requests"),
}

_ORG = "org_paywall_test"


def _api_routes(router):
    for route in getattr(router, "routes", []):
        if isinstance(route, APIRoute):
            yield route
        else:
            inner = getattr(route, "original_router", None)
            if inner is not None:
                yield from _api_routes(inner)


def _calls(dependant) -> set[str]:
    """Every dependency in the tree, by function name."""
    names: set[str] = set()
    for dep in dependant.dependencies:
        name = getattr(getattr(dep, "call", None), "__name__", None)
        if name:
            names.add(name)
        names |= _calls(dep)
    return names


def _routes_reaching(app, name: str) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in _api_routes(app):
        if name in _calls(route.dependant):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                found.add((method, route.path))
    return found


def _paid_routes(app) -> set[tuple[str, str]]:
    return _routes_reaching(app, "get_current_actor")


def test_the_declared_unpaid_set_matches_the_wiring() -> None:
    from app.main import app

    unpaid = _routes_reaching(app, "get_current_actor_unpaid") - _paid_routes(app)
    assert unpaid == DECLARED_UNPAID_ROUTES


def test_the_paid_set_is_the_whole_product() -> None:
    """A sanity floor: if this drops, the gate came unwired somewhere."""
    from app.main import app

    paid = _paid_routes(app)
    assert len(paid) > 100
    for must in [("GET", "/hub/search"), ("GET", "/candidates"), ("GET", "/jobs")]:
        assert must in paid, must


async def _tenant(*, plan: str | None, paid_until: dt.date | None = None):
    from app.core.database import AdminSessionLocal
    from app.domain.subscriptions import service as subscriptions
    from app.domain.tenants import service as tenants

    async with AdminSessionLocal() as db:
        tenant = await tenants.get_or_create(db, clerk_org_id=_ORG, name="paywall")
        if plan is not None:
            await subscriptions.set_subscription(
                db, tenant_id=tenant.id, plan=plan, paid_until=paid_until, note="test"
            )
            await db.commit()
        return tenant.id


@pytest.fixture
def signed_in(monkeypatch):
    from app.core import auth as auth_module

    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(
        auth_module,
        "verify_token",
        lambda _t: {"org_id": _ORG, "sub": "user_1", "org_role": "org:admin"},
    )


async def _call(method: str, path: str):
    from app.main import app

    url = settings.api_v1_prefix + path.replace("{", "").replace("}", "")
    # Every path parameter gets a syntactically valid UUID: the gate must
    # answer before any parameter is even looked at.
    for part in path.split("/"):
        if part.startswith("{"):
            url = url.replace(part.strip("{}"), str(uuid.uuid4()), 1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.request(
            method, url, json={}, headers={"Authorization": "Bearer session"}
        )


def _all_paid_routes() -> list[tuple[str, str]]:
    from app.main import app

    return sorted(_paid_routes(app))


@pytest.mark.parametrize(("method", "path"), _all_paid_routes())
async def test_an_unpaid_workspace_is_refused_everywhere(method, path, signed_in) -> None:
    await _tenant(plan=None)
    resp = await _call(method, path)
    assert resp.status_code == 402, f"{method} {path} answered {resp.status_code}"
    assert resp.json()["detail"]["code"] == "payment_required"


async def test_an_expired_subscription_is_refused(signed_in) -> None:
    await _tenant(plan="paid", paid_until=dt.date(2020, 1, 31))
    assert (await _call("GET", "/candidates")).status_code == 402


async def test_a_paid_workspace_gets_in(signed_in) -> None:
    await _tenant(plan="paid", paid_until=dt.date.today() + dt.timedelta(days=30))
    assert (await _call("GET", "/candidates")).status_code == 200


async def test_paid_until_today_still_counts(signed_in) -> None:
    from app.domain.subscriptions.service import berlin_today

    await _tenant(plan="paid", paid_until=berlin_today())
    assert (await _call("GET", "/candidates")).status_code == 200


async def test_an_internal_workspace_never_expires(signed_in) -> None:
    await _tenant(plan="internal")
    assert (await _call("GET", "/candidates")).status_code == 200


async def test_an_unpaid_workspace_still_reads_its_subscription(signed_in) -> None:
    await _tenant(plan="paid", paid_until=dt.date(2020, 1, 31))
    resp = await _call("GET", "/billing/subscription")
    assert resp.status_code == 200
    body = resp.json()
    assert body["paid"] is False
    assert body["paid_until"] == "2020-01-31"


async def test_an_unpaid_workspace_can_still_erase(signed_in) -> None:
    await _tenant(plan=None)
    resp = await _call("GET", "/erasure/requests")
    assert resp.status_code == 200


async def test_revoking_closes_the_gate(signed_in) -> None:
    from app.core.database import AdminSessionLocal
    from app.domain.subscriptions import service as subscriptions

    tenant_id = await _tenant(plan="internal")
    async with AdminSessionLocal() as db:
        await subscriptions.revoke(db, tenant_id=tenant_id)
        await db.commit()
    assert (await _call("GET", "/candidates")).status_code == 402


async def test_paid_plan_needs_a_date() -> None:
    from app.core.database import AdminSessionLocal
    from app.domain.subscriptions import service as subscriptions

    async with AdminSessionLocal() as db:
        with pytest.raises(ValueError):
            await subscriptions.set_subscription(
                db, tenant_id=uuid.uuid4(), plan="paid", paid_until=None
            )


async def test_auth_disabled_is_not_gated() -> None:
    """The local demo and the rest of the suite run without Clerk."""
    assert (await _call("GET", "/candidates")).status_code == 200
