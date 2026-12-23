"""Apply (or verify) Row-Level Security on every tenant-scoped table.

Idempotent — safe to run repeatedly. Enforces at the DATABASE layer what the app
already does at the query layer: a row is visible/writable only when its
`tenant_id` equals the per-transaction `app.current_tenant` GUC the backend sets
from the authenticated org. FORCE makes the policy apply even to the table owner
(the role the app connects as). An unset GUC → NULL → zero rows (fail-closed).

    .venv/bin/python -m scripts.apply_rls          # apply
    .venv/bin/python -m scripts.apply_rls --status # just report

Runs each (idempotent) statement in AUTOCOMMIT rather than one big transaction:
on managed poolers (Supabase Supavisor) a single dropped connection would
otherwise roll back the whole run — which once left the app role provisioned but
still ``NOLOGIN``. Autocommit makes every statement independently durable.

Postgres only. Deploys get the RLS policies via Alembic (0003 + 0005); the app
role itself is provisioned here (it needs a password, which never belongs in a
migration).
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

from app.core.config import settings
from app.core.database import Base, admin_engine, current_tenant_var
from app.domain import registry  # noqa: F401 — register all models
from app.domain.common.mixins import TenantMixin


def tenant_tables() -> list[str]:
    """Every table carrying a `tenant_id`, read off the models.

    This was a hand-written list of eight. The models had grown to nineteen,
    so eleven tables — `managers`, `manager_interactions`, `projects`,
    `interviews` and the rest — were named nowhere in it. Deployed databases
    were covered anyway, because each table's own migration installs its
    policy and the Dockerfile runs `alembic upgrade head` every deploy. The
    gap was the *other* documented path: a fresh database bootstrapped by
    `create_all` and then hardened with this script, which is how a second
    customer's own database comes up. Those eleven would have had no policy
    at all, and nothing would have said so.

    A list that must be edited whenever a domain is added is a list that will
    be wrong, and the failure is silent in the direction that matters. So it
    is derived. `tests/test_rls_coverage.py` additionally refuses a
    `TenantMixin` table whose migration forgot its policy.
    """
    return sorted(
        {
            mapper.class_.__tablename__
            for mapper in Base.registry.mappers
            if issubclass(mapper.class_, TenantMixin)
        }
    )


TABLES = tenant_tables()
PREDICATE = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"


async def _status() -> None:
    async with admin_engine.connect() as conn:
        rows = (await conn.execute(text(
            "SELECT relname, relrowsecurity, relforcerowsecurity "
            "FROM pg_class WHERE relname = ANY(:t) ORDER BY relname"
        ), {"t": TABLES})).all()
    for name, enabled, forced in rows:
        print(f"  {name:22} rls={'on' if enabled else 'OFF':3} force={'on' if forced else 'OFF'}")


async def _ensure_app_role(conn) -> None:
    """Provision the NOBYPASSRLS app role RLS is enforced through, and grant it
    DML. Idempotent.

    Two operating modes, selected by whether ``ELIGO_DB_APP_ROLE_PASSWORD`` is set:

    * password set → the role is made a **LOGIN** role so the app can connect
      *as* it (`ELIGO_DATABASE_URL`). The connection then can never bypass RLS →
      an un-pinned query returns zero rows (fail-closed). This is preferred.
    * password unset → the role is left **NOLOGIN**; the app connects as the
      owner and drops to it per transaction via `SET LOCAL ROLE` (legacy mode,
      only fail-closed for tenant-pinned transactions).
    """
    role = settings.db_app_role
    if not role or not role.replace("_", "").isalnum():
        print("! ELIGO_DB_APP_ROLE unset — RLS will NOT be enforced for the app "
              "(the connection role bypasses RLS). Set it to a NOBYPASSRLS role.")
        return
    await conn.execute(text(
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{role}') "
        f"THEN CREATE ROLE {role} NOLOGIN NOBYPASSRLS; END IF; END $$;"
    ))
    # Always pin the security-critical attribute, even for a pre-existing role.
    await conn.execute(text(f"ALTER ROLE {role} NOBYPASSRLS"))

    pw = settings.db_app_role_password
    if pw:
        # Single-quote-escape the operator-supplied password for the DDL literal
        # (role name is already validated as an identifier above).
        pw_literal = "'" + pw.replace("'", "''") + "'"
        await conn.execute(text(f"ALTER ROLE {role} WITH LOGIN PASSWORD {pw_literal}"))
        login = "LOGIN — point ELIGO_DATABASE_URL at this role (fail-closed)"
    else:
        login = "NOLOGIN — legacy SET-LOCAL-ROLE mode (set ELIGO_DB_APP_ROLE_PASSWORD to harden)"

    await conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
    await conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}"))
    await conn.execute(text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}"))
    await conn.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}"))
    await conn.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role}"))
    # The receipt ledger is append-only, and the TRIGGERS from migration 0014
    # are what enforce it — they refuse UPDATE and DELETE for every role, the
    # owner included. DELETE is revoked here as well; UPDATE is NOT, and that
    # is deliberate: `enrichment_records.receipt_id` references `receipts`, so
    # inserting an enrichment record takes a FOR KEY SHARE lock on the receipt,
    # which Postgres refuses without UPDATE privilege. Revoking it broke every
    # `verify_and_commit` in production ("permission denied for table
    # receipts") while CI stayed green, because SQLite has no grants. See 0024.
    await conn.execute(text(f"REVOKE DELETE ON receipts FROM {role}"))
    await conn.execute(text(f"GRANT UPDATE ON receipts TO {role}"))
    # Erasure's log and suppression list: insert-only / lift-only, see there.
    from app.domain.erasure.models import app_role_privileges

    for statement in app_role_privileges(role):
        await conn.execute(text(statement))
    # The paywall: read-only for the app, so no workspace can pay itself.
    from app.domain.subscriptions.models import app_role_privileges as paywall_privileges

    for statement in paywall_privileges(role):
        await conn.execute(text(statement))
    print(f"  ✓ app role {role} ready (NOBYPASSRLS) + DML grants · {login}")


async def _grant_role_membership_best_effort(eng) -> None:
    """Make the owner a member of the app role so it can ``SET LOCAL ROLE`` to it.

    Only legacy (NOLOGIN) mode needs this — when the app connects *as* the role
    (login mode) the owner never switches into it. Run isolated on its own
    connection and tolerate failure: on Supabase's pooler `GRANT role TO
    CURRENT_USER` can drop the connection, and it must not abort the RLS setup.
    """
    role = settings.db_app_role
    if settings.db_app_role_password:
        return  # login mode — owner→role membership is unnecessary
    try:
        async with eng.connect() as conn:
            await conn.execute(text(f"GRANT {role} TO CURRENT_USER"))
        print(f"  ✓ owner granted membership in {role} (legacy SET-LOCAL-ROLE mode)")
    except Exception as exc:  # pragma: no cover - pooler-dependent
        print(f"  ! skipped GRANT {role} TO CURRENT_USER ({type(exc).__name__}) — "
              f"only needed for legacy SET-LOCAL-ROLE mode; harmless in login mode")


async def main() -> None:
    if not settings.is_postgres:
        sys.exit("RLS is Postgres-only; current DB is not Postgres.")
    if "--status" in sys.argv:
        await _status()
        return

    # AUTOCOMMIT: each idempotent statement is durable on its own, so a single
    # pooler-dropped connection can't roll back the whole run (see module docstring).
    eng = admin_engine.execution_options(isolation_level="AUTOCOMMIT")
    async with eng.connect() as conn:
        await _ensure_app_role(conn)
        for t in TABLES:
            await conn.execute(text(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY"))
            await conn.execute(text(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY"))
            await conn.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {t}"))
            await conn.execute(text(
                f"CREATE POLICY tenant_isolation ON {t} "
                f"USING ({PREDICATE}) WITH CHECK ({PREDICATE})"
            ))
            print(f"  ✓ RLS enforced on {t}")
        # The tenants mapping table is read/created BEFORE a tenant is pinned, so
        # it can't be tenant-scoped — give it a permissive policy or the app role
        # is default-denied and every request 500s in get_or_create (see 0006).
        await conn.execute(text("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY"))
        await conn.execute(text("DROP POLICY IF EXISTS tenants_app_all ON tenants"))
        await conn.execute(text("CREATE POLICY tenants_app_all ON tenants USING (true) WITH CHECK (true)"))
        print("  ✓ tenants: permissive app policy (pre-auth org→tenant lookup)")
        # The opt-out list: the app reads it, only the owner writes it. Not
        # FORCEd — that would refuse the owner too (see migration 0047).
        await conn.execute(text("ALTER TABLE hub_suppressions ENABLE ROW LEVEL SECURITY"))
        await conn.execute(text("DROP POLICY IF EXISTS suppressions_read ON hub_suppressions"))
        await conn.execute(text(
            "CREATE POLICY suppressions_read ON hub_suppressions FOR SELECT USING (true)"
        ))
        print("  ✓ hub_suppressions: app may read, never write")
    # Isolated + best-effort: keep it away from the statements above.
    await _grant_role_membership_best_effort(eng)
    print("\nRow-Level Security is ON. Every query must set app.current_tenant.")
    await _status()


if __name__ == "__main__":
    # Belt: never leave a stray tenant pinned in this admin process.
    current_tenant_var.set(None)
    asyncio.run(main())
