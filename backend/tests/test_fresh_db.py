"""The per-test reset (`conftest._fresh_db`): it copies one empty schema
back instead of rebuilding it, so every test must still get an empty, whole one.
Each pair runs in file order: the first leaves a mess, the second looks."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from app.core.database import SessionLocal, admin_engine
from app.domain.tenants.models import Tenant

pytestmark = pytest.mark.skipif(admin_engine.dialect.name != "sqlite", reason="the SQLite reset")


async def _tenants() -> int:
    async with SessionLocal() as s:
        return await s.scalar(select(func.count()).select_from(Tenant))


@pytest.mark.parametrize("_run", [1, 2])
async def test_rows_of_one_test_are_gone_in_the_next(_run) -> None:
    assert await _tenants() == 0
    async with SessionLocal() as s:
        s.add(Tenant(clerk_org_id="org_left_behind"))
        await s.commit()
    assert await _tenants() == 1


@pytest.mark.parametrize("_run", [1, 2])
async def test_a_table_one_test_dropped_is_back_in_the_next(_run) -> None:
    assert await _tenants() == 0
    async with admin_engine.begin() as conn:
        await conn.execute(text("DROP TABLE tenants"))


@pytest.mark.parametrize("_run", [1, 2])
async def test_a_column_one_test_added_is_gone_in_the_next(_run) -> None:
    async with admin_engine.begin() as conn:
        columns = [row[1] for row in await conn.execute(text("PRAGMA table_info(tenants)"))]
        assert "left_behind" not in columns
        await conn.execute(text("ALTER TABLE tenants ADD COLUMN left_behind TEXT"))


@pytest.mark.parametrize("_run", [1, 2])
async def test_receipts_are_emptied_and_stay_append_only(_run) -> None:
    async with admin_engine.begin() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM receipts")) == 0
        triggers = await conn.scalar(text(
            "SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'receipts'"
        ))
        assert triggers >= 2  # no UPDATE, no DELETE
