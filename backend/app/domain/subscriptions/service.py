"""Is this workspace paid? The one definition, used by the HTTP gate and MCP."""

from __future__ import annotations

import datetime as dt
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.subscriptions.models import (
    PLAN_INTERNAL,
    PLAN_PAID,
    PLANS,
    TenantSubscription,
)
from app.domain.subscriptions.schemas import SubscriptionRead

_BERLIN = ZoneInfo("Europe/Berlin")


class PaymentRequired(Exception):
    """The workspace has no current subscription."""


def berlin_today() -> dt.date:
    return dt.datetime.now(_BERLIN).date()


def is_paid(row: TenantSubscription | None, *, today: dt.date | None = None) -> bool:
    if row is None:
        return False  # fail-closed: no row, no access
    if row.plan == PLAN_INTERNAL:
        return True
    if row.plan == PLAN_PAID and row.paid_until is not None:
        return row.paid_until >= (today or berlin_today())
    return False


async def get(session: AsyncSession, *, tenant_id: uuid.UUID) -> TenantSubscription | None:
    return (
        await session.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
        )
    ).scalar_one_or_none()


async def read(session: AsyncSession, *, tenant_id: uuid.UUID) -> SubscriptionRead:
    row = await get(session, tenant_id=tenant_id)
    return SubscriptionRead(
        paid=is_paid(row),
        plan=row.plan if row else None,
        paid_until=row.paid_until if row else None,
    )


async def ensure_paid(session: AsyncSession, *, tenant_id: uuid.UUID) -> None:
    if not is_paid(await get(session, tenant_id=tenant_id)):
        raise PaymentRequired()


async def set_subscription(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    plan: str,
    paid_until: dt.date | None,
    note: str | None = None,
) -> TenantSubscription:
    """Operator only. Does not commit."""
    if plan not in PLANS:
        raise ValueError(f"unknown plan {plan!r}")
    if plan == PLAN_PAID and paid_until is None:
        raise ValueError("a paid plan needs paid_until")
    row = await get(session, tenant_id=tenant_id)
    if row is None:
        row = TenantSubscription(tenant_id=tenant_id, plan=plan)
        session.add(row)
    row.plan = plan
    row.paid_until = paid_until if plan == PLAN_PAID else None
    if note is not None:
        row.note = note
    await session.flush()
    return row


async def revoke(session: AsyncSession, *, tenant_id: uuid.UUID) -> bool:
    """Operator only. Does not commit. True if there was a row."""
    result = await session.execute(
        delete(TenantSubscription).where(TenantSubscription.tenant_id == tenant_id)
    )
    return bool(result.rowcount)
