"""`scripts/set_subscription.py` — how a paid invoice unlocks a workspace."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.database import AdminSessionLocal
from app.domain.subscriptions import service as subscriptions
from app.domain.tenants import service as tenants
from scripts import set_subscription as script


async def _tenant(org: str = "org_customer"):
    async with AdminSessionLocal() as db:
        return (await tenants.get_or_create(db, clerk_org_id=org, name="Kunde GmbH")).id


async def test_paid_until_unlocks_and_revoke_locks() -> None:
    tenant_id = await _tenant()
    line = await script.apply("org_customer", paid_until=dt.date(2030, 1, 31), note="RE-2026-001")
    assert "2030-01-31" in line
    async with AdminSessionLocal() as db:
        row = await subscriptions.get(db, tenant_id=tenant_id)
        assert subscriptions.is_paid(row, today=dt.date(2030, 1, 31))
        assert not subscriptions.is_paid(row, today=dt.date(2030, 2, 1))
        assert row.note == "RE-2026-001"

    await script.apply("org_customer", revoke=True)
    async with AdminSessionLocal() as db:
        assert await subscriptions.get(db, tenant_id=tenant_id) is None


async def test_internal_never_expires() -> None:
    tenant_id = await _tenant()
    await script.apply("org_customer", internal=True)
    async with AdminSessionLocal() as db:
        row = await subscriptions.get(db, tenant_id=tenant_id)
        assert row.plan == "internal" and subscriptions.is_paid(row, today=dt.date(2099, 1, 1))


async def test_an_unadmitted_org_is_refused_not_created() -> None:
    with pytest.raises(SystemExit, match="no workspace"):
        await script.apply("org_nobody", paid_until=dt.date(2030, 1, 1))


async def test_a_user_id_is_refused() -> None:
    with pytest.raises(SystemExit, match="org_"):
        await script.apply("user_2abc", paid_until=dt.date(2030, 1, 1))


async def test_list_shows_every_workspace_and_its_state() -> None:
    await _tenant("org_paid")
    await _tenant("org_unpaid")
    await script.apply("org_paid", paid_until=dt.date(2030, 1, 31))
    out = "\n".join(await script.listing())
    assert "org_paid" in out and "bezahlt bis 2030-01-31" in out
    assert "org_unpaid" in out and "GESPERRT" in out
