"""Unlock or lock a workspace — the paywall's operator door.

Every workspace pays (decision 2026-12-08). Until a payment provider is wired,
an invoice being paid is recorded here, by hand, against the OWNER connection:
the application role may only read `tenant_subscriptions`.

    # who is paid, who is locked
    .venv/bin/python -m scripts.set_subscription --list

    # paid through the end of January (inclusive, Berlin date)
    .venv/bin/python -m scripts.set_subscription org_2abc… --paid-until 2027-01-31 --note "RE-2026-014"

    # Eligo's own workspace: never expires
    .venv/bin/python -m scripts.set_subscription org_2abc… --internal

    # lock it now
    .venv/bin/python -m scripts.set_subscription org_2abc… --revoke

The org id is the Clerk organization id (`org_…`), as `provision_tenant --list`
prints it. Never creates a workspace: admission stays `provision_tenant`.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt

from sqlalchemy import select, text

from app.core.config import settings
from app.core.database import AdminSessionLocal
from app.domain.subscriptions import service as subscriptions
from app.domain.subscriptions.models import PLAN_INTERNAL, PLAN_PAID, TenantSubscription
from app.domain.tenants import service as tenants
from app.domain.tenants.models import Tenant

# FORCE RLS binds the owner too: pin the workspace being written. Not
# `auth._set_tenant_guc` — that also drops to the app role, which may only read.
_PIN = "SELECT set_config('app.current_tenant', :t, true)"


async def _pin(db, tenant_id) -> None:  # noqa: ANN001
    if settings.is_postgres:
        await db.execute(text(_PIN), {"t": str(tenant_id)})


async def apply(
    org_id: str,
    *,
    paid_until: dt.date | None = None,
    internal: bool = False,
    revoke: bool = False,
    note: str | None = None,
) -> str:
    if not org_id.startswith("org_"):
        raise SystemExit(f"{org_id!r} is not a Clerk organization id (org_…)")
    if sum([paid_until is not None, internal, revoke]) != 1:
        raise SystemExit("give exactly one of --paid-until, --internal, --revoke")
    async with AdminSessionLocal() as db:
        tenant = await tenants.get(db, clerk_org_id=org_id)
        if tenant is None:
            raise SystemExit(
                f"{org_id}: no workspace. Admit it first with "
                f"`python -m scripts.provision_tenant {org_id}`."
            )
        await _pin(db, tenant.id)
        if revoke:
            had = await subscriptions.revoke(db, tenant_id=tenant.id)
            await db.commit()
            return f"LOCKED: {org_id} ({tenant.name or '—'})" + ("" if had else " — had no subscription")
        plan = PLAN_INTERNAL if internal else PLAN_PAID
        await subscriptions.set_subscription(
            db, tenant_id=tenant.id, plan=plan, paid_until=paid_until, note=note
        )
        await db.commit()
    state = "intern, unbefristet" if paid_until is None else f"bezahlt bis {paid_until.isoformat()}"
    return f"{org_id} ({tenant.name or '—'}): {state}"


async def listing() -> list[str]:
    async with AdminSessionLocal() as db:
        workspaces = (await db.execute(select(Tenant).order_by(Tenant.created_at))).scalars().all()
        lines = []
        for t in workspaces:
            await _pin(db, t.id)
            row = (
                await db.execute(
                    select(TenantSubscription).where(TenantSubscription.tenant_id == t.id)
                )
            ).scalar_one_or_none()
            if row is not None and row.plan == PLAN_INTERNAL:
                state = "intern, unbefristet"
            elif row is not None and row.paid_until is not None and subscriptions.is_paid(row):
                state = f"bezahlt bis {row.paid_until.isoformat()}"
            elif row is not None and row.paid_until is not None:
                state = f"GESPERRT (abgelaufen {row.paid_until.isoformat()})"
            else:
                state = "GESPERRT"
            note = f"  · {row.note}" if row is not None and row.note else ""
            lines.append(f"  {t.clerk_org_id:34} {t.name or '—':24} {state}{note}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description="Unlock or lock a workspace (paywall).")
    parser.add_argument("org_id", nargs="?")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--paid-until", type=dt.date.fromisoformat)
    parser.add_argument("--internal", action="store_true")
    parser.add_argument("--revoke", action="store_true")
    parser.add_argument("--note")
    args = parser.parse_args()
    if args.list:
        print("\n".join(asyncio.run(listing())) or "no workspaces.")
        return
    if not args.org_id:
        parser.error("org_id is required unless --list")
    print(
        asyncio.run(
            apply(
                args.org_id,
                paid_until=args.paid_until,
                internal=args.internal,
                revoke=args.revoke,
                note=args.note,
            )
        )
    )


if __name__ == "__main__":
    main()
