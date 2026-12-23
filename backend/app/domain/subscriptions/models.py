"""One row per workspace: has it paid, and until when.

No row = unpaid. The gate (`core/auth.get_current_actor`) reads this on every
request; only the operator writes it (`scripts/set_subscription.py`, later a
payment-provider webhook) — the application role may only SELECT, so no code
path a workspace can reach can mark itself paid (migration 0093).
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Date, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.domain.common.mixins import IDMixin, TenantMixin, TimestampMixin

#: Paid until `paid_until` (inclusive, Berlin date).
PLAN_PAID = "paid"
#: Eligo's own workspace: never expires.
PLAN_INTERNAL = "internal"
PLANS = frozenset({PLAN_PAID, PLAN_INTERNAL})


class TenantSubscription(Base, IDMixin, TenantMixin, TimestampMixin):
    __tablename__ = "tenant_subscriptions"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_tenant_subscriptions_tenant"),)

    plan: Mapped[str] = mapped_column(String(20), nullable=False)
    paid_until: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    #: Operator's note — invoice number, contract. Never shown to the workspace.
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: For the payment provider, once there is one (Stripe customer/subscription).
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    provider_customer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    provider_subscription_id: Mapped[str | None] = mapped_column(String(120), nullable=True)


def app_role_privileges(role: str) -> list[str]:
    """The runtime role may READ its workspace's subscription, never write it:
    a request handler that could insert or extend a row would let a workspace
    pay itself. Only the owner connection (`scripts/set_subscription.py`)
    writes. Applied by migration 0093 and by `scripts/apply_rls.py` after its
    blanket DML grant (which would otherwise undo it). Proved in
    tests/test_rls_postgres.py.
    """
    return [f'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON tenant_subscriptions FROM "{role}"']
