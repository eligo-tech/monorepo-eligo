"""The paywall: `tenant_subscriptions`, one row per workspace that has paid.

No row = unpaid = 402 on every user route (`core/auth.get_current_actor`)
and every MCP call. Classification: tenant record (commercial), no personal
data. Fail-closed RLS like every tenant table, applied outside the create
branch (see 0076). The application role may only SELECT: only the owner
connection (`scripts/set_subscription.py`) writes, so no request can make a
workspace paid.

Eligo's own workspace ("HR test", org_3LBqtyfkoSoMyCQA8y0uyhHKYAA) gets plan
`internal` here, in the same deploy, so it is never locked out. Every other
workspace — Panam included — is unpaid from this migration on (decision
2026-12-08).

Revision ID: 0093
Revises: 0092
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0093"
down_revision: str | None = "0092"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "tenant_subscriptions"
_PREDICATE = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"
_INTERNAL_ORG = "org_3LBqtyfkoSoMyCQA8y0uyhHKYAA"

# Frozen copies (a migration must not import code that may change later).
_PLATFORM_ROLES = frozenset({
    "anon", "authenticated", "service_role", "authenticator", "postgres",
    "supabase_admin", "dashboard_user", "pgbouncer",
})


def _app_roles(bind) -> list[str]:  # noqa: ANN001
    """Whoever may insert receipts — the application role(s), as in 0024/0050."""
    rows = bind.execute(
        sa.text(
            "SELECT DISTINCT grantee FROM information_schema.role_table_grants "
            "WHERE table_name = 'receipts' AND privilege_type = 'INSERT' "
            "AND grantee NOT IN ('PUBLIC', current_user)"
        )
    ).fetchall()
    return [r[0] for r in rows if r[0] and r[0].replace("_", "").isalnum()]


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column("plan", sa.String(20), nullable=False),
            sa.Column("paid_until", sa.Date(), nullable=True),
            sa.Column("note", sa.String(500), nullable=True),
            sa.Column("provider", sa.String(20), nullable=True),
            sa.Column("provider_customer_id", sa.String(120), nullable=True),
            sa.Column("provider_subscription_id", sa.String(120), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("tenant_id", name="uq_tenant_subscriptions_tenant"),
        )
        op.create_index("ix_tenant_subscriptions_tenant_id", _TABLE, ["tenant_id"])

    postgres = bind.dialect.name == "postgresql"
    if postgres:
        op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {_TABLE} "
            f"USING ({_PREDICATE}) WITH CHECK ({_PREDICATE})"
        )
        roles = _app_roles(bind)
        for role in roles:
            op.execute(f'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {_TABLE} FROM "{role}"')
        for role in (r for r in roles if r not in _PLATFORM_ROLES):
            op.execute(f'GRANT SELECT ON {_TABLE} TO "{role}"')

    tenant_id = bind.execute(
        sa.text("SELECT id FROM tenants WHERE clerk_org_id = :org"), {"org": _INTERNAL_ORG}
    ).scalar()
    if tenant_id is None:
        return
    if postgres:
        # FORCE RLS binds the owner too: pin the workspace for this insert.
        bind.execute(
            sa.text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant_id)}
        )
    exists = bind.execute(
        sa.text(f"SELECT 1 FROM {_TABLE} WHERE tenant_id = :t"), {"t": tenant_id}
    ).scalar()
    if not exists:
        bind.execute(
            sa.text(
                f"INSERT INTO {_TABLE} (id, tenant_id, plan, note, created_at, updated_at) "
                "VALUES (:id, :t, 'internal', 'Eligo Labs (migration 0093)', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"id": uuid.uuid4() if postgres else uuid.uuid4().hex, "t": tenant_id},
        )
    if postgres:
        bind.execute(sa.text("SELECT set_config('app.current_tenant', '', true)"))


def downgrade() -> None:
    if _TABLE in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table(_TABLE)
